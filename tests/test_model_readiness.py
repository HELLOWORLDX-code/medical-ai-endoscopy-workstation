from src.model_readiness import (
    REQUIRED_LABEL_IDS,
    REQUIRED_QUALITY_LABEL_IDS,
    assess_multiclass_readiness,
    assess_quality_model_readiness,
)


def _complete_multiclass_metrics(**overrides):
    per_class = {
        label: {"precision": 0.92, "recall": 0.91, "f1": 0.915, "support": 320}
        for label in REQUIRED_LABEL_IDS
    }
    metrics = {
        "labels": REQUIRED_LABEL_IDS,
        "accuracy": 0.9,
        "per_class": per_class,
        "scope_note": "doctor_confirmed_xinjiang_china_validation_v1",
    }
    metrics.update(overrides)
    return metrics


def _complete_quality_metrics(**overrides):
    per_class = {
        label: {"precision": 0.93, "recall": 0.96, "f1": 0.945, "support": 240}
        for label in REQUIRED_QUALITY_LABEL_IDS
    }
    metrics = {
        "labels": REQUIRED_QUALITY_LABEL_IDS,
        "accuracy": 0.94,
        "per_class": per_class,
        "scope_note": "doctor_confirmed_xinjiang_quality_validation_v1",
    }
    metrics.update(overrides)
    return metrics


def test_pilot_model_missing_labels_is_not_formal_ready():
    result = assess_multiclass_readiness(
        {
            "labels": ["low_quality", "normal", "polyp"],
            "accuracy": 0.95,
            "per_class": {
                "low_quality": {"recall": 0.95, "support": 300},
                "normal": {"recall": 0.95, "support": 300},
                "polyp": {"recall": 0.95, "support": 300},
            },
            "scope_note": "pilot_public_dataset_not_doctor_confirmed",
        }
    )

    assert result["passed"] is False
    assert "bleeding" in result["missing_labels"]
    assert result["missing_high_risk_labels"] == ["bleeding", "tumor_suspected", "varices"]
    high_risk_gate = next(row for row in result["gates"] if "高风险" in row["项目"])
    assert high_risk_gate["ok"] is False


def test_high_risk_low_recall_blocks_validation():
    metrics = _complete_multiclass_metrics()
    metrics["per_class"]["tumor_suspected"]["recall"] = 0.82

    result = assess_multiclass_readiness(metrics)

    assert result["passed"] is False
    assert result["high_risk_low_recall_labels"] == ["tumor_suspected"]


def test_complete_multiclass_metrics_can_enter_controlled_validation():
    result = assess_multiclass_readiness(_complete_multiclass_metrics())

    assert result["passed"] is True
    assert all(row["ok"] for row in result["gates"])


def test_extra_multiclass_label_blocks_controlled_validation():
    metrics = _complete_multiclass_metrics(labels=[*REQUIRED_LABEL_IDS, "experimental_extra"])

    result = assess_multiclass_readiness(metrics)

    assert result["passed"] is False
    assert result["extra_labels"] == ["experimental_extra"]
    label_gate = next(row for row in result["gates"] if "标签集合严格匹配" in row["项目"])
    assert label_gate["ok"] is False


def test_low_support_requires_more_doctor_confirmed_samples():
    metrics = _complete_multiclass_metrics()
    metrics["per_class"]["varices"]["support"] = 40

    result = assess_multiclass_readiness(metrics)

    assert result["passed"] is False
    assert result["low_support_labels"] == ["varices"]


def test_low_quality_low_recall_blocks_validation():
    metrics = _complete_multiclass_metrics()
    metrics["per_class"]["low_quality"]["recall"] = 0.7

    result = assess_multiclass_readiness(metrics)

    assert result["passed"] is False
    assert result["low_quality_recall"] == 0.7
    low_quality_gate = next(row for row in result["gates"] if "低质量" in row["项目"])
    assert low_quality_gate["ok"] is False


def test_missing_quality_metrics_stays_on_heuristic_fallback():
    result = assess_quality_model_readiness({})

    assert result["passed"] is False
    assert result["labels"] == []
    assert result["missing_labels"] == REQUIRED_QUALITY_LABEL_IDS


def test_quality_model_missing_reject_label_is_pilot_only():
    result = assess_quality_model_readiness(
        {
            "labels": ["clear_endoscopy", "low_quality"],
            "accuracy": 0.96,
            "per_class": {
                "clear_endoscopy": {"precision": 0.95, "recall": 0.96, "support": 240},
                "low_quality": {"precision": 0.95, "recall": 0.97, "support": 240},
            },
            "scope_note": "pilot_quality_dataset_not_doctor_confirmed",
        }
    )

    assert result["passed"] is False
    assert result["missing_reject_labels"] == ["report_sheet", "non_endoscopy"]


def test_complete_quality_metrics_can_enter_controlled_validation():
    result = assess_quality_model_readiness(_complete_quality_metrics())

    assert result["passed"] is True
    assert all(row["ok"] for row in result["gates"])
    assert result["clear_endoscopy_precision"] == 0.93


def test_extra_quality_label_blocks_controlled_validation():
    metrics = _complete_quality_metrics(labels=[*REQUIRED_QUALITY_LABEL_IDS, "experimental_extra"])

    result = assess_quality_model_readiness(metrics)

    assert result["passed"] is False
    assert result["extra_labels"] == ["experimental_extra"]
    label_gate = next(row for row in result["gates"] if "质量标签集合严格匹配" in row["项目"])
    assert label_gate["ok"] is False


def test_quality_reject_recall_blocks_validation():
    metrics = _complete_quality_metrics()
    metrics["per_class"]["report_sheet"]["recall"] = 0.9

    result = assess_quality_model_readiness(metrics)

    assert result["passed"] is False
    assert result["reject_low_recall_labels"] == ["report_sheet"]
    reject_gate = next(row for row in result["gates"] if "拒识类" in row["项目"])
    assert reject_gate["ok"] is False


def test_clear_endoscopy_precision_blocks_false_pass_through():
    metrics = _complete_quality_metrics()
    metrics["per_class"]["clear_endoscopy"]["precision"] = 0.76

    result = assess_quality_model_readiness(metrics)

    assert result["passed"] is False
    assert result["clear_endoscopy_precision"] == 0.76


def test_quality_readiness_requires_explicit_accuracy_not_balanced_accuracy_only():
    metrics = _complete_quality_metrics()
    metrics.pop("accuracy")
    metrics["balanced_accuracy"] = 0.98

    result = assess_quality_model_readiness(metrics)

    assert result["passed"] is False
    assert result["accuracy"] is None


def test_quality_readiness_requires_explicit_accuracy_not_best_val_accuracy_only():
    metrics = _complete_quality_metrics()
    metrics.pop("accuracy")
    metrics["best_val_accuracy"] = 0.98

    result = assess_quality_model_readiness(metrics)

    assert result["passed"] is False
    assert result["accuracy"] is None


def test_quality_readiness_requires_top_level_accuracy_not_report_accuracy_only():
    metrics = _complete_quality_metrics()
    metrics.pop("accuracy")
    metrics["classification_report"] = {"accuracy": 0.99}

    result = assess_quality_model_readiness(metrics)

    assert result["passed"] is False
    assert result["accuracy"] is None
