import hashlib
import json

from src.model_handoff import assess_model_handoff, build_handoff_markdown
from src.model_readiness import REQUIRED_LABEL_IDS, REQUIRED_QUALITY_LABEL_IDS


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _formal_multiclass_metrics(checkpoint_sha256):
    per_class = {
        label: {
            "precision": 1.0,
            "recall": 1.0,
            "specificity": 1.0,
            "f1": 1.0,
            "support": 320,
        }
        for label in REQUIRED_LABEL_IDS
    }
    return {
        "multiclass_model_id": "mc-xinjiang-v1",
        "labels": REQUIRED_LABEL_IDS,
        "accuracy": 1.0,
        "balanced_accuracy": 1.0,
        "high_risk_recall_min": 1.0,
        "high_risk_recall_mean": 1.0,
        "low_quality_recall": 1.0,
        "per_class": per_class,
        "confusion_matrix": [[320 if row == col else 0 for col in range(len(REQUIRED_LABEL_IDS))] for row in range(len(REQUIRED_LABEL_IDS))],
        "scope_note": "doctor_confirmed_xinjiang_external_validation_v1",
        "checkpoint_sha256": checkpoint_sha256,
    }


def _formal_quality_metrics(checkpoint_sha256):
    per_class = {
        label: {
            "precision": 0.96,
            "recall": 0.96,
            "specificity": 0.96,
            "f1": 0.96,
            "support": 240,
        }
        for label in REQUIRED_QUALITY_LABEL_IDS
    }
    return {
        "quality_model_id": "quality-xinjiang-v1",
        "labels": REQUIRED_QUALITY_LABEL_IDS,
        "accuracy": 0.96,
        "per_class": per_class,
        "confusion_matrix": [[240 if row == col else 0 for col in range(len(REQUIRED_QUALITY_LABEL_IDS))] for row in range(len(REQUIRED_QUALITY_LABEL_IDS))],
        "scope_note": "doctor_confirmed_xinjiang_quality_validation_v1",
        "checkpoint_sha256": checkpoint_sha256,
    }


def test_yolo_handoff_accepts_existing_pt_and_requires_smoke_test(tmp_path):
    model = tmp_path / "candidate.pt"
    model.write_bytes(b"fake-yolo-weights")

    result = assess_model_handoff("yolo", root=tmp_path, checkpoint=model)

    assert result["passed"] is True
    assert result["status"] == "文件可交接，待推理烟测"
    assert result["target_relative_path"] == "models/endoscopy_lesion.pt"
    assert any("check_yolo_model_ready.py" in step for step in result["next_steps"])


def test_multiclass_handoff_requires_metrics_hash_binding(tmp_path):
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    model = model_dir / "endoscopy_multiclass.pt"
    metrics = model_dir / "endoscopy_multiclass.metrics.json"
    model.write_bytes(b"fake-multiclass-checkpoint")
    metrics.write_text(
        json.dumps(_formal_multiclass_metrics(_sha256(model)), ensure_ascii=False),
        encoding="utf-8",
    )

    result = assess_model_handoff("multiclass", root=tmp_path)

    assert result["passed"] is True
    assert result["status"] == "可进入受控验证"
    assert result["readiness"]["passed"] is True


def test_multiclass_handoff_rejects_hash_mismatch(tmp_path):
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    model = model_dir / "endoscopy_multiclass.pt"
    metrics = model_dir / "endoscopy_multiclass.metrics.json"
    model.write_bytes(b"fake-multiclass-checkpoint")
    metrics.write_text(
        json.dumps(_formal_multiclass_metrics("0" * 64), ensure_ascii=False),
        encoding="utf-8",
    )

    result = assess_model_handoff("multiclass", root=tmp_path)

    assert result["passed"] is False
    assert any(item["problem"] == "checkpoint_hash_mismatch" for item in result["findings"])


def test_quality_handoff_rejects_missing_metrics(tmp_path):
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    (model_dir / "endoscopy_quality.pt").write_bytes(b"fake-quality-checkpoint")

    result = assess_model_handoff("quality", root=tmp_path)

    assert result["passed"] is False
    assert any(item["problem"] == "metrics_missing" for item in result["findings"])


def test_quality_handoff_passes_with_formal_metrics(tmp_path):
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    model = model_dir / "endoscopy_quality.pt"
    metrics = model_dir / "endoscopy_quality.metrics.json"
    model.write_bytes(b"fake-quality-checkpoint")
    metrics.write_text(
        json.dumps(_formal_quality_metrics(_sha256(model)), ensure_ascii=False),
        encoding="utf-8",
    )

    result = assess_model_handoff("quality", root=tmp_path)

    assert result["passed"] is True
    assert result["readiness"]["passed"] is True


def test_handoff_markdown_keeps_disclaimer_and_findings(tmp_path):
    result = assess_model_handoff("multiclass", root=tmp_path)

    report = build_handoff_markdown(result)

    assert "# 模型交接检查报告" in report
    assert "AI模型检查只用于上线准入" in report
    assert "checkpoint_missing" in report
