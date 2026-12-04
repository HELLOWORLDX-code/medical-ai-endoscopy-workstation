"""Doctor review feedback persistence for image analysis results."""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import Any


FEEDBACK_COLUMNS = [
    "created_at",
    "image_name",
    "image_hash",
    "ai_result",
    "feedback_status",
    "corrected_label",
    "doctor_note",
    "finding_count",
    "max_confidence",
    "standard_label",
    "training_sample_saved",
    "training_sample_path",
]


def feedback_path(root: str | Path) -> Path:
    return Path(root) / "runtime" / "doctor_review_feedback.csv"


def _max_confidence(yolo_detection: dict[str, Any] | None) -> float:
    findings = (yolo_detection or {}).get("findings", [])
    return max((float(item.get("confidence", 0.0)) for item in findings), default=0.0)


def build_feedback_row(
    *,
    image_name: str,
    image_hash: str,
    ai_result: str,
    feedback_status: str,
    corrected_label: str,
    doctor_note: str,
    yolo_detection: dict[str, Any] | None = None,
    standard_label: str = "",
    training_sample_saved: bool = False,
    training_sample_path: str = "",
) -> dict[str, Any]:
    findings = (yolo_detection or {}).get("findings", [])
    return {
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "image_name": image_name,
        "image_hash": image_hash,
        "ai_result": ai_result,
        "feedback_status": feedback_status,
        "corrected_label": corrected_label,
        "doctor_note": doctor_note,
        "finding_count": len(findings),
        "max_confidence": round(_max_confidence(yolo_detection), 4),
        "standard_label": standard_label,
        "training_sample_saved": training_sample_saved,
        "training_sample_path": training_sample_path,
    }


def append_feedback(row: dict[str, Any], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    exists = target.exists()
    with target.open("a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=FEEDBACK_COLUMNS)
        if not exists:
            writer.writeheader()
        writer.writerow({key: row.get(key, "") for key in FEEDBACK_COLUMNS})
    return target


def load_feedback_rows(path: str | Path, limit: int = 50) -> list[dict[str, str]]:
    target = Path(path)
    if not target.exists():
        return []
    with target.open("r", newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    return rows[-limit:]
