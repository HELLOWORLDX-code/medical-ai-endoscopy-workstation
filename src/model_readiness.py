"""Readiness gates for the multi-class endoscopy image model.

The goal is to avoid treating a merely present checkpoint as a clinically
credible model. These checks are intentionally standard-library only so they
can run inside installers and startup preflight.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


REQUIRED_MULTICLASS_LABELS: list[dict[str, Any]] = [
    {"id": "normal", "name": "正常/未见明显异常", "high_risk": False},
    {"id": "gastritis", "name": "慢性胃炎/充血", "high_risk": False},
    {"id": "erosion", "name": "糜烂性胃炎", "high_risk": False},
    {"id": "ulcer", "name": "胃/十二指肠溃疡", "high_risk": False},
    {"id": "bleeding", "name": "出血/血痂/活动性出血", "high_risk": True},
    {"id": "polyp", "name": "息肉/隆起病变", "high_risk": False},
    {"id": "tumor_suspected", "name": "疑似肿瘤/占位", "high_risk": True},
    {"id": "barrett_reflux", "name": "Barrett食管/反流性食管炎", "high_risk": False},
    {"id": "varices", "name": "静脉曲张", "high_risk": True},
    {"id": "low_quality", "name": "质量差/非内镜图/报告单截图", "high_risk": False},
]

REQUIRED_LABEL_IDS = [item["id"] for item in REQUIRED_MULTICLASS_LABELS]
HIGH_RISK_LABEL_IDS = {item["id"] for item in REQUIRED_MULTICLASS_LABELS if item["high_risk"]}
REQUIRED_QUALITY_LABELS: list[dict[str, Any]] = [
    {"id": "clear_endoscopy", "name": "清晰内镜图", "reject": False},
    {"id": "report_sheet", "name": "报告单截图/纸质报告照片", "reject": True},
    {"id": "low_quality", "name": "低质量图：模糊/过暗/反光", "reject": True},
    {"id": "non_endoscopy", "name": "非内镜/信息不足图片", "reject": True},
]
REQUIRED_QUALITY_LABEL_IDS = [item["id"] for item in REQUIRED_QUALITY_LABELS]
QUALITY_REJECT_LABEL_IDS = {item["id"] for item in REQUIRED_QUALITY_LABELS if item["reject"]}

DEFAULT_MIN_SUPPORT_PER_CLASS = 300
DEFAULT_MIN_ACCURACY = 0.85
DEFAULT_MIN_RECALL = 0.80
DEFAULT_MIN_HIGH_RISK_RECALL = 0.90
DEFAULT_MIN_LOW_QUALITY_RECALL = 0.85
DEFAULT_QUALITY_MIN_SUPPORT_PER_CLASS = 200
DEFAULT_QUALITY_MIN_ACCURACY = 0.90
DEFAULT_QUALITY_MIN_RECALL = 0.85
DEFAULT_QUALITY_MIN_REJECT_RECALL = 0.95
DEFAULT_QUALITY_MIN_CLEAR_PRECISION = 0.85
PILOT_SCOPE_MARKERS = ("pilot", "public_dataset_not_doctor_confirmed", "not_doctor_confirmed")


def load_metrics_file(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    if not target.exists():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except Exception:
        return default


def _labels_from_metrics(metrics: dict[str, Any]) -> list[str]:
    labels = metrics.get("labels") or metrics.get("label_ids") or []
    if isinstance(labels, list):
        return [str(item) for item in labels if str(item)]
    return []


def _per_class_from_metrics(metrics: dict[str, Any]) -> dict[str, dict[str, float | int]]:
    raw = metrics.get("per_class")
    if isinstance(raw, dict):
        return {
            str(label): {
                "precision": _float(values.get("precision")),
                "recall": _float(values.get("recall")),
                "specificity": _float(values.get("specificity")),
                "f1": _float(values.get("f1")),
                "support": _int(values.get("support")),
            }
            for label, values in raw.items()
            if isinstance(values, dict)
        }

    report = metrics.get("classification_report")
    if isinstance(report, dict):
        result: dict[str, dict[str, float | int]] = {}
        for label, values in report.items():
            if not isinstance(values, dict):
                continue
            result[str(label)] = {
                "precision": _float(values.get("precision")),
                "recall": _float(values.get("recall")),
                "specificity": _float(values.get("specificity")),
                "f1": _float(values.get("f1-score", values.get("f1"))),
                "support": _int(values.get("support")),
            }
        return result
    return {}


def _accuracy_from_metrics(
    metrics: dict[str, Any],
    *,
    allow_best_val_accuracy: bool = True,
    allow_report_accuracy: bool = True,
) -> float | None:
    keys = ("accuracy", "best_val_accuracy") if allow_best_val_accuracy else ("accuracy",)
    for key in keys:
        if key in metrics:
            return _float(metrics.get(key))
    if not allow_report_accuracy:
        return None
    report = metrics.get("classification_report")
    if isinstance(report, dict) and "accuracy" in report:
        return _float(report.get("accuracy"))
    return None


def _gate(name: str, passed: bool, value: str, requirement: str) -> dict[str, Any]:
    return {
        "项目": name,
        "是否通过": "通过" if passed else "未通过",
        "当前值": value,
        "要求": requirement,
        "ok": passed,
    }


def assess_multiclass_readiness(
    metrics: dict[str, Any] | None,
    *,
    min_support_per_class: int = DEFAULT_MIN_SUPPORT_PER_CLASS,
    min_accuracy: float = DEFAULT_MIN_ACCURACY,
    min_recall: float = DEFAULT_MIN_RECALL,
    min_high_risk_recall: float = DEFAULT_MIN_HIGH_RISK_RECALL,
    min_low_quality_recall: float = DEFAULT_MIN_LOW_QUALITY_RECALL,
) -> dict[str, Any]:
    """Assess whether the multi-class model is only a pilot or ready for validation."""

    data = metrics or {}
    labels = _labels_from_metrics(data)
    present = set(labels)
    required = set(REQUIRED_LABEL_IDS)
    missing_labels = [label for label in REQUIRED_LABEL_IDS if label not in present]
    extra_labels = [label for label in labels if label not in required]
    label_set_ok = not missing_labels and not extra_labels
    scope_note = str(data.get("scope_note", ""))
    is_pilot_scope = any(marker in scope_note.lower() for marker in PILOT_SCOPE_MARKERS)
    per_class = _per_class_from_metrics(data)
    accuracy = _accuracy_from_metrics(data)

    supports = {label: _int(per_class.get(label, {}).get("support")) for label in labels}
    recalls = {label: _float(per_class.get(label, {}).get("recall")) for label in labels}
    low_support_labels = [
        label for label in REQUIRED_LABEL_IDS if label in present and supports.get(label, 0) < min_support_per_class
    ]
    low_recall_labels = [
        label for label in REQUIRED_LABEL_IDS if label in present and recalls.get(label, 0.0) < min_recall
    ]
    missing_high_risk_labels = [label for label in REQUIRED_LABEL_IDS if label in HIGH_RISK_LABEL_IDS and label not in present]
    high_risk_low_recall = [
        label
        for label in REQUIRED_LABEL_IDS
        if label in HIGH_RISK_LABEL_IDS and label in present and recalls.get(label, 0.0) < min_high_risk_recall
    ]
    has_eval = bool(per_class)
    low_quality_recall = recalls.get("low_quality") if "low_quality" in present else None
    low_quality_gate_ok = has_eval and low_quality_recall is not None and low_quality_recall >= min_low_quality_recall
    high_risk_gate_ok = has_eval and not missing_high_risk_labels and not high_risk_low_recall
    gates = [
        _gate(
            "标签集合严格匹配",
            label_set_ok,
            f"缺失 {len(missing_labels)} 个，额外 {len(extra_labels)} 个",
            "必须且只能包含规定的10个正式病种标签",
        ),
        _gate("10类标签覆盖", not missing_labels, f"{len(present & required)}/{len(required)}类", "必须覆盖全部10类"),
        _gate("医生确认样本量", not low_support_labels and has_eval, f"每类最少 {min(supports.values()) if supports else 0} 张", f"每类不少于 {min_support_per_class} 张"),
        _gate("总体准确率", accuracy is not None and accuracy >= min_accuracy, f"{accuracy:.3f}" if accuracy is not None else "缺失", f"不低于 {min_accuracy:.2f}"),
        _gate("各类别召回率", not low_recall_labels and has_eval, f"低召回类别 {len(low_recall_labels)} 个", f"每类召回率不低于 {min_recall:.2f}"),
        _gate(
            "高风险漏检控制",
            high_risk_gate_ok,
            f"缺失高风险类别 {len(missing_high_risk_labels)} 个，低召回 {len(high_risk_low_recall)} 个",
            f"出血/疑似肿瘤/静脉曲张必须存在且召回率不低于 {min_high_risk_recall:.2f}",
        ),
        _gate(
            "低质量拒识能力",
            low_quality_gate_ok,
            f"{low_quality_recall:.3f}" if low_quality_recall is not None else "缺失",
            f"low_quality 召回率不低于 {min_low_quality_recall:.2f}",
        ),
        _gate("数据来源说明", not is_pilot_scope and bool(scope_note), scope_note or "缺失", "必须说明医生确认数据和本地验证范围"),
    ]

    if not data or not labels:
        status = "待训练"
        summary = "尚未发现可用于验收的多病种模型指标，请先整理医生确认样本并训练。"
    elif not label_set_ok or is_pilot_scope:
        status = "已就绪（试验版）"
        summary = "当前模型只能用于演示或方法验证，不能作为完整多病种识别能力宣传。"
    elif not has_eval:
        status = "缺少评估证据"
        summary = "模型文件存在，但缺少逐类召回率、样本量和混淆矩阵等评估证据。"
    elif low_support_labels:
        status = "待补医生确认样本"
        summary = "部分类别医生确认样本不足，建议优先补齐新疆/中国人群脱敏样本。"
    elif accuracy is None or accuracy < min_accuracy or low_recall_labels or high_risk_low_recall or not low_quality_gate_ok:
        status = "待优化"
        summary = "模型已覆盖标签，但准确率、高风险召回率或低质量拒识能力未达到受控验证门槛。"
    else:
        status = "可进入受控验证"
        summary = "模型达到软件内置准入门槛，可进入医生复核下的受控验证，仍不能替代诊断。"

    passed = status == "可进入受控验证"
    return {
        "status": status,
        "passed": passed,
        "summary": summary,
        "labels": labels,
        "required_labels": REQUIRED_LABEL_IDS,
        "missing_labels": missing_labels,
        "extra_labels": extra_labels,
        "low_support_labels": low_support_labels,
        "low_recall_labels": low_recall_labels,
        "missing_high_risk_labels": missing_high_risk_labels,
        "high_risk_low_recall_labels": high_risk_low_recall,
        "low_quality_recall": low_quality_recall,
        "accuracy": accuracy,
        "scope_note": scope_note,
        "gates": gates,
        "thresholds": {
            "min_support_per_class": min_support_per_class,
            "min_accuracy": min_accuracy,
            "min_recall": min_recall,
            "min_high_risk_recall": min_high_risk_recall,
            "min_low_quality_recall": min_low_quality_recall,
        },
    }


def assess_quality_model_readiness(
    metrics: dict[str, Any] | None,
    *,
    min_support_per_class: int = DEFAULT_QUALITY_MIN_SUPPORT_PER_CLASS,
    min_accuracy: float = DEFAULT_QUALITY_MIN_ACCURACY,
    min_recall: float = DEFAULT_QUALITY_MIN_RECALL,
    min_reject_recall: float = DEFAULT_QUALITY_MIN_REJECT_RECALL,
    min_clear_precision: float = DEFAULT_QUALITY_MIN_CLEAR_PRECISION,
) -> dict[str, Any]:
    """Assess whether the image quality/material classifier is ready to gate models."""

    data = metrics or {}
    labels = _labels_from_metrics(data)
    present = set(labels)
    required = set(REQUIRED_QUALITY_LABEL_IDS)
    missing_labels = [label for label in REQUIRED_QUALITY_LABEL_IDS if label not in present]
    extra_labels = [label for label in labels if label not in required]
    label_set_ok = not missing_labels and not extra_labels
    scope_note = str(data.get("scope_note", ""))
    is_pilot_scope = any(marker in scope_note.lower() for marker in PILOT_SCOPE_MARKERS)
    per_class = _per_class_from_metrics(data)
    accuracy = _accuracy_from_metrics(data, allow_best_val_accuracy=False, allow_report_accuracy=False)
    has_eval = bool(per_class)

    supports = {label: _int(per_class.get(label, {}).get("support")) for label in labels}
    recalls = {label: _float(per_class.get(label, {}).get("recall")) for label in labels}
    precisions = {label: _float(per_class.get(label, {}).get("precision")) for label in labels}
    low_support_labels = [
        label for label in REQUIRED_QUALITY_LABEL_IDS if label in present and supports.get(label, 0) < min_support_per_class
    ]
    low_recall_labels = [
        label for label in REQUIRED_QUALITY_LABEL_IDS if label in present and recalls.get(label, 0.0) < min_recall
    ]
    missing_reject_labels = [label for label in REQUIRED_QUALITY_LABEL_IDS if label in QUALITY_REJECT_LABEL_IDS and label not in present]
    reject_low_recall = [
        label
        for label in REQUIRED_QUALITY_LABEL_IDS
        if label in QUALITY_REJECT_LABEL_IDS and label in present and recalls.get(label, 0.0) < min_reject_recall
    ]
    clear_precision = precisions.get("clear_endoscopy") if "clear_endoscopy" in present else None
    clear_precision_ok = has_eval and clear_precision is not None and clear_precision >= min_clear_precision

    gates = [
        _gate(
            "质量标签集合严格匹配",
            label_set_ok,
            f"缺失 {len(missing_labels)} 个，额外 {len(extra_labels)} 个",
            "必须且只能包含规定的4个质量门控标签",
        ),
        _gate("4类质量标签覆盖", not missing_labels, f"{len(present & required)}/{len(required)}类", "必须覆盖清晰内镜图/报告单/低质量/非内镜4类"),
        _gate("质量标注样本量", not low_support_labels and has_eval, f"每类最少 {min(supports.values()) if supports else 0} 张", f"每类不少于 {min_support_per_class} 张"),
        _gate("总体准确率", accuracy is not None and accuracy >= min_accuracy, f"{accuracy:.3f}" if accuracy is not None else "缺失", f"不低于 {min_accuracy:.2f}"),
        _gate("各类别召回率", not low_recall_labels and has_eval, f"低召回类别 {len(low_recall_labels)} 个", f"每类召回率不低于 {min_recall:.2f}"),
        _gate(
            "拒识类召回率",
            has_eval and not missing_reject_labels and not reject_low_recall,
            f"缺失拒识类 {len(missing_reject_labels)} 个，低召回 {len(reject_low_recall)} 个",
            f"报告单/低质量/非内镜召回率不低于 {min_reject_recall:.2f}",
        ),
        _gate(
            "清晰图误拦截控制",
            clear_precision_ok,
            f"{clear_precision:.3f}" if clear_precision is not None else "缺失",
            f"clear_endoscopy precision 不低于 {min_clear_precision:.2f}",
        ),
        _gate("数据来源说明", not is_pilot_scope and bool(scope_note), scope_note or "缺失", "必须说明医生确认/本地质量标注和验证范围"),
    ]

    if not data or not labels:
        status = "待训练（当前使用启发式兜底）"
        summary = "尚未发现图片质量模型指标，当前使用内置启发式质量门控。"
    elif not label_set_ok or is_pilot_scope:
        status = "已就绪（试验版）"
        summary = "质量模型只适合演示或内部验证，未达到完整质量门控准入。"
    elif not has_eval:
        status = "缺少评估证据"
        summary = "质量模型文件存在，但缺少逐类召回率、样本量和混淆矩阵等评估证据。"
    elif low_support_labels:
        status = "待补质量标注样本"
        summary = "部分类别质量标注样本不足，建议补齐报告单、低质量、非内镜和清晰内镜图。"
    elif accuracy is None or accuracy < min_accuracy or low_recall_labels or reject_low_recall or not clear_precision_ok:
        status = "待优化"
        summary = "质量模型已覆盖标签，但准确率、拒识召回或清晰图误拦截控制未达门槛。"
    else:
        status = "可进入受控验证"
        summary = "质量模型达到准入门槛，可在医生复核下辅助材料门控，仍需持续监测误拦截。"

    return {
        "status": status,
        "passed": status == "可进入受控验证",
        "summary": summary,
        "labels": labels,
        "required_labels": REQUIRED_QUALITY_LABEL_IDS,
        "missing_labels": missing_labels,
        "extra_labels": extra_labels,
        "low_support_labels": low_support_labels,
        "low_recall_labels": low_recall_labels,
        "missing_reject_labels": missing_reject_labels,
        "reject_low_recall_labels": reject_low_recall,
        "clear_endoscopy_precision": clear_precision,
        "accuracy": accuracy,
        "scope_note": scope_note,
        "gates": gates,
        "thresholds": {
            "min_support_per_class": min_support_per_class,
            "min_accuracy": min_accuracy,
            "min_recall": min_recall,
            "min_reject_recall": min_reject_recall,
            "min_clear_precision": min_clear_precision,
        },
    }
