from __future__ import annotations

from io import BytesIO
import json

from PIL import Image

from src.model_readiness import REQUIRED_QUALITY_LABEL_IDS
from src.quality_detector import classify_image_quality, confidence_level, file_sha256


def _image_bytes(color=(150, 70, 60)) -> bytes:
    img = Image.new("RGB", (64, 64), color=color)
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def _ready_metrics(model_file=None, *, quality_model_id="quality-test", checkpoint_sha256=None) -> dict:
    if checkpoint_sha256 is None and model_file is not None:
        checkpoint_sha256 = file_sha256(model_file)
    per_class = {
        label: {"precision": 0.93, "recall": 0.96, "f1": 0.945, "support": 240}
        for label in REQUIRED_QUALITY_LABEL_IDS
    }
    return {
        "quality_model_id": quality_model_id,
        "checkpoint_sha256": checkpoint_sha256 or "",
        "labels": REQUIRED_QUALITY_LABEL_IDS,
        "accuracy": 0.94,
        "balanced_accuracy": 0.94,
        "rejection_recall_min": 0.96,
        "rejection_recall_mean": 0.96,
        "clear_endoscopy_precision": 0.93,
        "per_class": per_class,
        "confusion_matrix": [
            [240 if row == col else 0 for col in range(len(REQUIRED_QUALITY_LABEL_IDS))]
            for row in range(len(REQUIRED_QUALITY_LABEL_IDS))
        ],
        "scope_note": "doctor_confirmed_xinjiang_quality_validation_v1",
    }


def _report_gate() -> dict:
    return {
        "material_type": "报告单截图/纸质报告照片",
        "analysis_route": "OCR文字优先",
        "image_model_allowed": False,
        "yolo_allowed": False,
        "reasons": ["整张报告单不适合直接检测。"],
        "suggestions": ["请先OCR识别报告文字。"],
    }


def test_quality_detector_falls_back_to_material_gate_when_model_missing(monkeypatch, tmp_path):
    monkeypatch.setattr("src.quality_detector.model_path", lambda: tmp_path / "missing_quality.pt")

    result = classify_image_quality(_image_bytes(), "report.png", material_gate=_report_gate())

    assert result["available"] is False
    assert result["used_fallback"] is True
    assert result["label_id"] == "report_sheet"
    assert result["image_model_allowed"] is False
    assert result["analysis_route"] == "OCR文字优先"
    assert "待训练" in result["reason"]
    assert "整张报告单" in result["evidence"][0]


def test_quality_detector_blocks_checkpoint_without_passing_readiness(monkeypatch, tmp_path):
    import src.quality_detector as detector

    model_file = tmp_path / "endoscopy_quality.pt"
    model_file.write_bytes(b"fake")
    monkeypatch.setattr(detector, "model_path", lambda: model_file)

    def should_not_load():
        raise AssertionError("unready quality model must not be loaded")

    monkeypatch.setattr(detector, "load_quality_classifier_once", should_not_load)

    result = classify_image_quality(_image_bytes(), "case.png", material_gate=_report_gate())

    assert result["available"] is False
    assert result["used_fallback"] is True
    assert result["quality_model_metrics_exists"] is False
    assert result["quality_model_readiness"]["passed"] is False
    assert "未通过准入" in result["reason"]


def test_quality_detector_uses_model_only_after_readiness_passes(monkeypatch, tmp_path):
    import torch
    import src.quality_detector as detector

    class FakeModel(torch.nn.Module):
        def forward(self, tensor):  # noqa: D401
            return torch.tensor([[0.1, 4.0, 0.2, 0.1]], dtype=torch.float32)

    model_file = tmp_path / "endoscopy_quality.pt"
    model_file.write_bytes(b"fake")
    metrics = _ready_metrics(model_file)
    model_file.with_suffix(".metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(detector, "model_path", lambda: model_file)
    monkeypatch.setattr(
        detector,
        "load_quality_classifier_once",
        lambda: {
            "model": FakeModel(),
            "labels": REQUIRED_QUALITY_LABEL_IDS,
            "architecture": "mobilenet_v3_small",
            "device": "cpu",
            "path": str(model_file),
            "metrics": metrics,
            "quality_model_id": "quality-test",
            "scope_note": metrics["scope_note"],
        },
    )

    result = classify_image_quality(_image_bytes(), "case.png")

    assert result["available"] is True
    assert result["used_fallback"] is False
    assert result["label_id"] == "report_sheet"
    assert result["image_model_allowed"] is False
    assert result["yolo_allowed"] is False
    assert result["quality_model_readiness"]["passed"] is True
    assert result["source"] == "quality_model"
    assert result["top_predictions"][0]["label_id"] == "report_sheet"


def test_quality_detector_blocks_checkpoint_label_metric_mismatch(monkeypatch, tmp_path):
    import torch
    import src.quality_detector as detector

    class FakeModel(torch.nn.Module):
        def forward(self, tensor):  # noqa: D401
            return torch.tensor([[4.0, 0.1, 0.1, 0.1]], dtype=torch.float32)

    model_file = tmp_path / "endoscopy_quality.pt"
    model_file.write_bytes(b"fake")
    metrics = _ready_metrics(model_file)
    model_file.with_suffix(".metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(detector, "model_path", lambda: model_file)
    monkeypatch.setattr(
        detector,
        "load_quality_classifier_once",
        lambda: {
            "model": FakeModel(),
            "labels": list(reversed(REQUIRED_QUALITY_LABEL_IDS)),
            "architecture": "mobilenet_v3_small",
            "device": "cpu",
            "path": str(model_file),
            "metrics": metrics,
            "quality_model_id": "quality-test",
            "scope_note": metrics["scope_note"],
        },
    )

    result = classify_image_quality(_image_bytes(), "case.png", material_gate=_report_gate())

    assert result["available"] is False
    assert result["used_fallback"] is True
    assert result["quality_model_readiness"]["passed"] is True
    assert result["checkpoint_labels"] == list(reversed(REQUIRED_QUALITY_LABEL_IDS))
    assert "标签与准入指标文件不一致" in result["reason"]


def test_quality_detector_blocks_checkpoint_hash_mismatch(monkeypatch, tmp_path):
    import src.quality_detector as detector

    model_file = tmp_path / "endoscopy_quality.pt"
    model_file.write_bytes(b"fake")
    model_file.with_suffix(".metrics.json").write_text(
        json.dumps(_ready_metrics(checkpoint_sha256="0" * 64), ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(detector, "model_path", lambda: model_file)

    def should_not_load():
        raise AssertionError("hash-mismatched quality model must not be loaded")

    monkeypatch.setattr(detector, "load_quality_classifier_once", should_not_load)

    result = classify_image_quality(_image_bytes(), "case.png", material_gate=_report_gate())

    assert result["available"] is False
    assert result["used_fallback"] is True
    assert result["quality_model_readiness"]["passed"] is True
    assert result["quality_model_expected_sha256"] == "0" * 64
    assert "模型文件与准入指标文件不匹配" in result["reason"]


def test_quality_detector_blocks_checkpoint_model_id_mismatch(monkeypatch, tmp_path):
    import torch
    import src.quality_detector as detector

    class FakeModel(torch.nn.Module):
        def forward(self, tensor):  # noqa: D401
            return torch.tensor([[4.0, 0.1, 0.1, 0.1]], dtype=torch.float32)

    model_file = tmp_path / "endoscopy_quality.pt"
    model_file.write_bytes(b"fake")
    metrics = _ready_metrics(model_file, quality_model_id="sidecar-id")
    model_file.with_suffix(".metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(detector, "model_path", lambda: model_file)
    monkeypatch.setattr(
        detector,
        "load_quality_classifier_once",
        lambda: {
            "model": FakeModel(),
            "labels": REQUIRED_QUALITY_LABEL_IDS,
            "architecture": "mobilenet_v3_small",
            "device": "cpu",
            "path": str(model_file),
            "metrics": {**metrics, "quality_model_id": "checkpoint-id"},
            "quality_model_id": "checkpoint-id",
            "scope_note": metrics["scope_note"],
        },
    )

    result = classify_image_quality(_image_bytes(), "case.png", material_gate=_report_gate())

    assert result["available"] is False
    assert result["used_fallback"] is True
    assert result["sidecar_quality_model_id"] == "sidecar-id"
    assert result["checkpoint_quality_model_id"] == "checkpoint-id"
    assert "模型ID与准入指标文件不一致" in result["reason"]


def test_quality_detector_blocks_checkpoint_embedded_metrics_mismatch(monkeypatch, tmp_path):
    import torch
    import src.quality_detector as detector

    class FakeModel(torch.nn.Module):
        def forward(self, tensor):  # noqa: D401
            return torch.tensor([[4.0, 0.1, 0.1, 0.1]], dtype=torch.float32)

    model_file = tmp_path / "endoscopy_quality.pt"
    model_file.write_bytes(b"fake")
    metrics = _ready_metrics(model_file)
    model_file.with_suffix(".metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False),
        encoding="utf-8",
    )
    checkpoint_metrics = dict(metrics)
    checkpoint_metrics["accuracy"] = 0.11
    monkeypatch.setattr(detector, "model_path", lambda: model_file)
    monkeypatch.setattr(
        detector,
        "load_quality_classifier_once",
        lambda: {
            "model": FakeModel(),
            "labels": REQUIRED_QUALITY_LABEL_IDS,
            "architecture": "mobilenet_v3_small",
            "device": "cpu",
            "path": str(model_file),
            "metrics": checkpoint_metrics,
            "quality_model_id": "quality-test",
            "scope_note": metrics["scope_note"],
        },
    )

    result = classify_image_quality(_image_bytes(), "case.png", material_gate=_report_gate())

    assert result["available"] is False
    assert result["used_fallback"] is True
    assert "内嵌metrics与准入指标文件字段 accuracy 不一致" in result["reason"]


def test_quality_confidence_levels():
    assert confidence_level(0.82) == "高"
    assert confidence_level(0.60) == "中"
    assert confidence_level(0.20) == "低"
