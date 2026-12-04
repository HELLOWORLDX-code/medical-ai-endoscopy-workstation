"""Upgrade an existing multi-class checkpoint/metrics file to extended metrics."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.classification_metrics import compute_multiclass_metrics
from src.model_readiness import HIGH_RISK_LABEL_IDS


def _targets_from_matrix(matrix: list[list[int]]) -> tuple[list[int], list[int]]:
    targets: list[int] = []
    predictions: list[int] = []
    for target_idx, row in enumerate(matrix):
        for pred_idx, count in enumerate(row):
            for _ in range(int(count)):
                targets.append(target_idx)
                predictions.append(pred_idx)
    return targets, predictions


def _upgrade_metrics_dict(data: dict) -> dict:
    labels = [str(item) for item in data.get("labels", [])]
    matrix = data.get("confusion_matrix", [])
    if not labels or not matrix:
        raise ValueError("metrics must contain labels and confusion_matrix")
    targets, predictions = _targets_from_matrix(matrix)
    extended = compute_multiclass_metrics(labels, targets, predictions, high_risk_labels=HIGH_RISK_LABEL_IDS)
    upgraded = dict(data)
    upgraded.update(
        {
            "accuracy": extended["accuracy"],
            "balanced_accuracy": extended["balanced_accuracy"],
            "high_risk_recall_min": extended["high_risk_recall_min"],
            "high_risk_recall_mean": extended["high_risk_recall_mean"],
            "low_quality_recall": extended["low_quality_recall"],
            "per_class": extended["per_class"],
            "confusion_matrix": extended["confusion_matrix"],
        }
    )
    return upgraded


def main() -> int:
    parser = argparse.ArgumentParser(description="Upgrade multiclass model metrics to extended format.")
    parser.add_argument("--checkpoint", default=str(ROOT / "models" / "endoscopy_multiclass.pt"))
    parser.add_argument("--metrics", default=str(ROOT / "models" / "endoscopy_multiclass.metrics.json"))
    args = parser.parse_args()

    metrics_path = Path(args.metrics)
    metrics_data = json.loads(metrics_path.read_text(encoding="utf-8"))
    upgraded_metrics = _upgrade_metrics_dict(metrics_data)
    metrics_path.write_text(json.dumps(upgraded_metrics, ensure_ascii=False, indent=2), encoding="utf-8")

    checkpoint_path = Path(args.checkpoint)
    if checkpoint_path.exists():
        import torch

        checkpoint = torch.load(checkpoint_path, map_location="cpu")
        ck_metrics = dict(checkpoint.get("metrics", {}))
        ck_metrics["labels"] = checkpoint.get("labels", upgraded_metrics.get("labels", []))
        if "confusion_matrix" not in ck_metrics:
            ck_metrics["confusion_matrix"] = upgraded_metrics["confusion_matrix"]
        upgraded_ck_metrics = _upgrade_metrics_dict({**upgraded_metrics, **ck_metrics})
        checkpoint["metrics"] = {
            **ck_metrics,
            **upgraded_ck_metrics,
        }
        torch.save(checkpoint, checkpoint_path)

    print(json.dumps({"metrics": str(metrics_path), "checkpoint": str(checkpoint_path), "upgraded": True}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
