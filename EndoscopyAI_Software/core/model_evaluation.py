from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .safety_guard import INTERNAL_VALIDATION_NOTICE, data_root


METRIC_FIELDS = [
    "Precision",
    "Recall",
    "F1",
    "mAP50",
    "mAP50-95",
    "每类准确率",
    "每类召回率",
    "混淆矩阵",
    "漏检样本列表",
    "假阳性样本列表",
    "医生复核一致率",
    "患者级统计",
    "病灶级统计",
    "图片级统计",
]


def empty_validation_result() -> dict[str, Any]:
    return {
        "status": "尚未导入正式验证结果",
        "metrics": {field: None for field in METRIC_FIELDS},
        "notice": INTERNAL_VALIDATION_NOTICE,
    }


def load_validation_result(path: str | Path | None = None) -> dict[str, Any]:
    source = Path(path) if path else data_root() / "outputs" / "validation" / "latest_metrics.json"
    if not source.is_file():
        return empty_validation_result()
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except Exception:
        return empty_validation_result()
    result = empty_validation_result()
    result["status"] = str(data.get("status") or "已载入内部验证结果")
    metrics = data.get("metrics") if isinstance(data.get("metrics"), dict) else data
    result["metrics"] = {field: metrics.get(field) for field in METRIC_FIELDS}
    result["source"] = str(source)
    return result


def latest_batch_summary() -> dict[str, Any]:
    runs_root = data_root() / "outputs" / "runs"
    candidates = sorted(
        runs_root.glob("run_*_batch/run_summary_v24.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    ) if runs_root.is_dir() else []
    if not candidates:
        return {}
    try:
        return json.loads(candidates[0].read_text(encoding="utf-8"))
    except Exception:
        return {}
