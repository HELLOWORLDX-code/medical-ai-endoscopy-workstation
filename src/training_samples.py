"""Doctor-confirmed training sample storage.

This module stores reviewed images and metadata under ``runtime/`` so real
patient/test data never ships in the public installer. The manifest is designed
to be consumed later by model-training scripts after doctor review.
"""

from __future__ import annotations

import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
from typing import Any

from .model_readiness import REQUIRED_LABEL_IDS
from .multiclass_detector import CLASS_BY_ID


STANDARD_LABELS = set(REQUIRED_LABEL_IDS)
STANDARD_LABEL_OPTIONS = [f"{item['id']}｜{item.get('name', item['id'])}" for item in CLASS_BY_ID.values() if item["id"] in STANDARD_LABELS]
AUTO_TRAINING_FEEDBACK_STATUSES = {"AI正确", "标签修改", "漏检", "误报"}
FALSE_POSITIVE_FEEDBACK_STATUSES = {"误报"}
FALSE_POSITIVE_DEFAULT_LABEL = "normal"
TRAINING_SAMPLE_COLUMNS = [
    "created_at",
    "image_name",
    "image_hash",
    "source_label",
    "standard_label",
    "label_mapping_note",
    "feedback_status",
    "doctor_note",
    "material_type",
    "analysis_route",
    "image_model_allowed",
    "yolo_allowed",
    "quality_gate_reasons",
    "quality_gate_suggestions",
    "quality_level",
    "report_text_present",
    "yolo_available",
    "yolo_mode",
    "yolo_reason",
    "yolo_findings",
    "yolo_max_confidence",
    "yolo_findings_json",
    "multiclass_label_id",
    "multiclass_label",
    "multiclass_confidence",
    "multiclass_top_predictions_json",
    "fusion_final_scene",
    "fusion_risk_level",
    "fusion_concordance_status",
    "fusion_primary_basis",
    "fusion_conflicts_json",
    "fusion_source_status_json",
    "relative_image_path",
]

LABEL_MAPPING: dict[str, tuple[str, str]] = {
    "正常/轻度 (LA A-B)": ("normal", "由软件复核标签映射为 normal；如实际为反流性食管炎，请医生后续细分。"),
    "中度/重度 (LA C-D)": ("barrett_reflux", "由 LA C-D/重度反流相关标签映射为 barrett_reflux。"),
    "疑似肿瘤/占位/需活检": ("tumor_suspected", "明确疑似肿瘤/占位/需活检，映射为 tumor_suspected。"),
    "出血/溃疡/糜烂": ("erosion", "该旧标签同时包含出血/溃疡/糜烂；默认暂存为 erosion，训练前建议医生细分为 erosion/ulcer/bleeding。"),
    "静脉曲张/出血风险": ("varices", "映射为 varices。"),
    "Barrett食管/需病理随访": ("barrett_reflux", "映射为 barrett_reflux。"),
    "报告图-待人工判读": ("low_quality", "报告单截图或待人工判读材料，映射为 low_quality。"),
}


def training_sample_root(root: str | Path) -> Path:
    return Path(root) / "runtime" / "doctor_confirmed_samples"


def training_manifest_path(root: str | Path) -> Path:
    return training_sample_root(root) / "manifest.csv"


def map_review_label_to_standard(label: str | None) -> dict[str, str]:
    source = str(label or "").strip()
    if "｜" in source:
        source = source.split("｜", 1)[0].strip()
    if source in STANDARD_LABELS:
        return {
            "standard_label": source,
            "label_mapping_note": "已经是标准10类标签。",
        }
    mapped, note = LABEL_MAPPING.get(
        source,
        ("low_quality", "未找到明确映射，暂存为 low_quality；训练前必须由医生重新确认标签。"),
    )
    return {"standard_label": mapped, "label_mapping_note": note}


def should_auto_save_training_sample(feedback_status: str | None) -> bool:
    return str(feedback_status or "").strip() in AUTO_TRAINING_FEEDBACK_STATUSES


def is_false_positive_feedback(feedback_status: str | None) -> bool:
    return str(feedback_status or "").strip() in FALSE_POSITIVE_FEEDBACK_STATUSES


def default_training_label_for_feedback(review_label: str | None, feedback_status: str | None) -> str:
    if is_false_positive_feedback(feedback_status):
        return FALSE_POSITIVE_DEFAULT_LABEL
    return str(review_label or "")


def standard_label_option_index(label: str | None) -> int:
    standard_label = map_review_label_to_standard(label)["standard_label"]
    for idx, option in enumerate(STANDARD_LABEL_OPTIONS):
        if option.startswith(f"{standard_label}｜"):
            return idx
    return 0


def _max_yolo_confidence(yolo_detection: dict[str, Any] | None) -> float:
    findings = (yolo_detection or {}).get("findings", [])
    return max((float(item.get("confidence", 0.0)) for item in findings), default=0.0)


def _safe_extension(image_name: str) -> str:
    suffix = Path(image_name).suffix.lower()
    return suffix if suffix in {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"} else ".png"


def _json_dump(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        return ""


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except Exception:
        return default


def _manifest_has_sample(manifest: Path, image_hash: str, standard_label: str) -> bool:
    if not manifest.exists():
        return False
    try:
        with manifest.open("r", newline="", encoding="utf-8-sig") as f:
            return any(
                row.get("image_hash") == image_hash and row.get("standard_label") == standard_label
                for row in csv.DictReader(f)
            )
    except Exception:
        return False


def _ensure_manifest_columns(manifest: Path) -> None:
    if not manifest.exists():
        return
    with manifest.open("r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        existing_columns = list(reader.fieldnames or [])
        rows = list(reader)
    if existing_columns == TRAINING_SAMPLE_COLUMNS:
        return
    if all(column in existing_columns for column in TRAINING_SAMPLE_COLUMNS):
        return
    with manifest.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=TRAINING_SAMPLE_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in TRAINING_SAMPLE_COLUMNS})


def append_training_sample(
    *,
    root: str | Path,
    image_bytes: bytes,
    image_name: str,
    source_label: str,
    feedback_status: str,
    doctor_note: str = "",
    quality: dict[str, Any] | None = None,
    report_text: str | None = None,
    yolo_detection: dict[str, Any] | None = None,
    multiclass_result: dict[str, Any] | None = None,
    fusion_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist one reviewed image plus metadata for later retraining."""

    base = training_sample_root(root)
    manifest = training_manifest_path(root)
    mapping = map_review_label_to_standard(source_label)
    standard_label = mapping["standard_label"]
    image_hash = hashlib.sha256(image_bytes).hexdigest()
    image_dir = base / "images" / standard_label
    image_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{image_hash[:16]}{_safe_extension(image_name)}"
    image_path = image_dir / filename
    if not image_path.exists():
        image_path.write_bytes(image_bytes)

    quality = quality or {}
    fusion_result = fusion_result or {}
    material_gate = quality.get("material_gate", {}) if isinstance(quality, dict) else {}
    findings = (yolo_detection or {}).get("findings", [])
    relative_path = image_path.relative_to(base).as_posix()
    row = {
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "image_name": image_name,
        "image_hash": image_hash,
        "source_label": source_label,
        "standard_label": standard_label,
        "label_mapping_note": mapping["label_mapping_note"],
        "feedback_status": feedback_status,
        "doctor_note": doctor_note,
        "material_type": material_gate.get("material_type", quality.get("material_type", "未评估")),
        "analysis_route": material_gate.get("analysis_route", quality.get("analysis_route", "未评估")),
        "image_model_allowed": material_gate.get("image_model_allowed", ""),
        "yolo_allowed": material_gate.get("yolo_allowed", ""),
        "quality_gate_reasons": "；".join(str(item) for item in material_gate.get("reasons", [])),
        "quality_gate_suggestions": "；".join(str(item) for item in material_gate.get("suggestions", [])),
        "quality_level": quality.get("quality_level", "未评估"),
        "report_text_present": bool((report_text or "").strip()),
        "yolo_available": bool((yolo_detection or {}).get("available")),
        "yolo_mode": (yolo_detection or {}).get("mode", ""),
        "yolo_reason": (yolo_detection or {}).get("reason", ""),
        "yolo_findings": len(findings),
        "yolo_max_confidence": round(_max_yolo_confidence(yolo_detection), 4),
        "yolo_findings_json": _json_dump(findings),
        "multiclass_label_id": (multiclass_result or {}).get("label_id", ""),
        "multiclass_label": (multiclass_result or {}).get("label", ""),
        "multiclass_confidence": round(float((multiclass_result or {}).get("confidence", 0.0)), 4),
        "multiclass_top_predictions_json": _json_dump((multiclass_result or {}).get("top_predictions", [])),
        "fusion_final_scene": fusion_result.get("final_scene", ""),
        "fusion_risk_level": fusion_result.get("risk_level", ""),
        "fusion_concordance_status": fusion_result.get("concordance_status", ""),
        "fusion_primary_basis": fusion_result.get("primary_basis", ""),
        "fusion_conflicts_json": _json_dump(fusion_result.get("conflicts", [])),
        "fusion_source_status_json": _json_dump(fusion_result.get("source_status", {})),
        "relative_image_path": relative_path,
    }

    manifest.parent.mkdir(parents=True, exist_ok=True)
    _ensure_manifest_columns(manifest)
    if _manifest_has_sample(manifest, image_hash, standard_label):
        row["duplicate_skipped"] = True
        return row
    exists = manifest.exists()
    with manifest.open("a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=TRAINING_SAMPLE_COLUMNS)
        if not exists:
            writer.writeheader()
        writer.writerow({key: row.get(key, "") for key in TRAINING_SAMPLE_COLUMNS})
    return row


def load_training_manifest(root: str | Path, limit: int | None = None) -> list[dict[str, str]]:
    manifest = training_manifest_path(root)
    if not manifest.exists():
        return []
    with manifest.open("r", newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    return rows[-limit:] if limit else rows


def summarize_training_samples(root: str | Path) -> dict[str, Any]:
    rows = load_training_manifest(root)
    label_counts: dict[str, int] = {}
    for row in rows:
        label = row.get("standard_label", "未标注")
        label_counts[label] = label_counts.get(label, 0) + 1
    return {
        "sample_count": len(rows),
        "label_counts": label_counts,
        "manifest": str(training_manifest_path(root)),
        "root": str(training_sample_root(root)),
    }


def audit_training_sample_queue(root: str | Path, *, min_samples_per_label: int = 300) -> dict[str, Any]:
    """Audit doctor-confirmed samples before turning them into a training dataset."""
    rows = load_training_manifest(root)
    label_counts: dict[str, int] = {label: 0 for label in REQUIRED_LABEL_IDS}
    feedback_counts: dict[str, int] = {}
    concordance_counts: dict[str, int] = {}
    material_counts: dict[str, int] = {}
    mapping_review_rows: list[dict[str, str]] = []
    conflict_rows: list[dict[str, str]] = []
    quality_blocked_rows: list[dict[str, str]] = []

    for row in rows:
        label = str(row.get("standard_label", "") or "未标注")
        if label in label_counts:
            label_counts[label] += 1
        feedback = str(row.get("feedback_status", "") or "未填写")
        feedback_counts[feedback] = feedback_counts.get(feedback, 0) + 1
        material = str(row.get("material_type", "") or "未评估")
        material_counts[material] = material_counts.get(material, 0) + 1
        concordance = str(row.get("fusion_concordance_status", "") or "未记录")
        concordance_counts[concordance] = concordance_counts.get(concordance, 0) + 1

        note = str(row.get("label_mapping_note", ""))
        if "必须" in note or "暂存" in note or "细分" in note or label == "low_quality":
            mapping_review_rows.append(row)
        if "不一致" in concordance or row.get("fusion_conflicts_json") not in ("", "[]", None):
            conflict_rows.append(row)
        if str(row.get("image_model_allowed", "")).lower() == "false" or str(row.get("yolo_allowed", "")).lower() == "false":
            quality_blocked_rows.append(row)

    present_label_counts = {label: count for label, count in label_counts.items() if count > 0}
    missing_labels = [label for label, count in label_counts.items() if count == 0]
    low_support_labels = [label for label, count in label_counts.items() if 0 < count < min_samples_per_label]
    report_text_count = sum(1 for row in rows if str(row.get("report_text_present", "")).lower() == "true")
    yolo_positive_count = sum(1 for row in rows if _safe_int(row.get("yolo_findings")) > 0)
    trainable_image_count = len(rows) - len(quality_blocked_rows)

    recommendations: list[str] = []
    if not rows:
        recommendations.append("尚未形成医生确认训练样本；请先在单图分析页保存AI正确、漏检、误报或标签修改样本。")
    if missing_labels:
        recommendations.append("标准10类尚未覆盖完整，缺失类别：" + "、".join(missing_labels[:10]) + "。")
    if low_support_labels:
        recommendations.append(f"部分类别样本少于 {min_samples_per_label} 张，暂不建议宣称正式多病种模型训练完成。")
    if mapping_review_rows:
        recommendations.append("存在需要医生重新确认或细分的标签，训练前应先清理这些样本。")
    if conflict_rows:
        recommendations.append("存在图文不一致样本，可作为重点复核/困难样本，但不宜未经确认直接训练。")
    if quality_blocked_rows:
        recommendations.append("存在质量门控拦截样本，可用于low_quality/负样本训练，不应混入清晰内镜病种正样本。")
    if rows and not recommendations:
        recommendations.append("样本队列结构较完整，可继续整理为train/val/test并进入受控训练验证。")

    readiness = "无样本"
    if rows:
        readiness = "可整理试验数据集"
    if rows and not missing_labels and not low_support_labels and not mapping_review_rows and not conflict_rows:
        readiness = "接近训练准入"
    if rows and missing_labels:
        readiness = "需补齐类别"

    return {
        "sample_count": len(rows),
        "readiness": readiness,
        "label_counts": present_label_counts,
        "missing_labels": missing_labels,
        "low_support_labels": low_support_labels,
        "feedback_counts": feedback_counts,
        "concordance_counts": concordance_counts,
        "material_counts": material_counts,
        "report_text_count": report_text_count,
        "trainable_image_count": trainable_image_count,
        "quality_blocked_count": len(quality_blocked_rows),
        "yolo_positive_count": yolo_positive_count,
        "mapping_review_count": len(mapping_review_rows),
        "conflict_count": len(conflict_rows),
        "mapping_review_rows": mapping_review_rows[:50],
        "conflict_rows": conflict_rows[:50],
        "quality_blocked_rows": quality_blocked_rows[:50],
        "recommendations": recommendations,
        "manifest": str(training_manifest_path(root)),
        "min_samples_per_label": min_samples_per_label,
    }


def build_training_queue_audit_report(audit: dict[str, Any]) -> str:
    """Create a Markdown report for the self-evolution learning queue."""
    lines = [
        "# 医生复核学习队列审计报告",
        "",
        f"- 样本总数：{audit.get('sample_count', 0)}",
        f"- 队列状态：{audit.get('readiness', '未评估')}",
        f"- 可作为清晰图像训练样本：{audit.get('trainable_image_count', 0)}",
        f"- 质量门控拦截样本：{audit.get('quality_blocked_count', 0)}",
        f"- 图文不一致样本：{audit.get('conflict_count', 0)}",
        f"- 需医生重新确认/细分标签：{audit.get('mapping_review_count', 0)}",
        f"- 带报告文字样本：{audit.get('report_text_count', 0)}",
        f"- YOLO有疑似区域样本：{audit.get('yolo_positive_count', 0)}",
        f"- 训练样本清单：{audit.get('manifest', '')}",
        "",
        "## 标准10类覆盖",
        "",
    ]
    label_counts = audit.get("label_counts", {})
    if label_counts:
        lines.extend(f"- `{label}`：{count} 张" for label, count in sorted(label_counts.items()))
    else:
        lines.append("- 暂无标准标签样本。")
    if audit.get("missing_labels"):
        lines.extend(["", "缺失类别：" + "、".join(audit["missing_labels"])])
    if audit.get("low_support_labels"):
        lines.extend(["", f"样本不足类别（少于 {audit.get('min_samples_per_label', 300)} 张）：" + "、".join(audit["low_support_labels"])])

    for title, key in [
        ("反馈类型分布", "feedback_counts"),
        ("图文一致性分布", "concordance_counts"),
        ("材料类型分布", "material_counts"),
    ]:
        lines.extend(["", f"## {title}", ""])
        data = audit.get(key, {})
        if data:
            lines.extend(f"- {name}：{count}" for name, count in sorted(data.items()))
        else:
            lines.append("- 暂无数据。")

    for title, key in [
        ("需医生重新确认或细分的样本", "mapping_review_rows"),
        ("图文不一致样本", "conflict_rows"),
        ("质量门控拦截样本", "quality_blocked_rows"),
    ]:
        rows = audit.get(key, [])
        lines.extend(["", f"## {title}", ""])
        if not rows:
            lines.append("- 暂无。")
            continue
        lines.extend(["| 图片 | 标准标签 | 反馈 | 图文一致性 | 说明 |", "| --- | --- | --- | --- | --- |"])
        for row in rows[:30]:
            detail = "；".join(
                item
                for item in [
                    row.get("label_mapping_note", ""),
                    row.get("quality_gate_reasons", ""),
                    row.get("fusion_final_scene", ""),
                ]
                if item
            )
            lines.append(
                f"| {row.get('image_name', '')} | {row.get('standard_label', '')} | "
                f"{row.get('feedback_status', '')} | {row.get('fusion_concordance_status', '') or '未记录'} | "
                f"{detail} |"
            )

    lines.extend(["", "## 下一步建议", ""])
    for item in audit.get("recommendations", []):
        lines.append(f"- {item}")
    lines.append("- AI结果仅供医生复核参考，训练前必须完成脱敏、标签复核和本地验证。")
    return "\n".join(lines)
