"""Build a training-ready ImageFolder dataset from doctor-confirmed samples."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import hashlib
import random
import shutil
from pathlib import Path
from typing import Any

from .model_readiness import REQUIRED_LABEL_IDS
from .training_samples import load_training_manifest, training_sample_root


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
DATASET_METADATA_COLUMNS = [
    "split",
    "label",
    "image_hash",
    "image_name",
    "source_image",
    "target_image",
    "feedback_status",
    "doctor_note",
    "quality_level",
    "material_type",
    "analysis_route",
    "report_text_present",
    "yolo_findings",
    "yolo_max_confidence",
    "multiclass_label_id",
    "multiclass_confidence",
    "fusion_final_scene",
    "fusion_risk_level",
    "fusion_concordance_status",
    "fusion_primary_basis",
    "fusion_conflicts_json",
    "fusion_source_status_json",
]


@dataclass(frozen=True)
class SplitConfig:
    train_ratio: float = 0.7
    val_ratio: float = 0.15
    test_ratio: float = 0.15
    seed: int = 2026

    def validate(self) -> None:
        if self.train_ratio <= 0 or self.val_ratio < 0 or self.test_ratio < 0:
            raise ValueError("Split ratios must be non-negative and train_ratio must be positive.")
        total = self.train_ratio + self.val_ratio + self.test_ratio
        if total <= 0:
            raise ValueError("At least one split ratio must be positive.")


def default_doctor_dataset_root(root: str | Path) -> Path:
    return Path(root) / "runtime" / "doctor_confirmed_datasets" / "endoscopy_multiclass"


def _safe_reset_output(output_root: Path) -> None:
    """Clear a generated doctor-confirmed dataset directory only."""
    resolved = output_root.resolve()
    if "doctor_confirmed" not in resolved.as_posix():
        raise ValueError(f"Refusing to reset non-generated dataset path: {resolved}")
    if resolved.exists():
        shutil.rmtree(resolved)


def _copyable_row(row: dict[str, str], root: Path) -> tuple[Path, str] | None:
    label = str(row.get("standard_label", "")).strip()
    if label not in REQUIRED_LABEL_IDS:
        return None
    relative_image = str(row.get("relative_image_path", "")).strip().replace("\\", "/")
    if not relative_image:
        return None
    image_path = training_sample_root(root) / relative_image
    if not image_path.exists() or image_path.suffix.lower() not in IMAGE_EXTS:
        return None
    return image_path, label


def _split_names(count: int, config: SplitConfig) -> list[str]:
    if count <= 0:
        return []
    total = config.train_ratio + config.val_ratio + config.test_ratio
    train_count = max(1, int(count * config.train_ratio / total))
    val_count = int(count * config.val_ratio / total)
    if count >= 3 and config.val_ratio > 0:
        val_count = max(1, val_count)
    if train_count + val_count >= count and count > 1:
        train_count = max(1, count - val_count)
    test_count = count - train_count - val_count
    if count >= 3 and config.test_ratio > 0 and test_count == 0:
        if train_count > 1:
            train_count -= 1
        elif val_count > 1:
            val_count -= 1
        test_count = 1
    return ["train"] * train_count + ["val"] * val_count + ["test"] * max(0, test_count)


def _target_name(label: str, image_hash: str, image_name: str) -> str:
    suffix = Path(image_name).suffix.lower()
    if suffix not in IMAGE_EXTS:
        suffix = ".png"
    digest = hashlib.sha1(f"{label}:{image_hash}:{image_name}".encode("utf-8", errors="ignore")).hexdigest()[:12]
    return f"{label}_{digest}{suffix}"


def _write_dataset_card(output_root: Path, summary: dict[str, Any]) -> None:
    labels = summary.get("label_counts", {})
    lines = [
        "# 医生确认多病种训练数据集",
        "",
        "本目录由软件内医生复核闭环生成，只应保存在本机 `runtime/` 下。",
        "这些图片和元数据用于后续模型微调/验证，不应打进公开安装包。",
        "",
        "## 标签分布",
        "",
    ]
    if labels:
        lines.extend(f"- `{label}`：{count} 张" for label, count in sorted(labels.items()))
    else:
        lines.append("- 暂无可用样本")
    lines.extend(
        [
            "",
            "## 训练命令示例",
            "",
            "```powershell",
            f".venv\\Scripts\\python.exe tools\\train_multiclass_model.py --data \"{output_root}\" --scope-note \"doctor_confirmed_local_xinjiang_review\"",
            "```",
            "",
            "医学提醒：该数据集仍需医生确认、脱敏和本地验证；AI结果只能作为医生复核参考。",
        ]
    )
    (output_root / "DATASET_CARD.md").write_text("\n".join(lines), encoding="utf-8")


def prepare_doctor_confirmed_dataset(
    *,
    root: str | Path,
    output_root: str | Path | None = None,
    split_config: SplitConfig | None = None,
    reset: bool = True,
) -> dict[str, Any]:
    """Copy reviewed samples into train/val/test ImageFolder layout."""

    project_root = Path(root)
    out_root = Path(output_root) if output_root else default_doctor_dataset_root(project_root)
    config = split_config or SplitConfig()
    config.validate()
    rows = load_training_manifest(project_root)

    by_label: dict[str, list[tuple[dict[str, str], Path]]] = {label: [] for label in REQUIRED_LABEL_IDS}
    skipped: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        copyable = _copyable_row(row, project_root)
        if not copyable:
            skipped.append({"image_name": row.get("image_name", ""), "reason": "标签无效或图片缺失"})
            continue
        image_path, label = copyable
        image_hash = str(row.get("image_hash") or image_path.stem)
        key = (label, image_hash)
        if key in seen:
            skipped.append({"image_name": row.get("image_name", ""), "reason": "重复样本"})
            continue
        seen.add(key)
        by_label[label].append((row, image_path))

    if reset:
        _safe_reset_output(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    for split in ("train", "val", "test"):
        for label in REQUIRED_LABEL_IDS:
            (out_root / split / label).mkdir(parents=True, exist_ok=True)

    metadata_rows: list[dict[str, str]] = []
    label_counts: dict[str, int] = {}
    split_counts: dict[str, dict[str, int]] = {split: {} for split in ("train", "val", "test")}
    for label, items in by_label.items():
        rng = random.Random(config.seed + sum(ord(ch) for ch in label))
        shuffled = list(items)
        rng.shuffle(shuffled)
        splits = _split_names(len(shuffled), config)
        label_counts[label] = len(shuffled)
        for split, (row, image_path) in zip(splits, shuffled):
            image_hash = str(row.get("image_hash") or image_path.stem)
            target = out_root / split / label / _target_name(label, image_hash, row.get("image_name", image_path.name))
            shutil.copy2(image_path, target)
            split_counts[split][label] = split_counts[split].get(label, 0) + 1
            metadata_rows.append(
                {
                    "split": split,
                    "label": label,
                    "image_hash": image_hash,
                    "image_name": row.get("image_name", ""),
                    "source_image": str(image_path),
                    "target_image": str(target.relative_to(out_root)).replace("\\", "/"),
                    "feedback_status": row.get("feedback_status", ""),
                    "doctor_note": row.get("doctor_note", ""),
                    "quality_level": row.get("quality_level", ""),
                    "material_type": row.get("material_type", ""),
                    "analysis_route": row.get("analysis_route", ""),
                    "report_text_present": row.get("report_text_present", ""),
                    "yolo_findings": row.get("yolo_findings", ""),
                    "yolo_max_confidence": row.get("yolo_max_confidence", ""),
                    "multiclass_label_id": row.get("multiclass_label_id", ""),
                    "multiclass_confidence": row.get("multiclass_confidence", ""),
                    "fusion_final_scene": row.get("fusion_final_scene", ""),
                    "fusion_risk_level": row.get("fusion_risk_level", ""),
                    "fusion_concordance_status": row.get("fusion_concordance_status", ""),
                    "fusion_primary_basis": row.get("fusion_primary_basis", ""),
                    "fusion_conflicts_json": row.get("fusion_conflicts_json", ""),
                    "fusion_source_status_json": row.get("fusion_source_status_json", ""),
                }
            )

    metadata_path = out_root / "metadata.csv"
    with metadata_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=DATASET_METADATA_COLUMNS)
        writer.writeheader()
        writer.writerows(metadata_rows)

    summary = {
        "output_root": str(out_root),
        "metadata": str(metadata_path),
        "total_samples": len(metadata_rows),
        "label_counts": {label: count for label, count in label_counts.items() if count},
        "split_counts": split_counts,
        "skipped_count": len(skipped),
        "skipped": skipped[:50],
        "missing_labels": [label for label in REQUIRED_LABEL_IDS if label_counts.get(label, 0) == 0],
        "note": "本数据集来自医生确认样本库，默认位于 runtime 下，不会随安装包发布。",
    }
    _write_dataset_card(out_root, summary)
    return summary
