import json
import hashlib

from src.model_readiness import REQUIRED_QUALITY_LABEL_IDS
from src.preflight import check_runtime_components, summarize_runtime_components


STATUS = "状态"
SUGGESTION = "修复建议"


def _file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ready_quality_metrics(model_path=None, *, checkpoint_sha256=None):
    if checkpoint_sha256 is None and model_path is not None:
        checkpoint_sha256 = _file_sha256(model_path)
    return {
        "quality_model_id": "quality-test",
        "checkpoint_sha256": checkpoint_sha256 or "",
        "labels": REQUIRED_QUALITY_LABEL_IDS,
        "accuracy": 0.94,
        "per_class": {
            label: {"precision": 0.93, "recall": 0.96, "f1": 0.945, "support": 240}
            for label in REQUIRED_QUALITY_LABEL_IDS
        },
        "scope_note": "doctor_confirmed_xinjiang_quality_validation_v1",
    }


def test_preflight_reports_models_and_rules(tmp_path):
    (tmp_path / "models").mkdir()
    (tmp_path / "rules").mkdir()
    (tmp_path / "models" / "endoscopy_lesion.pt").write_bytes(b"fake")
    (tmp_path / "rules" / "endoscopy_rules.json").write_text("{}", encoding="utf-8")

    rows = check_runtime_components(tmp_path)
    by_id = {row["id"]: row for row in rows}

    assert by_id["yolo_model"]["ok"] is True
    assert by_id["rules"]["ok"] is True
    assert by_id["multiclass_model"][STATUS] == "待训练"
    assert "医生确认样本" in by_id["multiclass_model"][SUGGESTION]
    assert by_id["quality_model"][STATUS] == "待训练（当前使用启发式兜底）"
    assert "启发式质量门控" in by_id["quality_model"][SUGGESTION]


def test_preflight_summary_marks_missing_core_model(tmp_path):
    summary = summarize_runtime_components(tmp_path)

    assert summary["ok"] is False
    assert any(row["id"] == "yolo_model" for row in summary["missing_core"])
    assert all(row["id"] != "quality_model" for row in summary["missing_core"])


def test_preflight_marks_limited_multiclass_model_as_pilot(tmp_path):
    (tmp_path / "models").mkdir()
    (tmp_path / "rules").mkdir()
    (tmp_path / "models" / "endoscopy_lesion.pt").write_bytes(b"fake")
    (tmp_path / "models" / "endoscopy_multiclass.pt").write_bytes(b"fake")
    (tmp_path / "models" / "endoscopy_multiclass.metrics.json").write_text(
        '{"labels": ["low_quality", "normal", "polyp"]}',
        encoding="utf-8",
    )
    (tmp_path / "rules" / "endoscopy_rules.json").write_text("{}", encoding="utf-8")

    rows = check_runtime_components(tmp_path)
    by_id = {row["id"]: row for row in rows}

    assert by_id["multiclass_model"][STATUS] == "已就绪（试验版）"
    assert "low_quality" in by_id["multiclass_model"][SUGGESTION]


def test_preflight_audits_quality_model_metrics(tmp_path):
    (tmp_path / "models").mkdir()
    (tmp_path / "rules").mkdir()
    (tmp_path / "models" / "endoscopy_lesion.pt").write_bytes(b"fake")
    quality_model = tmp_path / "models" / "endoscopy_quality.pt"
    quality_model.write_bytes(b"fake")
    (tmp_path / "models" / "endoscopy_quality.metrics.json").write_text(
        json.dumps(_ready_quality_metrics(quality_model), ensure_ascii=False),
        encoding="utf-8",
    )
    (tmp_path / "rules" / "endoscopy_rules.json").write_text("{}", encoding="utf-8")

    rows = check_runtime_components(tmp_path)
    quality = {row["id"]: row for row in rows}["quality_model"]

    assert quality[STATUS] == "可进入受控验证"
    assert quality["readiness_passed"] is True
    assert quality["readiness"]["binding_passed"] is True
    assert quality["readiness"]["clear_endoscopy_precision"] == 0.93
    assert "clear_endoscopy" in quality[SUGGESTION]


def test_preflight_blocks_quality_model_metrics_hash_mismatch(tmp_path):
    (tmp_path / "models").mkdir()
    (tmp_path / "rules").mkdir()
    (tmp_path / "models" / "endoscopy_lesion.pt").write_bytes(b"fake")
    (tmp_path / "models" / "endoscopy_quality.pt").write_bytes(b"fake")
    (tmp_path / "models" / "endoscopy_quality.metrics.json").write_text(
        json.dumps(_ready_quality_metrics(checkpoint_sha256="0" * 64), ensure_ascii=False),
        encoding="utf-8",
    )
    (tmp_path / "rules" / "endoscopy_rules.json").write_text("{}", encoding="utf-8")

    rows = check_runtime_components(tmp_path)
    quality = {row["id"]: row for row in rows}["quality_model"]

    assert quality["readiness_passed"] is False
    assert quality["readiness"]["binding_passed"] is False
    assert quality[STATUS] == "模型与指标不匹配"
