from __future__ import annotations

from io import BytesIO
import json

from PIL import Image

from src.multiclass_detector import CLASS_SCENES, classify_endoscopy_image, confidence_level, file_sha256


def _image_bytes() -> bytes:
    img = Image.new("RGB", (64, 64), color=(140, 70, 60))
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def _label_ids() -> list[str]:
    return [item["id"] for item in CLASS_SCENES]


def _ready_metrics(model_file, *, model_id="multiclass-test") -> dict:
    labels = _label_ids()
    per_class = {
        label: {"precision": 0.93, "recall": 0.91, "specificity": 0.99, "f1": 0.92, "support": 320}
        for label in labels
    }
    return {
        "multiclass_model_id": model_id,
        "checkpoint_sha256": file_sha256(model_file),
        "labels": labels,
        "accuracy": 0.91,
        "balanced_accuracy": 0.91,
        "high_risk_recall_min": 0.91,
        "high_risk_recall_mean": 0.91,
        "low_quality_recall": 0.91,
        "per_class": per_class,
        "confusion_matrix": [
            [320 if row == col else 0 for col in range(len(labels))]
            for row in range(len(labels))
        ],
        "scope_note": "doctor_confirmed_xinjiang_multiclass_validation_v1",
    }


def test_multiclass_label_set_has_required_medical_scenes():
    ids = {item["id"] for item in CLASS_SCENES}

    assert "normal" in ids
    assert "erosion" in ids
    assert "ulcer" in ids
    assert "bleeding" in ids
    assert "polyp" in ids
    assert "tumor_suspected" in ids
    assert "low_quality" in ids


def test_multiclass_returns_structured_fallback_when_model_missing(monkeypatch, tmp_path):
    monkeypatch.setattr("src.multiclass_detector.model_path", lambda: tmp_path / "missing.pt")

    result = classify_endoscopy_image(_image_bytes(), "case.png")

    assert result["available"] is False
    assert result["label"] == "多病种分类模型待训练"
    assert "未找到多病种分类模型" in result["reason"]
    assert result["top_predictions"] == []
    assert result["structured_advice"]["scene_id"] == "model_pending"
    assert result["structured_advice"]["risk_level"] == "无法分层"
    assert result["structured_advice"]["recommendations"]


def test_multiclass_confidence_levels():
    assert confidence_level(0.80) == "高"
    assert confidence_level(0.55) == "中"
    assert confidence_level(0.20) == "低"


def test_multiclass_returns_pilot_scope_when_labels_are_limited(monkeypatch, tmp_path):
    import torch
    import src.multiclass_detector as detector

    class FakeModel(torch.nn.Module):
        def forward(self, tensor):  # noqa: D401
            return torch.tensor([[0.1, 0.2, 4.0]], dtype=torch.float32)

    model_file = tmp_path / "endoscopy_multiclass.pt"
    model_file.write_bytes(b"fake")
    model_file.with_suffix(".metrics.json").write_text(
        json.dumps({"labels": ["low_quality", "normal", "polyp"], "scope_note": "pilot_public_dataset_not_doctor_confirmed"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(detector, "model_path", lambda: model_file)
    monkeypatch.setattr(
        detector,
        "load_classifier_once",
        lambda: {
            "model": FakeModel(),
            "labels": ["low_quality", "normal", "polyp"],
            "architecture": "mobilenet_v3_small",
            "device": "cpu",
            "path": str(model_file),
            "metrics": {"best_val_accuracy": 0.9},
            "scope_note": "pilot",
            "pretrained": True,
            "is_pilot_model": True,
        },
    )

    result = classify_endoscopy_image(_image_bytes(), "case.png")

    assert result["available"] is False
    assert result["label_id"] == "model_pending"
    assert "未通过准入" in result["reason"]
    assert result["multiclass_readiness"]["passed"] is False


def test_multiclass_uses_model_only_after_readiness_and_binding_pass(monkeypatch, tmp_path):
    import torch
    import src.multiclass_detector as detector

    labels = _label_ids()
    polyp_index = labels.index("polyp")

    class FakeModel(torch.nn.Module):
        def forward(self, tensor):  # noqa: D401
            logits = torch.zeros((1, len(labels)), dtype=torch.float32)
            logits[0, polyp_index] = 5.0
            return logits

    model_file = tmp_path / "endoscopy_multiclass.pt"
    model_file.write_bytes(b"fake")
    metrics = _ready_metrics(model_file)
    model_file.with_suffix(".metrics.json").write_text(json.dumps(metrics, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(detector, "model_path", lambda: model_file)
    monkeypatch.setattr(
        detector,
        "load_classifier_once",
        lambda: {
            "model": FakeModel(),
            "labels": labels,
            "architecture": "convnext_tiny",
            "device": "cpu",
            "path": str(model_file),
            "metrics": metrics,
            "multiclass_model_id": "multiclass-test",
            "scope_note": metrics["scope_note"],
            "pretrained": True,
            "is_pilot_model": False,
        },
    )

    result = classify_endoscopy_image(_image_bytes(), "case.png")

    assert result["available"] is True
    assert result["label_id"] == "polyp"
    assert result["multiclass_readiness"]["passed"] is True
    assert result["trained_labels"] == labels


def test_multiclass_blocks_checkpoint_metrics_mismatch(monkeypatch, tmp_path):
    import torch
    import src.multiclass_detector as detector

    labels = _label_ids()

    class FakeModel(torch.nn.Module):
        def forward(self, tensor):  # noqa: D401
            return torch.zeros((1, len(labels)), dtype=torch.float32)

    model_file = tmp_path / "endoscopy_multiclass.pt"
    model_file.write_bytes(b"fake")
    metrics = _ready_metrics(model_file)
    model_file.with_suffix(".metrics.json").write_text(json.dumps(metrics, ensure_ascii=False), encoding="utf-8")
    checkpoint_metrics = dict(metrics)
    checkpoint_metrics["accuracy"] = 0.2
    monkeypatch.setattr(detector, "model_path", lambda: model_file)
    monkeypatch.setattr(
        detector,
        "load_classifier_once",
        lambda: {
            "model": FakeModel(),
            "labels": labels,
            "architecture": "convnext_tiny",
            "device": "cpu",
            "path": str(model_file),
            "metrics": checkpoint_metrics,
            "multiclass_model_id": "multiclass-test",
            "scope_note": metrics["scope_note"],
            "pretrained": True,
            "is_pilot_model": False,
        },
    )

    result = classify_endoscopy_image(_image_bytes(), "case.png")

    assert result["available"] is False
    assert "内嵌metrics与准入指标文件字段 accuracy 不一致" in result["reason"]
