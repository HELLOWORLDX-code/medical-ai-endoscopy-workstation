from src.model_readiness import REQUIRED_LABEL_IDS
from tools.evaluate_multiclass_model import (
    build_markdown_report,
    build_metrics,
    expected_label_for_image,
    labels_from_rows,
    validate_dataset_label_contract,
)


def test_labels_from_rows_keeps_predictions_outside_expected_folders():
    rows = [
        {"expected": "normal", "predicted": "normal", "available": True},
        {"expected": "normal", "predicted": "tumor_suspected", "available": True},
    ]
    available_rows = [row for row in rows if row["available"]]

    labels = labels_from_rows(rows, available_rows)

    assert "normal" in labels
    assert "tumor_suspected" in labels
    assert labels.index("normal") < labels.index("tumor_suspected")


def test_dataset_label_contract_rejects_extra_label():
    result = validate_dataset_label_contract([*REQUIRED_LABEL_IDS, "experimental_extra"])

    assert result["passed"] is False
    assert result["formal_passed"] is False
    assert result["evaluation_allowed"] is False
    assert result["exact"] is False
    assert result["extra_labels"] == ["experimental_extra"]


def test_allow_pilot_labels_does_not_mean_formal_contract_passed():
    result = validate_dataset_label_contract(["normal", "polyp", "low_quality"], allow_pilot_labels=True)

    assert result["passed"] is False
    assert result["formal_passed"] is False
    assert result["evaluation_allowed"] is True
    assert result["missing_labels"]


def test_expected_label_for_image_uses_top_level_class_folder(tmp_path):
    image = tmp_path / "bleeding" / "case_group_a" / "case.png"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"fake")

    label = expected_label_for_image(tmp_path, image, REQUIRED_LABEL_IDS)

    assert label == "bleeding"


def test_build_metrics_keeps_unavailable_samples_visible():
    rows = [
        {
            "image": "case-1.png",
            "expected": "bleeding",
            "predicted": "model_pending",
            "available": False,
            "confidence": 0.0,
            "reason": "模型未通过准入",
        },
        {
            "image": "case-2.png",
            "expected": "normal",
            "predicted": "normal",
            "available": True,
            "confidence": 0.91,
            "reason": "",
        },
    ]
    contract = validate_dataset_label_contract(REQUIRED_LABEL_IDS)

    metrics = build_metrics(
        rows,
        labels=REQUIRED_LABEL_IDS,
        dataset_contract=contract,
        scope_note="doctor_confirmed_xinjiang_external_validation_v1",
    )

    assert metrics["unavailable"] == 1
    assert metrics["expected_by_class"]["bleeding"] == 1
    assert metrics["unavailable_by_class"] == {"bleeding": 1}
    assert metrics["inference_coverage"] == 0.5
    assert metrics["acceptance"]["passed"] is False
    assert any("推理不可用" in reason for reason in metrics["acceptance"]["failure_reasons"])


def test_build_metrics_can_pass_with_full_formal_validation_rows():
    rows = []
    for label in REQUIRED_LABEL_IDS:
        for idx in range(300):
            rows.append(
                {
                    "image": f"{label}_{idx}.png",
                    "expected": label,
                    "predicted": label,
                    "available": True,
                    "confidence": 0.99,
                    "reason": "",
                }
            )
    contract = validate_dataset_label_contract(REQUIRED_LABEL_IDS)

    metrics = build_metrics(
        rows,
        labels=REQUIRED_LABEL_IDS,
        dataset_contract=contract,
        scope_note="doctor_confirmed_xinjiang_external_validation_v1",
    )

    assert metrics["acceptance"]["passed"] is True
    assert metrics["readiness"]["passed"] is True
    assert metrics["accuracy"] == 1.0
    assert metrics["per_class"]["bleeding"]["support"] == 300


def test_markdown_report_contains_acceptance_and_failure_samples(tmp_path):
    rows = [
        {
            "image": "bad.png",
            "expected": "tumor_suspected",
            "predicted": "normal",
            "available": True,
            "confidence": 0.71,
            "reason": "",
        }
    ]
    contract = validate_dataset_label_contract(["tumor_suspected"], allow_pilot_labels=True)
    metrics = build_metrics(rows, labels=REQUIRED_LABEL_IDS, dataset_contract=contract)

    report = build_markdown_report(metrics, rows, data_root=tmp_path)

    assert "内镜多病种分类模型评估报告" in report
    assert "验收结论" in report
    assert "bad.png" in report
    assert "tumor_suspected" in report
    assert "推理不可用" in report
