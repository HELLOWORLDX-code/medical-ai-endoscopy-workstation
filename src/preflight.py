"""Runtime preflight checks for the desktop workstation.

The checks in this module intentionally use only the Python standard library so
they can run before the heavy medical-AI dependencies are installed.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

from src.model_readiness import (
    assess_multiclass_readiness,
    assess_quality_model_readiness,
    load_metrics_file,
)


ROOT = Path(__file__).resolve().parents[1]

PYTHON_COMPONENTS: list[dict[str, str]] = [
    {"id": "streamlit", "module": "streamlit", "pip": "streamlit", "name": "界面框架", "feature": "打开软件页面"},
    {"id": "pandas", "module": "pandas", "pip": "pandas", "name": "数据处理", "feature": "病例表格和报告表格"},
    {"id": "numpy", "module": "numpy", "pip": "numpy", "name": "数值计算", "feature": "图像指标和模型输入"},
    {"id": "sklearn", "module": "sklearn", "pip": "scikit-learn", "name": "传统模型", "feature": "基础风险评估和学习库"},
    {"id": "pillow", "module": "PIL", "pip": "pillow", "name": "图片读取", "feature": "上传图片解析"},
    {"id": "ultralytics", "module": "ultralytics", "pip": "ultralytics", "name": "YOLO检测", "feature": "疑似息肉框选"},
    {"id": "torch", "module": "torch", "pip": "torch", "name": "PyTorch推理", "feature": "YOLO和多病种模型"},
    {"id": "torchvision", "module": "torchvision", "pip": "torchvision", "name": "图像模型库", "feature": "多病种分类训练/推理"},
    {"id": "paddleocr", "module": "paddleocr", "pip": "paddleocr", "name": "中文OCR", "feature": "报告单图片文字识别"},
    {"id": "paddlepaddle", "module": "paddle", "pip": "paddlepaddle", "name": "Paddle运行库", "feature": "PaddleOCR运行"},
    {"id": "pymupdf", "module": "fitz", "pip": "pymupdf", "name": "PDF解析", "feature": "报告PDF读取"},
]

MODEL_COMPONENTS: list[dict[str, str]] = [
    {
        "id": "yolo_model",
        "path": "models/endoscopy_lesion.pt",
        "name": "YOLO息肉检测模型",
        "feature": "内镜图片疑似息肉检测",
    },
    {
        "id": "multiclass_model",
        "path": "models/endoscopy_multiclass.pt",
        "name": "多病种分类模型",
        "feature": "胃炎/糜烂/溃疡/出血/肿瘤等分类",
    },
    {
        "id": "quality_model",
        "path": "models/endoscopy_quality.pt",
        "name": "图片质量判断模型",
        "feature": "报告单/低质量/非内镜图片识别与拒识",
    },
    {
        "id": "rules",
        "path": "rules/endoscopy_rules.json",
        "name": "报告建议规则库",
        "feature": "OCR报告结构化建议",
    },
]

CORE_AI_IDS = {"ultralytics", "torch", "paddleocr", "paddlepaddle", "pymupdf", "yolo_model", "rules"}


def _module_available(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_runtime_components(root: str | Path | None = None) -> list[dict[str, Any]]:
    """Return a structured status row for each important runtime component."""
    base = Path(root) if root is not None else ROOT
    rows: list[dict[str, Any]] = []

    for item in PYTHON_COMPONENTS:
        ok = _module_available(item["module"])
        rows.append(
            {
                "id": item["id"],
                "类型": "Python依赖",
                "名称": item["name"],
                "用途": item["feature"],
                "状态": "已就绪" if ok else "缺失",
                "ok": ok,
                "修复建议": "无需处理" if ok else f"重新运行一键安装，或安装 {item['pip']}",
            }
        )

    for item in MODEL_COMPONENTS:
        path = base / item["path"]
        ok = path.exists()
        status = "已就绪" if ok else "缺失"
        suggestion = "无需处理" if ok else f"请确认随包包含 {item['path']}"
        if item["id"] == "multiclass_model" and not ok:
            status = "待训练"
            suggestion = "按 datasets/endoscopy_multiclass 整理医生确认样本后训练生成"
        if item["id"] == "quality_model" and not ok:
            status = "待训练（当前使用启发式兜底）"
            suggestion = "可先使用内置启发式质量门控；后续按质量标注样本训练生成 models/endoscopy_quality.pt"
        readiness = None
        if item["id"] == "multiclass_model" and ok:
            metrics_path = path.with_suffix(".metrics.json")
            metrics = load_metrics_file(metrics_path)
            readiness = assess_multiclass_readiness(metrics)
            status = readiness["status"]
            suggestion = readiness["summary"]
            if readiness.get("labels"):
                suggestion += " 当前已训练标签：" + "、".join(readiness["labels"])
        if item["id"] == "quality_model" and ok:
            metrics_path = path.with_suffix(".metrics.json")
            metrics = load_metrics_file(metrics_path)
            readiness = assess_quality_model_readiness(metrics)
            status = readiness["status"]
            suggestion = readiness["summary"]
            if readiness.get("labels"):
                suggestion += " 当前已训练质量标签：" + "、".join(readiness["labels"])
            if readiness.get("passed"):
                expected_hash = str(metrics.get("checkpoint_sha256", "")).strip().lower()
                if not expected_hash:
                    readiness = {**readiness, "passed": False, "binding_passed": False}
                    status = "缺少模型绑定指纹"
                    suggestion = "质量模型指标文件缺少 checkpoint_sha256，请使用 tools/train_quality_model.py 重新训练或重新导出模型。"
                else:
                    try:
                        actual_hash = _file_sha256(path).lower()
                    except Exception as exc:
                        readiness = {**readiness, "passed": False, "binding_passed": False}
                        status = "模型指纹读取失败"
                        suggestion = f"无法读取质量模型文件指纹：{exc}"
                    else:
                        if actual_hash != expected_hash:
                            readiness = {
                                **readiness,
                                "passed": False,
                                "binding_passed": False,
                                "checkpoint_sha256": actual_hash,
                                "expected_checkpoint_sha256": expected_hash,
                            }
                            status = "模型与指标不匹配"
                            suggestion = "质量模型文件与指标文件不是同一训练产物，请重新训练或成对复制 endoscopy_quality.pt 和 endoscopy_quality.metrics.json。"
                        else:
                            readiness = {
                                **readiness,
                                "binding_passed": True,
                                "checkpoint_sha256": actual_hash,
                                "expected_checkpoint_sha256": expected_hash,
                            }
        rows.append(
            {
                "id": item["id"],
                "类型": "模型/规则文件",
                "名称": item["name"],
                "用途": item["feature"],
                "状态": status,
                "ok": ok,
                "file_exists": ok,
                "readiness_passed": readiness["passed"] if readiness else None,
                "修复建议": suggestion,
                "路径": str(path),
                "readiness": readiness,
            }
        )

    return rows


def missing_core_components(root: str | Path | None = None) -> list[dict[str, Any]]:
    return [row for row in check_runtime_components(root) if row["id"] in CORE_AI_IDS and not row["ok"]]


def summarize_runtime_components(root: str | Path | None = None) -> dict[str, Any]:
    rows = check_runtime_components(root)
    missing_core = [row for row in rows if row["id"] in CORE_AI_IDS and not row["ok"]]
    missing_optional = [row for row in rows if row["id"] not in CORE_AI_IDS and not row["ok"]]
    return {
        "ok": not missing_core,
        "rows": rows,
        "missing_core": missing_core,
        "missing_optional": missing_optional,
        "summary": "核心AI组件已就绪" if not missing_core else f"缺少 {len(missing_core)} 个核心AI组件",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="检查新疆消化内镜AI工作站运行组件")
    parser.add_argument("--json", action="store_true", help="输出JSON，便于安装器/启动器读取")
    parser.add_argument("--root", default=str(ROOT), help="项目根目录")
    args = parser.parse_args()

    summary = summarize_runtime_components(args.root)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(summary["summary"])
        for row in summary["rows"]:
            mark = "OK" if row["ok"] else "MISS"
            print(f"[{mark}] {row['名称']} - {row['状态']} - {row['修复建议']}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
