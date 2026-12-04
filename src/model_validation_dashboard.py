"""Helpers for showing model validation evidence inside the Streamlit UI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def default_multiclass_eval_path(app_root: str | Path) -> Path:
    return Path(app_root) / "outputs" / "multiclass_eval.metrics.json"


def default_quality_eval_path(app_root: str | Path) -> Path:
    return Path(app_root) / "outputs" / "quality_eval.metrics.json"


def default_scene_advice_eval_path(app_root: str | Path) -> Path:
    return Path(app_root) / "outputs" / "scene_advice_eval.metrics.json"


def load_multiclass_eval_metrics(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    if not target.exists():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def load_quality_eval_metrics(path: str | Path) -> dict[str, Any]:
    return load_multiclass_eval_metrics(path)


def load_scene_advice_eval_metrics(path: str | Path) -> dict[str, Any]:
    return load_multiclass_eval_metrics(path)


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _percent(value: Any) -> str:
    return f"{_float(value) * 100:.1f}%"


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def summarize_multiclass_eval(metrics: dict[str, Any] | None) -> dict[str, Any]:
    data = metrics or {}
    if not data:
        return {
            "available": False,
            "decision": "尚未生成离线验收报告",
            "summary": "请先运行多病种模型离线评估，生成 outputs/multiclass_eval.metrics.json。",
            "failure_reasons": [],
            "per_class_rows": [],
        }

    acceptance = _dict(data.get("acceptance"))
    readiness = _dict(data.get("readiness"))
    contract = _dict(data.get("dataset_contract"))
    per_class = _dict(data.get("per_class"))
    expected_by_class = _dict(data.get("expected_by_class"))
    unavailable_by_class = _dict(data.get("unavailable_by_class"))

    labels = _list(data.get("labels"))
    rows = []
    for label in labels:
        label_text = str(label)
        item = _dict(per_class.get(label_text))
        rows.append(
            {
                "类别": label_text,
                "测试样本": int(expected_by_class.get(label_text, 0) or 0),
                "推理不可用": int(unavailable_by_class.get(label_text, 0) or 0),
                "可评估样本": int(item.get("support", 0) or 0),
                "召回率": _percent(item.get("recall", 0.0)),
                "精确率": _percent(item.get("precision", 0.0)),
                "F1": _percent(item.get("f1", 0.0)),
                "假阴性": int(item.get("false_negative", 0) or 0),
                "假阳性": int(item.get("false_positive", 0) or 0),
            }
        )

    failure_reasons = [str(item) for item in _list(acceptance.get("failure_reasons")) if str(item)]
    decision = str(acceptance.get("decision") or "未生成验收结论")
    return {
        "available": True,
        "decision": decision,
        "acceptance_passed": bool(acceptance.get("passed", False)),
        "readiness_status": readiness.get("status", "未评估"),
        "formal_label_contract": bool(contract.get("formal_passed", contract.get("passed", False))),
        "evaluation_allowed": bool(contract.get("evaluation_allowed", False)),
        "images": int(data.get("images", 0) or 0),
        "available_images": int(data.get("available", 0) or 0),
        "unavailable_images": int(data.get("unavailable", 0) or 0),
        "inference_coverage": _percent(data.get("inference_coverage", 0.0)),
        "accuracy": _percent(data.get("accuracy", 0.0)),
        "balanced_accuracy": _percent(data.get("balanced_accuracy", 0.0)),
        "high_risk_recall_min": data.get("high_risk_recall_min"),
        "low_quality_recall": data.get("low_quality_recall"),
        "failure_reasons": failure_reasons,
        "per_class_rows": rows,
        "summary": (
            f"{decision}；测试图片 {int(data.get('images', 0) or 0)} 张，"
            f"推理可用 {int(data.get('available', 0) or 0)} 张，覆盖率 {_percent(data.get('inference_coverage', 0.0))}。"
        ),
    }


def summarize_quality_eval(metrics: dict[str, Any] | None) -> dict[str, Any]:
    data = metrics or {}
    if not data:
        return {
            "available": False,
            "decision": "尚未生成图片质量模型验收报告",
            "summary": "请先运行图片质量模型离线评估，生成 outputs/quality_eval.metrics.json。",
            "failure_reasons": [],
            "per_class_rows": [],
        }

    acceptance = _dict(data.get("acceptance"))
    readiness = _dict(data.get("readiness"))
    contract = _dict(data.get("dataset_contract"))
    per_class = _dict(data.get("per_class"))
    expected_by_class = _dict(data.get("expected_by_class"))
    unavailable_by_class = _dict(data.get("unavailable_by_class"))

    labels = _list(data.get("labels"))
    rows = []
    for label in labels:
        label_text = str(label)
        item = _dict(per_class.get(label_text))
        rows.append(
            {
                "类别": label_text,
                "测试样本": int(expected_by_class.get(label_text, 0) or 0),
                "推理不可用": int(unavailable_by_class.get(label_text, 0) or 0),
                "可评估样本": int(item.get("support", 0) or 0),
                "召回率": _percent(item.get("recall", 0.0)),
                "精确率": _percent(item.get("precision", 0.0)),
                "F1": _percent(item.get("f1", 0.0)),
                "假阴性": int(item.get("false_negative", 0) or 0),
                "假阳性": int(item.get("false_positive", 0) or 0),
            }
        )

    failure_reasons = [str(item) for item in _list(acceptance.get("failure_reasons")) if str(item)]
    decision = str(acceptance.get("decision") or "未生成验收结论")
    return {
        "available": True,
        "decision": decision,
        "acceptance_passed": bool(acceptance.get("passed", False)),
        "readiness_status": readiness.get("status", "未评估"),
        "formal_label_contract": bool(contract.get("formal_passed", contract.get("passed", False))),
        "evaluation_allowed": bool(contract.get("evaluation_allowed", False)),
        "images": int(data.get("images", 0) or 0),
        "available_images": int(data.get("available", 0) or 0),
        "unavailable_images": int(data.get("unavailable", 0) or 0),
        "inference_coverage": _percent(data.get("inference_coverage", 0.0)),
        "accuracy": _percent(data.get("accuracy", 0.0)),
        "balanced_accuracy": _percent(data.get("balanced_accuracy", 0.0)),
        "rejection_recall_min": data.get("rejection_recall_min"),
        "clear_endoscopy_precision": data.get("clear_endoscopy_precision"),
        "failure_reasons": failure_reasons,
        "per_class_rows": rows,
        "summary": (
            f"{decision}；测试图片 {int(data.get('images', 0) or 0)} 张，"
            f"推理可用 {int(data.get('available', 0) or 0)} 张，覆盖率 {_percent(data.get('inference_coverage', 0.0))}。"
        ),
    }


def summarize_scene_advice_eval(metrics: dict[str, Any] | None) -> dict[str, Any]:
    data = metrics or {}
    if not data:
        return {
            "available": False,
            "decision": "尚未生成建议模板验收报告",
            "summary": "请先运行建议模板安全与差异化验收，生成 outputs/scene_advice_eval.metrics.json。",
            "failure_reasons": [],
            "rows": [],
        }
    rows = _list(data.get("rows"))
    failure_reasons = [str(item) for item in _list(data.get("failure_reasons")) if str(item)]
    passed = bool(data.get("passed", False))
    return {
        "available": True,
        "acceptance_passed": passed,
        "decision": "通过" if passed else "未通过",
        "total_scenes": int(data.get("total_scenes", 0) or 0),
        "failed_scenes": int(data.get("failed_scenes", 0) or 0),
        "image_scene_count": int(data.get("image_scene_count", 0) or 0),
        "report_scene_count": int(data.get("report_scene_count", 0) or 0),
        "unique_signature_count": int(data.get("unique_signature_count", 0) or 0),
        "min_unique_signature_count": int(data.get("min_unique_signature_count", 0) or 0),
        "risk_levels": _list(data.get("risk_levels")),
        "failure_reasons": failure_reasons,
        "rows": rows,
        "summary": (
            f"{'通过' if passed else '未通过'}；覆盖 {int(data.get('total_scenes', 0) or 0)} 个建议场景，"
            f"唯一建议签名 {int(data.get('unique_signature_count', 0) or 0)} 个，失败 {int(data.get('failed_scenes', 0) or 0)} 个。"
        ),
    }


def multiclass_eval_command(data_path: str = r"runtime\doctor_confirmed_datasets\endoscopy_multiclass\test") -> str:
    return (
        r'.\.venv\Scripts\python.exe tools\evaluate_multiclass_model.py '
        f'--data "{data_path}" '
        r'--scope-note doctor_confirmed_xinjiang_external_validation_v1 --strict'
    )


def quality_eval_command(data_path: str = r"datasets\endoscopy_quality\test") -> str:
    return (
        r'.\.venv\Scripts\python.exe tools\evaluate_quality_model.py '
        f'--data "{data_path}" '
        r'--scope-note doctor_confirmed_xinjiang_quality_validation_v1'
    )


def scene_advice_eval_command() -> str:
    return r".\.venv\Scripts\python.exe tools\evaluate_scene_advice.py"
