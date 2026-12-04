"""Model handoff checks for newly trained endoscopy AI models.

These helpers are deliberately lightweight. They do not train models and do
not run heavyweight inference; they verify that a candidate model is present,
paired with the right metrics file when needed, and safe to move into the
packaged application path.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from src.model_readiness import (
    assess_multiclass_readiness,
    assess_quality_model_readiness,
    load_metrics_file,
)


NOTICE = "AI模型检查只用于上线准入和医生复核流程，不能替代临床诊断。"

MODEL_SPECS: dict[str, dict[str, Any]] = {
    "yolo": {
        "name": "YOLO息肉/病灶检测模型",
        "target": Path("models") / "endoscopy_lesion.pt",
        "metrics": None,
        "kind_label": "检测模型",
        "acceptance": "文件存在后还必须运行 tools\\check_yolo_model_ready.py 做一次真实图片推理。",
    },
    "multiclass": {
        "name": "多病种图像分类模型",
        "target": Path("models") / "endoscopy_multiclass.pt",
        "metrics": Path("models") / "endoscopy_multiclass.metrics.json",
        "kind_label": "分类模型",
        "acceptance": "必须通过正式10类标签、样本量、召回率、低质量拒识和checkpoint哈希绑定检查。",
    },
    "quality": {
        "name": "图片质量/材料类型模型",
        "target": Path("models") / "endoscopy_quality.pt",
        "metrics": Path("models") / "endoscopy_quality.metrics.json",
        "kind_label": "质量门控模型",
        "acceptance": "必须通过4类质量标签、拒识召回率、清晰图误拦截和checkpoint哈希绑定检查。",
    },
}


def app_root() -> Path:
    return Path(__file__).resolve().parents[1]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve(root: Path, value: str | Path | None, fallback: Path) -> Path:
    raw = Path(value) if value is not None else fallback
    return raw if raw.is_absolute() else root / raw


def _relative_display(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
    except Exception:
        return str(path)


def _finding(severity: str, problem: str, detail: str) -> dict[str, str]:
    return {"severity": severity, "problem": problem, "detail": detail}


def _metrics_summary(metrics: dict[str, Any]) -> dict[str, Any]:
    labels = metrics.get("labels") if isinstance(metrics.get("labels"), list) else []
    return {
        "model_id": str(metrics.get("multiclass_model_id") or metrics.get("quality_model_id") or metrics.get("model_id") or ""),
        "labels": [str(item) for item in labels],
        "accuracy": metrics.get("accuracy"),
        "scope_note": str(metrics.get("scope_note", "")),
        "checkpoint_sha256": str(metrics.get("checkpoint_sha256", "")).strip().lower(),
    }


def assess_model_handoff(
    kind: str,
    *,
    root: str | Path | None = None,
    checkpoint: str | Path | None = None,
    metrics: str | Path | None = None,
) -> dict[str, Any]:
    """Assess whether a model artifact is ready to be accepted by the app."""

    if kind not in MODEL_SPECS:
        raise ValueError(f"Unsupported model kind: {kind}")

    base = Path(root) if root is not None else app_root()
    spec = MODEL_SPECS[kind]
    target_relative = Path(spec["target"])
    target_path = base / target_relative
    checkpoint_path = _resolve(base, checkpoint, target_relative)
    metrics_relative = spec["metrics"]
    metrics_path = _resolve(base, metrics, metrics_relative) if metrics_relative is not None else None

    findings: list[dict[str, str]] = []
    next_steps: list[str] = []
    checkpoint_exists = checkpoint_path.is_file()
    checkpoint_hash = file_sha256(checkpoint_path) if checkpoint_exists else ""
    checkpoint_size_mb = round(checkpoint_path.stat().st_size / (1024 * 1024), 2) if checkpoint_exists else 0.0

    if not checkpoint_exists:
        findings.append(_finding("error", "checkpoint_missing", f"未找到模型文件：{checkpoint_path}"))
    elif checkpoint_path.suffix.lower() != ".pt":
        findings.append(_finding("error", "checkpoint_extension", "模型文件应为 .pt 格式。"))
    elif checkpoint_path.stat().st_size <= 0:
        findings.append(_finding("error", "checkpoint_empty", "模型文件大小为0，不能接入。"))

    if checkpoint_path.resolve() != target_path.resolve():
        findings.append(
            _finding(
                "info",
                "copy_to_target_needed",
                f"正式打包前请把模型复制到 {target_relative.as_posix()}。",
            )
        )

    metrics_data: dict[str, Any] = {}
    readiness: dict[str, Any] | None = None
    metrics_exists = metrics_path.is_file() if metrics_path else False
    metrics_hash = file_sha256(metrics_path) if metrics_path and metrics_exists else ""

    if kind == "yolo":
        if checkpoint_exists:
            next_steps.append("运行 python tools\\check_yolo_model_ready.py，确认能完成真实图片推理并生成带框结果图、JSON和文本报告。")
        next_steps.append("打包前运行 python tools\\release_payload_audit.py，确认 models/endoscopy_lesion.pt 已进入安装包。")
    else:
        if not metrics_path:
            findings.append(_finding("error", "metrics_path_missing", "该模型必须提供 metrics JSON。"))
        elif not metrics_exists:
            findings.append(_finding("error", "metrics_missing", f"未找到指标文件：{metrics_path}"))
        else:
            metrics_data = load_metrics_file(metrics_path)
            if not metrics_data:
                findings.append(_finding("error", "metrics_invalid", "指标文件不是有效JSON对象或内容为空。"))
            readiness = (
                assess_multiclass_readiness(metrics_data)
                if kind == "multiclass"
                else assess_quality_model_readiness(metrics_data)
            )
            if not readiness.get("passed", False):
                findings.append(
                    _finding(
                        "error",
                        "readiness_not_passed",
                        f"模型未通过准入：{readiness.get('status', '未知状态')}。",
                    )
                )
            expected_hash = str(metrics_data.get("checkpoint_sha256", "")).strip().lower()
            if not expected_hash:
                findings.append(_finding("error", "checkpoint_sha256_missing", "指标文件缺少 checkpoint_sha256。"))
            elif checkpoint_hash and expected_hash != checkpoint_hash.lower():
                findings.append(
                    _finding(
                        "error",
                        "checkpoint_hash_mismatch",
                        f"指标记录={expected_hash}，实际模型={checkpoint_hash.lower()}。",
                    )
                )
        next_steps.append("模型和 metrics JSON 必须成对复制，不能只替换 .pt 文件。")
        next_steps.append("运行 python tools\\evaluate_multiclass_model.py 或对应质量模型评估脚本，重新生成正式验收报告。")
        next_steps.append("打包前运行 python tools\\release_payload_audit.py，确认模型、指标和安装包payload完全一致。")

    errors = [item for item in findings if item["severity"] == "error"]
    status = "可交接" if not errors else "暂不可交接"
    if kind in {"multiclass", "quality"} and readiness and readiness.get("passed"):
        status = "可进入受控验证" if not errors else "暂不可交接"
    if kind == "yolo" and not errors:
        status = "文件可交接，待推理烟测"

    return {
        "kind": kind,
        "name": spec["name"],
        "kind_label": spec["kind_label"],
        "status": status,
        "passed": not errors,
        "target_relative_path": target_relative.as_posix(),
        "target_path": str(target_path),
        "checkpoint_path": str(checkpoint_path),
        "checkpoint_display": _relative_display(checkpoint_path, base),
        "checkpoint_exists": checkpoint_exists,
        "checkpoint_sha256": checkpoint_hash,
        "checkpoint_size_mb": checkpoint_size_mb,
        "metrics_path": str(metrics_path) if metrics_path else "",
        "metrics_display": _relative_display(metrics_path, base) if metrics_path else "",
        "metrics_exists": metrics_exists,
        "metrics_sha256": metrics_hash,
        "metrics_summary": _metrics_summary(metrics_data),
        "readiness": readiness,
        "findings": findings,
        "next_steps": next_steps,
        "acceptance": spec["acceptance"],
        "notice": NOTICE,
    }


def assess_default_handoffs(root: str | Path | None = None) -> list[dict[str, Any]]:
    return [assess_model_handoff(kind, root=root) for kind in ("yolo", "multiclass", "quality")]


def build_handoff_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# 模型交接检查报告",
        "",
        f"- 模型类型：{result.get('name', '')}",
        f"- 检查结论：{result.get('status', '')}",
        f"- 目标路径：{result.get('target_relative_path', '')}",
        f"- 模型文件：{result.get('checkpoint_display', '')}",
        f"- 模型SHA256：{result.get('checkpoint_sha256', '') or '缺失'}",
        f"- 模型大小：{result.get('checkpoint_size_mb', 0.0)} MB",
    ]
    if result.get("metrics_display"):
        lines.extend(
            [
                f"- 指标文件：{result.get('metrics_display')}",
                f"- 指标SHA256：{result.get('metrics_sha256') or '缺失'}",
            ]
        )
    readiness = result.get("readiness")
    if isinstance(readiness, dict):
        lines.extend(["", "## 准入门槛"])
        for gate in readiness.get("gates", []):
            lines.append(
                f"- {gate.get('项目', '')}：{gate.get('是否通过', '')}，当前值：{gate.get('当前值', '')}，要求：{gate.get('要求', '')}"
            )
    lines.extend(["", "## 问题"])
    findings = result.get("findings") or []
    if findings:
        for item in findings:
            lines.append(f"- [{item.get('severity', '')}] {item.get('problem', '')}：{item.get('detail', '')}")
    else:
        lines.append("- 未发现阻断问题。")
    lines.extend(["", "## 下一步"])
    for step in result.get("next_steps", []):
        lines.append(f"- {step}")
    lines.extend(["", f"> {result.get('notice', NOTICE)}"])
    return "\n".join(lines) + "\n"
