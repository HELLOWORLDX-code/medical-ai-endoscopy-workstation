"""Shared multi-class classification metrics for training and validation."""

from __future__ import annotations

from typing import Any, Iterable


def confusion_matrix_from_indices(targets: Iterable[int], predictions: Iterable[int], num_classes: int) -> list[list[int]]:
    matrix = [[0 for _ in range(num_classes)] for _ in range(num_classes)]
    for target, prediction in zip(targets, predictions):
        if 0 <= int(target) < num_classes and 0 <= int(prediction) < num_classes:
            matrix[int(target)][int(prediction)] += 1
    return matrix


def compute_multiclass_metrics(
    labels: list[str],
    targets: Iterable[int],
    predictions: Iterable[int],
    *,
    high_risk_labels: set[str] | None = None,
    low_quality_label: str = "low_quality",
) -> dict[str, Any]:
    """Compute accuracy, sensitivity/recall, specificity and risk-focused metrics."""

    target_list = [int(value) for value in targets]
    prediction_list = [int(value) for value in predictions]
    matrix = confusion_matrix_from_indices(target_list, prediction_list, len(labels))
    total = sum(sum(row) for row in matrix)
    correct = sum(matrix[i][i] for i in range(len(labels)))
    per_class: dict[str, dict[str, float | int]] = {}
    recalls: list[float] = []
    high_risk_recalls: list[float] = []
    high_risk = high_risk_labels or set()
    low_quality_recall = None

    for i, label in enumerate(labels):
        tp = matrix[i][i]
        row_sum = sum(matrix[i])
        col_sum = sum(matrix[row][i] for row in range(len(labels)))
        fn = row_sum - tp
        fp = col_sum - tp
        tn = total - tp - fn - fp
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        specificity = tn / (tn + fp) if tn + fp else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        recalls.append(recall)
        if label in high_risk:
            high_risk_recalls.append(recall)
        if label == low_quality_label:
            low_quality_recall = recall
        per_class[label] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "sensitivity": round(recall, 4),
            "specificity": round(specificity, 4),
            "f1": round(f1, 4),
            "support": row_sum,
            "false_positive": fp,
            "false_negative": fn,
        }

    high_risk_recall_min = min(high_risk_recalls) if high_risk_recalls else None
    high_risk_recall_mean = sum(high_risk_recalls) / len(high_risk_recalls) if high_risk_recalls else None
    return {
        "accuracy": round(correct / total, 4) if total else 0.0,
        "balanced_accuracy": round(sum(recalls) / len(recalls), 4) if recalls else 0.0,
        "high_risk_recall_min": round(high_risk_recall_min, 4) if high_risk_recall_min is not None else None,
        "high_risk_recall_mean": round(high_risk_recall_mean, 4) if high_risk_recall_mean is not None else None,
        "low_quality_recall": round(low_quality_recall, 4) if low_quality_recall is not None else None,
        "per_class": per_class,
        "confusion_matrix": matrix,
    }
