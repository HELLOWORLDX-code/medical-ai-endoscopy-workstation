from src.classification_metrics import compute_multiclass_metrics


def test_compute_multiclass_metrics_includes_specificity_and_risk_metrics():
    labels = ["normal", "low_quality", "tumor_suspected"]
    targets = [0, 0, 1, 1, 2, 2]
    predictions = [0, 1, 1, 1, 2, 0]

    result = compute_multiclass_metrics(
        labels,
        targets,
        predictions,
        high_risk_labels={"tumor_suspected"},
    )

    assert result["accuracy"] == 0.6667
    assert result["balanced_accuracy"] == 0.6667
    assert result["high_risk_recall_mean"] == 0.5
    assert result["low_quality_recall"] == 1.0
    assert result["high_risk_recall_min"] == 0.5
    assert result["confusion_matrix"] == [[1, 1, 0], [0, 2, 0], [1, 0, 1]]
    assert result["per_class"]["normal"]["precision"] == 0.5
    assert result["per_class"]["normal"]["recall"] == 0.5
    assert result["per_class"]["normal"]["sensitivity"] == 0.5
    assert result["per_class"]["normal"]["specificity"] == 0.75
    assert result["per_class"]["normal"]["f1"] == 0.5
    assert result["per_class"]["normal"]["support"] == 2
    assert result["per_class"]["normal"]["false_positive"] == 1
    assert result["per_class"]["tumor_suspected"]["false_negative"] == 1
