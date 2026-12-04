"""Pre-training audit for doctor-confirmed multi-class image datasets."""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path
from typing import Any

from .model_readiness import HIGH_RISK_LABEL_IDS, REQUIRED_MULTICLASS_LABELS
from .training_dataset_builder import IMAGE_EXTS, default_doctor_dataset_root


DEFAULT_MIN_TOTAL_PER_CLASS = 300
DEFAULT_MIN_VAL_PER_CLASS = 30
DEFAULT_MIN_TEST_PER_CLASS = 30
DEFAULT_MIN_METADATA_COMPLETENESS = 0.85
SPLITS = ("train", "val", "test")

REQUIRED_METADATA_FIELDS = [
    {"key": "doctor_note", "name": "医生复核意见"},
    {"key": "quality_level", "name": "图片质量评级"},
    {"key": "material_type", "name": "材料类型"},
    {"key": "analysis_route", "name": "推荐分析流程"},
    {"key": "report_text_present", "name": "对应报告文字"},
]
OPTIONAL_EVIDENCE_FIELDS = [
    {"key": "yolo_findings", "name": "YOLO疑似区域记录"},
    {"key": "multiclass_label_id", "name": "多病种模型记录"},
    {"key": "yolo_max_confidence", "name": "YOLO最高可信度"},
]


def _label_name_map() -> dict[str, str]:
    return {str(item["id"]): str(item["name"]) for item in REQUIRED_MULTICLASS_LABELS}


def _read_metadata(dataset_root: Path) -> list[dict[str, str]]:
    metadata = dataset_root / "metadata.csv"
    if not metadata.exists():
        return []
    try:
        with metadata.open("r", newline="", encoding="utf-8-sig") as f:
            rows = [dict(row) for row in csv.DictReader(f)]
    except Exception:
        return []
    for row in rows:
        target_image = str(row.get("target_image", "")).strip().replace("\\", "/")
        row["target_image"] = target_image
        row["_target_exists"] = "False"
        if not target_image:
            continue
        target_path = dataset_root / target_image
        if target_path.exists() and target_path.is_file():
            real_hash = _hash_file(target_path)
            if real_hash:
                row["metadata_image_hash"] = str(row.get("image_hash", ""))
                row["image_hash"] = real_hash
                row["_target_exists"] = "True"
    return rows


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
    except Exception:
        return ""
    return h.hexdigest()


def _rows_from_imagefolder(dataset_root: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for split in SPLITS:
        split_root = dataset_root / split
        if not split_root.exists():
            continue
        for label_dir in split_root.iterdir():
            if not label_dir.is_dir():
                continue
            label = label_dir.name
            for path in label_dir.rglob("*"):
                if not path.is_file() or path.suffix.lower() not in IMAGE_EXTS:
                    continue
                rows.append(
                    {
                        "split": split,
                        "label": label,
                        "image_hash": _hash_file(path),
                        "target_image": str(path.relative_to(dataset_root)).replace("\\", "/"),
                    }
                )
    return rows


def _gate(name: str, passed: bool, value: str, requirement: str) -> dict[str, Any]:
    return {
        "项目": name,
        "是否通过": "通过" if passed else "未通过",
        "当前值": value,
        "要求": requirement,
        "ok": passed,
    }


def _has_metadata_value(row: dict[str, str], key: str) -> bool:
    value = str(row.get(key, "")).strip()
    if not value:
        return False
    if key == "report_text_present":
        return value.lower() in {"true", "1", "yes", "y", "是", "有"}
    return value not in {"未评估", "未知", "待补充", "none", "None", "nan"}


def _metadata_quality(rows: list[dict[str, str]], source: str) -> dict[str, Any]:
    if source != "metadata.csv" or not rows:
        return {
            "rate": 0.0,
            "complete_rows": 0,
            "total_rows": len(rows),
            "field_coverage": [],
            "incomplete_examples": [
                {
                    "target_image": str(row.get("target_image", "")),
                    "label": str(row.get("label", "")),
                    "split": str(row.get("split", "")),
                    "missing_fields": [item["name"] for item in REQUIRED_METADATA_FIELDS],
                }
                for row in rows[:20]
            ],
            "required_fields": REQUIRED_METADATA_FIELDS,
            "optional_fields": OPTIONAL_EVIDENCE_FIELDS,
            "source_has_metadata": False,
        }

    total = len(rows)
    complete_rows = 0
    incomplete_examples: list[dict[str, Any]] = []
    for row in rows:
        missing = [item["name"] for item in REQUIRED_METADATA_FIELDS if not _has_metadata_value(row, item["key"])]
        if missing:
            if len(incomplete_examples) < 20:
                incomplete_examples.append(
                    {
                        "target_image": str(row.get("target_image", "")),
                        "label": str(row.get("label", "")),
                        "split": str(row.get("split", "")),
                        "missing_fields": missing,
                    }
                )
        else:
            complete_rows += 1

    field_coverage: list[dict[str, Any]] = []
    for item in REQUIRED_METADATA_FIELDS + OPTIONAL_EVIDENCE_FIELDS:
        key = item["key"]
        present = sum(1 for row in rows if _has_metadata_value(row, key))
        field_coverage.append(
            {
                "key": key,
                "name": item["name"],
                "present": present,
                "missing": total - present,
                "rate": round(present / total, 4) if total else 0.0,
                "required": item in REQUIRED_METADATA_FIELDS,
            }
        )

    return {
        "rate": round(complete_rows / total, 4) if total else 0.0,
        "complete_rows": complete_rows,
        "total_rows": total,
        "field_coverage": field_coverage,
        "incomplete_examples": incomplete_examples,
        "required_fields": REQUIRED_METADATA_FIELDS,
        "optional_fields": OPTIONAL_EVIDENCE_FIELDS,
        "source_has_metadata": True,
    }


def audit_doctor_confirmed_dataset(
    dataset_root: str | Path,
    *,
    min_total_per_class: int = DEFAULT_MIN_TOTAL_PER_CLASS,
    min_val_per_class: int = DEFAULT_MIN_VAL_PER_CLASS,
    min_test_per_class: int = DEFAULT_MIN_TEST_PER_CLASS,
    min_metadata_completeness: float = DEFAULT_MIN_METADATA_COMPLETENESS,
) -> dict[str, Any]:
    """Audit whether a prepared dataset is ready for meaningful supervised training."""

    root = Path(dataset_root)
    labels = [str(item["id"]) for item in REQUIRED_MULTICLASS_LABELS]
    label_names = _label_name_map()
    metadata_rows = _read_metadata(root)
    scanned_rows = _rows_from_imagefolder(root)
    source = "metadata.csv" if metadata_rows else "imagefolder_scan"
    existing_metadata_rows = [row for row in metadata_rows if row.get("_target_exists") == "True"]
    missing_target_rows = [
        {
            "target_image": str(row.get("target_image", "")),
            "split": str(row.get("split", "")),
            "label": str(row.get("label", "")),
            "reason": "metadata登记的图片不存在或不可读",
        }
        for row in metadata_rows
        if row.get("_target_exists") != "True"
    ]
    metadata_targets = {str(row.get("target_image", "")).strip().replace("\\", "/") for row in existing_metadata_rows}
    scanned_by_target = {str(row.get("target_image", "")): row for row in scanned_rows}
    metadata_path_mismatches: list[dict[str, str]] = []
    valid_metadata_rows: list[dict[str, str]] = []
    for row in existing_metadata_rows:
        target_image = str(row.get("target_image", "")).strip().replace("\\", "/")
        actual = scanned_by_target.get(target_image)
        metadata_split = str(row.get("split", "")).strip()
        metadata_label = str(row.get("label", "")).strip()
        if metadata_split not in SPLITS or metadata_label not in labels:
            valid_metadata_rows.append(row)
            continue
        if not actual:
            metadata_path_mismatches.append(
                {
                    "target_image": target_image,
                    "metadata_split": metadata_split,
                    "metadata_label": metadata_label,
                    "actual_split": "",
                    "actual_label": "",
                    "reason": "图片存在，但不在可训练的 train/val/test 标准目录中，或扩展名不属于可训练图片格式。",
                }
            )
            continue
        actual_split = str(actual.get("split", "")).strip()
        actual_label = str(actual.get("label", "")).strip()
        if metadata_split != actual_split or metadata_label != actual_label:
            metadata_path_mismatches.append(
                {
                    "target_image": target_image,
                    "metadata_split": metadata_split,
                    "metadata_label": metadata_label,
                    "actual_split": actual_split,
                    "actual_label": actual_label,
                    "reason": "metadata.csv 中的 split/label 与真实 ImageFolder 目录不一致。",
                }
            )
            continue
        valid_metadata_rows.append(row)
    unregistered_image_rows = [
        row for row in scanned_rows if metadata_rows and str(row.get("target_image", "")) not in metadata_targets
    ]
    rows = valid_metadata_rows if metadata_rows else scanned_rows
    split_counts: dict[str, dict[str, int]] = {split: {label: 0 for label in labels} for split in SPLITS}
    label_counts: dict[str, int] = {label: 0 for label in labels}
    unknown_labels: dict[str, int] = {}
    invalid_split_rows: list[dict[str, str]] = []
    hash_locations: dict[str, set[tuple[str, str]]] = {}

    def observe_row(row: dict[str, str], *, countable: bool) -> None:
        split = str(row.get("split", "")).strip()
        label = str(row.get("label", "")).strip()
        if split not in SPLITS:
            invalid_split_rows.append(
                {
                    "target_image": str(row.get("target_image", "")),
                    "split": split,
                    "label": label,
                }
            )
            return
        if label not in labels:
            if label:
                unknown_labels[label] = unknown_labels.get(label, 0) + 1
            return
        image_hash = str(row.get("image_hash", "")).strip()
        if image_hash:
            hash_locations.setdefault(image_hash, set()).add((split, label))
        if countable:
            split_counts[split][label] += 1
            label_counts[label] += 1

    for row in rows:
        observe_row(row, countable=True)
    for row in unregistered_image_rows:
        observe_row(row, countable=False)

    missing_labels = [label for label in labels if label_counts[label] == 0]
    low_total_labels = [label for label in labels if label_counts[label] < min_total_per_class]
    low_val_labels = [label for label in labels if split_counts["val"][label] < min_val_per_class]
    low_test_labels = [label for label in labels if split_counts["test"][label] < min_test_per_class]
    missing_high_risk_labels = [label for label in labels if label in HIGH_RISK_LABEL_IDS and label_counts[label] == 0]
    duplicate_leakage = [
        {
            "image_hash": image_hash,
            "locations": sorted([{"split": split, "label": label} for split, label in locations], key=lambda x: (x["split"], x["label"])),
        }
        for image_hash, locations in hash_locations.items()
        if len({split for split, _ in locations if split in SPLITS}) > 1 or len({label for _, label in locations}) > 1
    ]
    deficits = [
        {
            "label": label,
            "name": label_names.get(label, label),
            "current": label_counts[label],
            "need": max(0, min_total_per_class - label_counts[label]),
            "high_risk": label in HIGH_RISK_LABEL_IDS,
        }
        for label in labels
        if label_counts[label] < min_total_per_class
    ]
    deficits.sort(key=lambda item: (not item["high_risk"], -item["need"], item["label"]))
    metadata_quality = _metadata_quality(rows, source)
    metadata_gate_ok = bool(rows) and metadata_quality["rate"] >= min_metadata_completeness
    gates = [
        _gate("数据集已生成", root.exists() and bool(rows), f"{len(rows)} 张", "至少存在医生确认样本"),
        _gate("metadata图片存在", not missing_target_rows, f"缺失 {len(missing_target_rows)} 张", "metadata.csv中的 target_image 必须真实存在且可读"),
        _gate("真实目录已登记", not unregistered_image_rows, f"未登记 {len(unregistered_image_rows)} 张", "train/val/test中的图片必须出现在 metadata.csv"),
        _gate("metadata与目录一致", not metadata_path_mismatches, f"不一致 {len(metadata_path_mismatches)} 张", "metadata.csv中的 split/label 必须与真实 ImageFolder 路径一致"),
        _gate("集合划分合法", not invalid_split_rows, f"非法 split {len(invalid_split_rows)} 张", "split 只能是 train/val/test"),
        _gate("10类覆盖", not missing_labels, f"{len(labels) - len(missing_labels)}/{len(labels)} 类", "必须覆盖全部10类"),
        _gate("每类样本量", not low_total_labels, f"不足类别 {len(low_total_labels)} 个", f"每类不少于 {min_total_per_class} 张"),
        _gate("验证集样本量", not low_val_labels, f"不足类别 {len(low_val_labels)} 个", f"每类 val 不少于 {min_val_per_class} 张"),
        _gate("测试集样本量", not low_test_labels, f"不足类别 {len(low_test_labels)} 个", f"每类 test 不少于 {min_test_per_class} 张"),
        _gate("高风险类别覆盖", not missing_high_risk_labels, f"缺失 {len(missing_high_risk_labels)} 个", "bleeding/tumor_suspected/varices 必须覆盖"),
        _gate("跨集合重复泄漏", not duplicate_leakage, f"{len(duplicate_leakage)} 个重复哈希", "同一图片不得同时出现在 train/val/test 或不同标签"),
        _gate("未知标签", not unknown_labels, f"{sum(unknown_labels.values())} 张", "只允许标准10类标签"),
        _gate(
            "病例字段完整度",
            metadata_gate_ok,
            f"{metadata_quality['complete_rows']}/{metadata_quality['total_rows']} 张完整（{metadata_quality['rate'] * 100:.1f}%）",
            f"核心字段完整样本比例不低于 {min_metadata_completeness * 100:.0f}%",
        ),
    ]
    if missing_target_rows:
        status = "图片缺失"
        summary = "metadata.csv 中存在找不到真实图片的记录，这些样本不能计入训练，请重新整理数据集。"
    elif unregistered_image_rows:
        status = "目录未登记图片"
        summary = "真实 train/val/test 目录中存在 metadata.csv 未登记的图片，训练审计对象和实际训练数据不一致。"
    elif metadata_path_mismatches:
        status = "目录标签不一致"
        summary = "metadata.csv 中的 split/label 与真实 ImageFolder 目录不一致，训练脚本会按目录标签读取，必须先修正。"
    elif invalid_split_rows:
        status = "集合划分非法"
        summary = "metadata.csv 中存在非 train/val/test 的 split，这些样本不能计入训练，请先修正集合划分。"
    elif not rows:
        status = "未准备"
        summary = "尚未发现医生确认训练样本，请先在单图分析页保存医生复核结论，再一键整理训练集。"
    elif duplicate_leakage:
        status = "需清理重复"
        summary = "发现同一图片跨集合或跨标签重复，训练前必须清理，避免评估虚高。"
    elif missing_high_risk_labels:
        status = "缺高风险类"
        summary = "出血、疑似肿瘤或静脉曲张等高风险类别缺失，不能用于宣传完整多病种识别。"
    elif missing_labels or low_total_labels:
        status = "样本不足"
        summary = "数据集已生成，但类别覆盖或每类样本量不足，建议继续补医生确认样本。"
    elif low_val_labels or low_test_labels:
        status = "验证/测试不足"
        summary = "训练样本已有基础，但验证集或测试集不足，无法可靠证明错误率。"
    elif unknown_labels:
        status = "标签需清理"
        summary = "存在非标准标签，请先统一到10类标签体系。"
    elif not metadata_gate_ok:
        status = "病例字段不完整"
        summary = "训练图片已整理，但报告文字、图片质量、材料类型或医生复核意见等核心字段不完整，建议补齐后再训练。"
    else:
        status = "可开始受控训练"
        summary = "训练前数据门槛已满足，可启动多病种模型微调，训练后仍需模型准入审计。"

    return {
        "status": status,
        "passed": status == "可开始受控训练",
        "summary": summary,
        "dataset_root": str(root),
        "source": source,
        "total_samples": sum(label_counts.values()),
        "scanned_image_count": len(scanned_rows),
        "metadata_row_count": len(metadata_rows),
        "missing_target_images": missing_target_rows[:50],
        "unregistered_images": unregistered_image_rows[:50],
        "metadata_path_mismatches": metadata_path_mismatches[:50],
        "invalid_split_rows": invalid_split_rows[:50],
        "label_counts": {label: count for label, count in label_counts.items() if count},
        "split_counts": split_counts,
        "missing_labels": missing_labels,
        "low_total_labels": low_total_labels,
        "low_val_labels": low_val_labels,
        "low_test_labels": low_test_labels,
        "missing_high_risk_labels": missing_high_risk_labels,
        "unknown_labels": unknown_labels,
        "duplicate_leakage": duplicate_leakage[:50],
        "metadata_completeness_rate": metadata_quality["rate"],
        "metadata_complete_rows": metadata_quality["complete_rows"],
        "metadata_total_rows": metadata_quality["total_rows"],
        "metadata_field_coverage": metadata_quality["field_coverage"],
        "metadata_incomplete_examples": metadata_quality["incomplete_examples"],
        "collection_priority": deficits[:20],
        "gates": gates,
        "thresholds": {
            "min_total_per_class": min_total_per_class,
            "min_val_per_class": min_val_per_class,
            "min_test_per_class": min_test_per_class,
            "min_metadata_completeness": min_metadata_completeness,
        },
    }


def audit_default_doctor_dataset(root: str | Path, **kwargs: Any) -> dict[str, Any]:
    return audit_doctor_confirmed_dataset(default_doctor_dataset_root(root), **kwargs)


def build_dataset_audit_report(audit: dict[str, Any]) -> str:
    """Build a human-readable Markdown report for pre-training data readiness."""

    lines = [
        "# 多病种内镜模型训练前数据标准验收报告",
        "",
        f"- 数据集目录：`{audit.get('dataset_root', '')}`",
        f"- 当前状态：{audit.get('status', '未审计')}",
        f"- 样本总数：{audit.get('total_samples', 0)}",
        f"- 字段完整度：{float(audit.get('metadata_completeness_rate', 0.0)) * 100:.1f}%",
        "",
        audit.get("summary", ""),
        "",
        "## 验收门槛",
        "",
        "| 项目 | 是否通过 | 当前值 | 要求 |",
        "| --- | --- | --- | --- |",
    ]
    for gate in audit.get("gates", []):
        lines.append(
            f"| {gate.get('项目', '')} | {gate.get('是否通过', '')} | "
            f"{gate.get('当前值', '')} | {gate.get('要求', '')} |"
        )

    lines.extend(["", "## 标准10类样本分布", ""])
    label_counts = audit.get("label_counts", {})
    if label_counts:
        for label, count in sorted(label_counts.items()):
            lines.append(f"- `{label}`：{count} 张")
    else:
        lines.append("- 暂无有效标准标签样本")

    lines.extend(["", "## 字段覆盖情况", ""])
    coverage = audit.get("metadata_field_coverage", [])
    if coverage:
        lines.extend(["| 字段 | 必需 | 覆盖率 | 已填 | 缺失 |", "| --- | --- | ---: | ---: | ---: |"])
        for item in coverage:
            lines.append(
                f"| {item.get('name', item.get('key', ''))} | {'是' if item.get('required') else '否'} | "
                f"{float(item.get('rate', 0.0)) * 100:.1f}% | {item.get('present', 0)} | {item.get('missing', 0)} |"
            )
    else:
        lines.append("- 未发现 metadata.csv，无法证明病例字段完整。")

    priority = audit.get("collection_priority", [])
    lines.extend(["", "## 下一步优先补齐", ""])
    if priority:
        for item in priority[:10]:
            high_risk = "高风险类，优先补" if item.get("high_risk") else "常规补齐"
            lines.append(
                f"- `{item.get('label')}`（{item.get('name', '')}）：当前 {item.get('current', 0)} 张，"
                f"建议至少再补 {item.get('need', 0)} 张；{high_risk}。"
            )
    else:
        lines.append("- 当前类别样本量已达到设定门槛。")

    examples = audit.get("metadata_incomplete_examples", [])
    if examples:
        lines.extend(["", "## 字段不完整样本示例", ""])
        for item in examples[:10]:
            missing = "、".join(str(v) for v in item.get("missing_fields", []))
            lines.append(
                f"- `{item.get('target_image', '')}`：{item.get('split', '')}/{item.get('label', '')}，缺少 {missing}"
            )

    missing_targets = audit.get("missing_target_images", [])
    if missing_targets:
        lines.extend(["", "## metadata登记但图片缺失", ""])
        for item in missing_targets[:10]:
            lines.append(
                f"- `{item.get('target_image', '')}`：{item.get('split', '')}/{item.get('label', '')}，{item.get('reason', '')}"
            )

    unregistered = audit.get("unregistered_images", [])
    if unregistered:
        lines.extend(["", "## 真实目录中未登记图片", ""])
        for item in unregistered[:10]:
            lines.append(f"- `{item.get('target_image', '')}`：{item.get('split', '')}/{item.get('label', '')}")

    mismatches = audit.get("metadata_path_mismatches", [])
    if mismatches:
        lines.extend(["", "## metadata与真实目录不一致", ""])
        for item in mismatches[:10]:
            lines.append(
                f"- `{item.get('target_image', '')}`：metadata={item.get('metadata_split', '')}/{item.get('metadata_label', '')}，"
                f"真实目录={item.get('actual_split', '') or '未纳入训练目录'}/{item.get('actual_label', '') or '未纳入训练目录'}，"
                f"{item.get('reason', '')}"
            )

    invalid_splits = audit.get("invalid_split_rows", [])
    if invalid_splits:
        lines.extend(["", "## 非法集合划分", ""])
        for item in invalid_splits[:10]:
            lines.append(f"- `{item.get('target_image', '')}`：split=`{item.get('split', '')}`，label=`{item.get('label', '')}`")

    if audit.get("duplicate_leakage"):
        lines.extend(["", "## 需要清理的重复泄漏", ""])
        for item in audit.get("duplicate_leakage", [])[:10]:
            lines.append(f"- `{item.get('image_hash', '')}`：{item.get('locations', [])}")

    lines.extend(
        [
            "",
            "## 说明",
            "",
            "- 该报告只证明训练前数据是否达到软件设定门槛，不代表模型已经达到临床可用。",
            "- 正式展示前仍需训练后模型准入评估、外部测试集验证、医生复核和伦理/数据合规确认。",
            "- AI结果仅供医生复核参考，不作为独立诊断结论。",
        ]
    )
    return "\n".join(lines)
