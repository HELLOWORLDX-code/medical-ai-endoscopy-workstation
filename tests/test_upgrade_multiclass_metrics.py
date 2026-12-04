import json

from tools.upgrade_multiclass_metrics import _upgrade_metrics_dict


def test_upgrade_metrics_dict_persists_extended_fields():
    upgraded = _upgrade_metrics_dict(
        {
            "labels": ["low_quality", "normal", "polyp"],
            "best_val_accuracy": 0.9,
            "confusion_matrix": [[2, 0, 0], [0, 1, 1], [0, 0, 2]],
            "scope_note": "pilot",
        }
    )

    encoded = json.dumps(upgraded, ensure_ascii=False)

    assert upgraded["accuracy"] == 0.8333
    assert upgraded["balanced_accuracy"] == 0.8333
    assert upgraded["low_quality_recall"] == 1.0
    assert upgraded["per_class"]["normal"]["specificity"] == 1.0
    assert "high_risk_recall_min" in upgraded
    assert "per_class" in encoded
