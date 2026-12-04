import json
import sys

from src.model_readiness import REQUIRED_QUALITY_LABEL_IDS
from tools.evaluate_quality_model import (
    build_markdown_report,
    build_metrics,
    expected_label_for_image,
    labels_from_rows,
    main,
    validate_quality_dataset_contract,
)


def test_quality_dataset_contract_requires_four_formal_labels():
    result = validate_quality_dataset_contract(["clear_endoscopy", "report_sheet", "experimental"])

    assert result["passed"] is False
    assert result["formal_passed"] is False
    assert result["evaluation_allowed"] is False
    assert "low_quality" in result["missing_labels"]
    assert result["extra_labels"] == ["experimental"]


def test_quality_dataset_contract_can_allow_pilot_without_formal_pass():
    result = validate_quality_dataset_contract(["clear_endoscopy", "report_sheet"], allow_pilot_labels=True)

    assert result["passed"] is False
    assert result["formal_passed"] is False
    assert result["evaluation_allowed"] is True


def test_quality_expected_label_uses_top_level_folder(tmp_path):
    image = tmp_path / "low_quality" / "batch_a" / "case.png"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"fake")

    label = expected_label_for_image(tmp_path, image, REQUIRED_QUALITY_LABEL_IDS)

    assert label == "low_quality"


def test_quality_build_metrics_keeps_unavailable_samples_visible():
    rows = [
        {
            "image": "report.png",
            "expected": "report_sheet",
            "predicted": "",
            "available": False,
            "confidence": 0.0,
            "reason": "模型未通过准入",
        },
        {
            "image": "clear.png",
            "expected": "clear_endoscopy",
            "predicted": "clear_endoscopy",
            "available": True,
            "confidence": 0.92,
            "reason": "",
        },
    ]
    contract = validate_quality_dataset_contract(REQUIRED_QUALITY_LABEL_IDS)

    metrics = build_metrics(rows, labels=REQUIRED_QUALITY_LABEL_IDS, dataset_contract=contract)

    assert metrics["unavailable"] == 1
    assert metrics["unavailable_by_class"] == {"report_sheet": 1}
    assert metrics["inference_coverage"] == 0.5
    assert metrics["acceptance"]["passed"] is False
    assert any("推理不可用" in reason for reason in metrics["acceptance"]["failure_reasons"])


def test_quality_build_metrics_marks_empty_test_set_as_needing_samples():
    contract = validate_quality_dataset_contract(REQUIRED_QUALITY_LABEL_IDS)

    metrics = build_metrics([], labels=REQUIRED_QUALITY_LABEL_IDS, dataset_contract=contract)

    assert metrics["images"] == 0
    assert metrics["readiness"]["status"] == "待补测试集"
    assert metrics["readiness"]["passed"] is False
    assert metrics["acceptance"]["passed"] is False
    assert any("未发现可评估图片" in reason for reason in metrics["acceptance"]["failure_reasons"])


def test_quality_build_metrics_can_pass_formal_validation_rows():
    rows = []
    for label in REQUIRED_QUALITY_LABEL_IDS:
        for idx in range(220):
            rows.append(
                {
                    "image": f"{label}_{idx}.png",
                    "expected": label,
                    "predicted": label,
                    "available": True,
                    "confidence": 0.98,
                    "reason": "",
                }
            )
    contract = validate_quality_dataset_contract(REQUIRED_QUALITY_LABEL_IDS)

    metrics = build_metrics(
        rows,
        labels=REQUIRED_QUALITY_LABEL_IDS,
        dataset_contract=contract,
        scope_note="doctor_confirmed_xinjiang_quality_validation_v1",
    )

    assert metrics["acceptance"]["passed"] is True
    assert metrics["readiness"]["passed"] is True
    assert metrics["rejection_recall_min"] == 1.0
    assert metrics["clear_endoscopy_precision"] == 1.0
    assert metrics["per_class"]["report_sheet"]["support"] == 220


def test_quality_markdown_report_contains_reject_metrics_and_failures(tmp_path):
    rows = [
        {
            "image": "case.png",
            "expected": "report_sheet",
            "predicted": "clear_endoscopy",
            "available": True,
            "confidence": 0.71,
            "reason": "",
        }
    ]
    contract = validate_quality_dataset_contract(["report_sheet"], allow_pilot_labels=True)
    labels = labels_from_rows(rows, rows, formal_labels=False)
    metrics = build_metrics(rows, labels=labels, dataset_contract=contract)

    report = build_markdown_report(metrics, rows, data_root=tmp_path)

    assert "图片质量/材料类型模型评估报告" in report
    assert "拒识类最小召回率" in report
    assert "case.png" in report
    assert "report_sheet" in report


def test_quality_main_writes_failure_outputs_for_invalid_label_contract(tmp_path, monkeypatch):
    data = tmp_path / "bad_quality_dataset"
    (data / "clear_endoscopy").mkdir(parents=True)
    (data / "unexpected").mkdir(parents=True)
    out_json = tmp_path / "quality.metrics.json"
    out_csv = tmp_path / "quality.csv"
    out_report = tmp_path / "quality.md"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "evaluate_quality_model.py",
            "--data",
            str(data),
            "--json",
            str(out_json),
            "--csv",
            str(out_csv),
            "--report",
            str(out_report),
        ],
    )

    exit_code = main()

    assert exit_code == 1
    assert out_json.exists()
    assert out_csv.exists()
    assert out_report.exists()
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["acceptance"]["passed"] is False
    assert "测试集标签目录不符合" in payload["contract_error"]
    assert "unexpected" in payload["dataset_contract"]["extra_labels"]
