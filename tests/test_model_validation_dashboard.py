from src.model_validation_dashboard import (
    default_multiclass_eval_path,
    default_quality_eval_path,
    default_scene_advice_eval_path,
    load_multiclass_eval_metrics,
    load_quality_eval_metrics,
    load_scene_advice_eval_metrics,
    multiclass_eval_command,
    quality_eval_command,
    scene_advice_eval_command,
    summarize_multiclass_eval,
    summarize_quality_eval,
    summarize_scene_advice_eval,
)


def test_missing_eval_metrics_returns_actionable_empty_summary(tmp_path):
    metrics = load_multiclass_eval_metrics(tmp_path / "missing.json")
    summary = summarize_multiclass_eval(metrics)

    assert metrics == {}
    assert summary["available"] is False
    assert "尚未生成" in summary["decision"]
    assert "outputs/multiclass_eval.metrics.json" in summary["summary"]


def test_eval_summary_surfaces_coverage_failures_and_per_class_rows():
    metrics = {
        "images": 2,
        "available": 1,
        "unavailable": 1,
        "inference_coverage": 0.5,
        "accuracy": 0.5,
        "balanced_accuracy": 0.25,
        "labels": ["normal", "bleeding"],
        "expected_by_class": {"normal": 1, "bleeding": 1},
        "unavailable_by_class": {"bleeding": 1},
        "per_class": {
            "normal": {"support": 1, "recall": 1.0, "precision": 0.5, "f1": 0.6667, "false_negative": 0, "false_positive": 1},
            "bleeding": {"support": 0, "recall": 0.0, "precision": 0.0, "f1": 0.0, "false_negative": 0, "false_positive": 0},
        },
        "dataset_contract": {"formal_passed": False, "evaluation_allowed": True},
        "readiness": {"status": "已就绪（试验版）"},
        "acceptance": {
            "passed": False,
            "decision": "未通过，不能作为正式模型接入",
            "failure_reasons": ["存在 1 张图片推理不可用。"],
        },
    }

    summary = summarize_multiclass_eval(metrics)

    assert summary["available"] is True
    assert summary["acceptance_passed"] is False
    assert summary["formal_label_contract"] is False
    assert summary["evaluation_allowed"] is True
    assert summary["inference_coverage"] == "50.0%"
    assert summary["failure_reasons"] == ["存在 1 张图片推理不可用。"]
    assert summary["per_class_rows"][1]["类别"] == "bleeding"
    assert summary["per_class_rows"][1]["推理不可用"] == 1


def test_eval_path_and_command_are_stable(tmp_path):
    assert default_multiclass_eval_path(tmp_path).as_posix().endswith("outputs/multiclass_eval.metrics.json")
    assert "tools\\evaluate_multiclass_model.py" in multiclass_eval_command()
    assert "--strict" in multiclass_eval_command()


def test_missing_quality_eval_metrics_returns_actionable_empty_summary(tmp_path):
    metrics = load_quality_eval_metrics(tmp_path / "missing.json")
    summary = summarize_quality_eval(metrics)

    assert metrics == {}
    assert summary["available"] is False
    assert "尚未生成" in summary["decision"]
    assert "outputs/quality_eval.metrics.json" in summary["summary"]


def test_quality_eval_summary_surfaces_reject_gate_metrics():
    metrics = {
        "images": 4,
        "available": 3,
        "unavailable": 1,
        "inference_coverage": 0.75,
        "accuracy": 0.6667,
        "balanced_accuracy": 0.5,
        "rejection_recall_min": 0.5,
        "clear_endoscopy_precision": 0.8,
        "labels": ["clear_endoscopy", "report_sheet"],
        "expected_by_class": {"clear_endoscopy": 2, "report_sheet": 2},
        "unavailable_by_class": {"report_sheet": 1},
        "per_class": {
            "clear_endoscopy": {"support": 2, "recall": 1.0, "precision": 0.8, "f1": 0.8889, "false_negative": 0, "false_positive": 1},
            "report_sheet": {"support": 1, "recall": 0.0, "precision": 0.0, "f1": 0.0, "false_negative": 1, "false_positive": 0},
        },
        "dataset_contract": {"formal_passed": False, "evaluation_allowed": True},
        "readiness": {"status": "待优化"},
        "acceptance": {
            "passed": False,
            "decision": "未通过，不能作为正式质量门控模型接入",
            "failure_reasons": ["存在 1 张图片质量推理不可用。"],
        },
    }

    summary = summarize_quality_eval(metrics)

    assert summary["available"] is True
    assert summary["acceptance_passed"] is False
    assert summary["inference_coverage"] == "75.0%"
    assert summary["rejection_recall_min"] == 0.5
    assert summary["clear_endoscopy_precision"] == 0.8
    assert summary["per_class_rows"][1]["类别"] == "report_sheet"
    assert summary["per_class_rows"][1]["推理不可用"] == 1


def test_quality_eval_path_and_command_are_stable(tmp_path):
    assert default_quality_eval_path(tmp_path).as_posix().endswith("outputs/quality_eval.metrics.json")
    assert "tools\\evaluate_quality_model.py" in quality_eval_command()
    assert "doctor_confirmed_xinjiang_quality_validation_v1" in quality_eval_command()


def test_scene_advice_eval_summary_surfaces_differentiation_metrics(tmp_path):
    metrics = {
        "passed": True,
        "total_scenes": 28,
        "failed_scenes": 0,
        "image_scene_count": 11,
        "report_scene_count": 17,
        "unique_signature_count": 28,
        "min_unique_signature_count": 23,
        "risk_levels": ["低风险", "中风险", "高风险"],
        "failure_reasons": [],
        "rows": [{"source": "image_scene", "id": "normal", "passed": True}],
    }

    summary = summarize_scene_advice_eval(metrics)

    assert summary["available"] is True
    assert summary["acceptance_passed"] is True
    assert summary["total_scenes"] == 28
    assert summary["unique_signature_count"] == 28
    assert "覆盖 28 个建议场景" in summary["summary"]


def test_scene_advice_eval_path_and_command_are_stable(tmp_path):
    assert load_scene_advice_eval_metrics(tmp_path / "missing.json") == {}
    assert default_scene_advice_eval_path(tmp_path).as_posix().endswith("outputs/scene_advice_eval.metrics.json")
    assert "tools\\evaluate_scene_advice.py" in scene_advice_eval_command()
