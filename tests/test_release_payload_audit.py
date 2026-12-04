import json
import shutil
import hashlib

import pytest

from src.model_readiness import REQUIRED_LABEL_IDS, REQUIRED_QUALITY_LABEL_IDS
from tools.release_payload_audit import REQUIRED_MULTICLASS_METRIC_FIELDS
from tools.release_payload_audit import REQUIRED_PER_CLASS_METRIC_FIELDS
from tools.release_payload_audit import REQUIRED_MODEL_HANDOFF_PAYLOAD_FILES
from tools.release_payload_audit import REQUIRED_REPORT_RULE_PAYLOAD_FILES
from tools.release_payload_audit import audit_multiclass_artifacts
from tools.release_payload_audit import audit_optional_quality_model_artifacts
from tools.release_payload_audit import audit_required_model_handoff_payload_items
from tools.release_payload_audit import audit_required_report_rule_payload_items
from tools.release_payload_audit import select_build_dir
from tools.release_payload_audit import validate_multiclass_metrics
from tools.release_payload_audit import ROOT


TEST_LABELS = ["low_quality", "normal", "polyp"]


def _file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _complete_metrics():
    per_class = {}
    for label in TEST_LABELS:
        per_class[label] = {
            "precision": 1.0,
            "recall": 1.0,
            "sensitivity": 1.0,
            "specificity": 1.0,
            "f1": 1.0,
            "support": 1,
            "false_positive": 0,
            "false_negative": 0,
        }
    return {
        "labels": TEST_LABELS,
        "accuracy": 1.0,
        "balanced_accuracy": 1.0,
        "high_risk_recall_min": None,
        "high_risk_recall_mean": None,
        "low_quality_recall": 1.0,
        "per_class": per_class,
        "confusion_matrix": [[1 if row == col else 0 for col in TEST_LABELS] for row in TEST_LABELS],
    }


def _complete_quality_metrics(*, quality_model_id="quality-test"):
    per_class = {
        label: {"precision": 0.93, "recall": 0.96, "f1": 0.945, "support": 240}
        for label in REQUIRED_QUALITY_LABEL_IDS
    }
    return {
        "quality_model_id": quality_model_id,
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


def _complete_formal_multiclass_metrics(*, model_id="multiclass-test"):
    per_class = {
        label: {
            "precision": 1.0,
            "recall": 1.0,
            "sensitivity": 1.0,
            "specificity": 1.0,
            "f1": 1.0,
            "support": 320,
            "false_positive": 0,
            "false_negative": 0,
        }
        for label in REQUIRED_LABEL_IDS
    }
    return {
        "multiclass_model_id": model_id,
        "labels": REQUIRED_LABEL_IDS,
        "accuracy": 1.0,
        "balanced_accuracy": 1.0,
        "high_risk_recall_min": 1.0,
        "high_risk_recall_mean": 1.0,
        "low_quality_recall": 1.0,
        "per_class": per_class,
        "confusion_matrix": [
            [320 if row == col else 0 for col in range(len(REQUIRED_LABEL_IDS))]
            for row in range(len(REQUIRED_LABEL_IDS))
        ],
        "scope_note": "doctor_confirmed_xinjiang_multiclass_validation_v1",
    }


@pytest.mark.parametrize("field", sorted(REQUIRED_MULTICLASS_METRIC_FIELDS))
def test_validate_multiclass_metrics_requires_every_top_level_field(field):
    metrics = _complete_metrics()
    metrics.pop(field)

    findings = validate_multiclass_metrics(metrics, "sample")

    assert any(
        item["problem"] == "missing_metric_fields" and field in item["detail"]
        for item in findings
    )


@pytest.mark.parametrize("label", TEST_LABELS)
@pytest.mark.parametrize("field", sorted(REQUIRED_PER_CLASS_METRIC_FIELDS))
def test_validate_multiclass_metrics_requires_every_per_class_field_for_every_label(label, field):
    metrics = _complete_metrics()
    metrics["per_class"][label].pop(field)

    findings = validate_multiclass_metrics(metrics, "sample")

    assert {
        "source": "sample",
        "problem": "missing_per_class_fields",
        "detail": f"{label}:{field}",
    } in findings


def test_validate_multiclass_metrics_rejects_invalid_numeric_values():
    metrics = _complete_metrics()
    metrics["accuracy"] = 1.2
    metrics["per_class"]["normal"]["precision"] = -0.1
    metrics["per_class"]["polyp"]["false_positive"] = -1

    findings = validate_multiclass_metrics(metrics, "sample")

    details = [item["detail"] for item in findings if item["problem"] == "invalid_metric_value"]
    assert "accuracy must be between 0 and 1" in details
    assert "per_class.normal.precision must be between 0 and 1" in details
    assert "per_class.polyp.false_positive must be a non-negative integer" in details


def test_validate_multiclass_metrics_rejects_invalid_matrix_values():
    metrics = _complete_metrics()
    metrics["confusion_matrix"][0][1] = -1

    findings = validate_multiclass_metrics(metrics, "sample")

    assert {
        "source": "sample",
        "problem": "invalid_confusion_matrix",
        "detail": "matrix values must be non-negative integers",
    } in findings


def test_validate_multiclass_metrics_rejects_extra_per_class_labels():
    metrics = _complete_metrics()
    metrics["per_class"]["unexpected"] = dict(metrics["per_class"]["normal"])

    findings = validate_multiclass_metrics(metrics, "sample")

    assert {
        "source": "sample",
        "problem": "unexpected_per_class_labels",
        "detail": "unexpected",
    } in findings


def test_validate_multiclass_metrics_checks_derived_rates_against_matrix():
    metrics = _complete_metrics()
    metrics["accuracy"] = 0.5
    metrics["balanced_accuracy"] = 0.5
    metrics["low_quality_recall"] = 0.5
    metrics["per_class"]["normal"]["precision"] = 0.5
    metrics["per_class"]["normal"]["f1"] = 0.5

    findings = validate_multiclass_metrics(metrics, "sample")

    mismatch_details = [item["detail"] for item in findings if item["problem"] == "metric_value_mismatch"]
    assert any(item.startswith("accuracy=0.5 expected=1.0") for item in mismatch_details)
    assert any(item.startswith("balanced_accuracy=0.5 expected=1.0") for item in mismatch_details)
    assert any(item.startswith("low_quality_recall=0.5 expected=1.0") for item in mismatch_details)
    assert any(item.startswith("per_class.normal.precision=0.5 expected=1.0") for item in mismatch_details)
    assert any(item.startswith("per_class.normal.f1=0.5 expected=1.0") for item in mismatch_details)


def test_validate_multiclass_metrics_checks_count_semantics_against_matrix():
    metrics = _complete_metrics()
    metrics["per_class"]["polyp"]["support"] = 99

    findings = validate_multiclass_metrics(metrics, "sample")

    assert any(
        item["problem"] == "metric_count_mismatch"
        and item["detail"] == "per_class.polyp.support=99 expected=1"
        for item in findings
    )


def test_validate_multiclass_metrics_requires_recall_and_sensitivity_to_match():
    metrics = _complete_metrics()
    metrics["per_class"]["normal"]["recall"] = 0.25
    metrics["per_class"]["normal"]["sensitivity"] = 0.75

    findings = validate_multiclass_metrics(metrics, "sample")

    assert {
        "source": "sample",
        "problem": "metric_value_mismatch",
        "detail": "normal: recall and sensitivity must match",
    } in findings


def test_select_build_dir_uses_explicit_payload_directory(tmp_path):
    build = tmp_path / "_build_self_extracting_vbs_manual"
    (build / "payload").mkdir(parents=True)

    assert select_build_dir("vbs", str(build)) == build.resolve()


def test_select_build_dir_rejects_explicit_directory_without_payload(tmp_path):
    build = tmp_path / "_build_self_extracting_vbs_manual"
    build.mkdir()

    with pytest.raises(FileNotFoundError):
        select_build_dir("vbs", str(build))


def test_select_build_dir_rejects_wrong_build_kind(tmp_path):
    build = tmp_path / "_build_self_extracting_cmd_manual"
    (build / "payload").mkdir(parents=True)

    with pytest.raises(ValueError):
        select_build_dir("vbs", str(build))


def test_audit_required_report_rule_payload_items_checks_hash_sync(tmp_path):
    payload_root = tmp_path / "payload"
    for relative in REQUIRED_REPORT_RULE_PAYLOAD_FILES:
        target = payload_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)

    clean = audit_required_report_rule_payload_items([payload_root])
    assert clean["findings"] == []

    changed = payload_root / REQUIRED_REPORT_RULE_PAYLOAD_FILES[0]
    changed.write_text(changed.read_text(encoding="utf-8") + "\n# stale payload\n", encoding="utf-8")

    dirty = audit_required_report_rule_payload_items([payload_root])
    assert any(item["problem"] == "payload_artifact_out_of_sync" for item in dirty["findings"])


def test_audit_required_model_handoff_payload_items_checks_hash_sync(tmp_path):
    payload_root = tmp_path / "payload"
    for relative in REQUIRED_MODEL_HANDOFF_PAYLOAD_FILES:
        target = payload_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)

    clean = audit_required_model_handoff_payload_items([payload_root])
    assert clean["findings"] == []

    changed = payload_root / REQUIRED_MODEL_HANDOFF_PAYLOAD_FILES[0]
    changed.write_text(changed.read_text(encoding="utf-8") + "\n# stale payload\n", encoding="utf-8")

    dirty = audit_required_model_handoff_payload_items([payload_root])
    assert any(item["problem"] == "payload_artifact_out_of_sync" for item in dirty["findings"])


def test_audit_multiclass_artifacts_checks_checkpoint_and_payload_hash(tmp_path):
    torch = pytest.importorskip("torch")
    model_root = tmp_path / "models"
    payload_root = tmp_path / "payload"
    payload_model_root = payload_root / "models"
    model_root.mkdir()
    payload_model_root.mkdir(parents=True)

    metrics = _complete_metrics()
    root_metrics = model_root / "endoscopy_multiclass.metrics.json"
    root_checkpoint = model_root / "endoscopy_multiclass.pt"
    root_metrics.write_text(json.dumps(metrics), encoding="utf-8")
    torch.save({"metrics": metrics}, root_checkpoint)
    shutil.copy2(root_metrics, payload_model_root / root_metrics.name)
    shutil.copy2(root_checkpoint, payload_model_root / root_checkpoint.name)

    clean = audit_multiclass_artifacts(model_root, [payload_root])
    assert clean["findings"] == []

    changed = dict(metrics)
    changed["accuracy"] = 0.5
    (payload_model_root / root_metrics.name).write_text(json.dumps(changed), encoding="utf-8")

    dirty = audit_multiclass_artifacts(model_root, [payload_root])
    assert any(item["problem"] == "payload_artifact_out_of_sync" for item in dirty["findings"])


def test_audit_multiclass_artifacts_detects_payload_checkpoint_hash_drift(tmp_path):
    torch = pytest.importorskip("torch")
    model_root = tmp_path / "models"
    payload_root = tmp_path / "payload"
    payload_model_root = payload_root / "models"
    model_root.mkdir()
    payload_model_root.mkdir(parents=True)

    metrics = _complete_metrics()
    root_metrics = model_root / "endoscopy_multiclass.metrics.json"
    root_checkpoint = model_root / "endoscopy_multiclass.pt"
    root_metrics.write_text(json.dumps(metrics), encoding="utf-8")
    torch.save({"metrics": metrics}, root_checkpoint)
    shutil.copy2(root_metrics, payload_model_root / root_metrics.name)
    shutil.copy2(root_checkpoint, payload_model_root / root_checkpoint.name)

    torch.save({"metrics": metrics, "extra": "stale-payload"}, payload_model_root / root_checkpoint.name)

    findings = audit_multiclass_artifacts(model_root, [payload_root])["findings"]

    assert any(
        item["problem"] == "payload_artifact_out_of_sync"
        and "endoscopy_multiclass.pt" in item["detail"]
        for item in findings
    )


def test_audit_multiclass_artifacts_detects_checkpoint_metric_missing_field(tmp_path):
    torch = pytest.importorskip("torch")
    model_root = tmp_path / "models"
    payload_root = tmp_path / "payload"
    payload_model_root = payload_root / "models"
    model_root.mkdir()
    payload_model_root.mkdir(parents=True)

    metrics = _complete_metrics()
    broken_metrics = dict(metrics)
    broken_metrics.pop("low_quality_recall")
    root_metrics = model_root / "endoscopy_multiclass.metrics.json"
    root_checkpoint = model_root / "endoscopy_multiclass.pt"
    root_metrics.write_text(json.dumps(metrics), encoding="utf-8")
    torch.save({"metrics": broken_metrics}, root_checkpoint)
    shutil.copy2(root_metrics, payload_model_root / root_metrics.name)
    shutil.copy2(root_checkpoint, payload_model_root / root_checkpoint.name)

    findings = audit_multiclass_artifacts(model_root, [payload_root])["findings"]

    assert any(
        item["problem"] == "missing_metric_fields"
        and "low_quality_recall" in item["detail"]
        and "endoscopy_multiclass.pt" in item["source"]
        for item in findings
    )


def test_audit_multiclass_artifacts_detects_payload_only_checkpoint_metric_missing_field(tmp_path):
    torch = pytest.importorskip("torch")
    model_root = tmp_path / "models"
    payload_root = tmp_path / "payload"
    payload_model_root = payload_root / "models"
    model_root.mkdir()
    payload_model_root.mkdir(parents=True)

    metrics = _complete_metrics()
    broken_metrics = dict(metrics)
    broken_metrics.pop("high_risk_recall_mean")
    root_metrics = model_root / "endoscopy_multiclass.metrics.json"
    root_checkpoint = model_root / "endoscopy_multiclass.pt"
    payload_checkpoint = payload_model_root / root_checkpoint.name
    root_metrics.write_text(json.dumps(metrics), encoding="utf-8")
    torch.save({"metrics": metrics}, root_checkpoint)
    shutil.copy2(root_metrics, payload_model_root / root_metrics.name)
    torch.save({"metrics": broken_metrics}, payload_checkpoint)

    findings = audit_multiclass_artifacts(model_root, [payload_root])["findings"]

    assert any(
        item["problem"] == "missing_metric_fields"
        and "high_risk_recall_mean" in item["detail"]
        and str(payload_checkpoint) in item["source"]
        for item in findings
    )


def test_audit_multiclass_artifacts_detects_payload_only_checkpoint_per_class_missing_field(tmp_path):
    torch = pytest.importorskip("torch")
    model_root = tmp_path / "models"
    payload_root = tmp_path / "payload"
    payload_model_root = payload_root / "models"
    model_root.mkdir()
    payload_model_root.mkdir(parents=True)

    metrics = _complete_metrics()
    broken_metrics = json.loads(json.dumps(metrics))
    broken_metrics["per_class"]["polyp"].pop("specificity")
    root_metrics = model_root / "endoscopy_multiclass.metrics.json"
    root_checkpoint = model_root / "endoscopy_multiclass.pt"
    payload_checkpoint = payload_model_root / root_checkpoint.name
    root_metrics.write_text(json.dumps(metrics), encoding="utf-8")
    torch.save({"metrics": metrics}, root_checkpoint)
    shutil.copy2(root_metrics, payload_model_root / root_metrics.name)
    torch.save({"metrics": broken_metrics}, payload_checkpoint)

    findings = audit_multiclass_artifacts(model_root, [payload_root])["findings"]

    assert any(
        item["problem"] == "missing_per_class_fields"
        and item["detail"] == "polyp:specificity"
        and str(payload_checkpoint) in item["source"]
        for item in findings
    )


def test_audit_multiclass_artifacts_accepts_bound_formal_model_pair(tmp_path):
    torch = pytest.importorskip("torch")
    model_root = tmp_path / "models"
    payload_root = tmp_path / "payload"
    payload_model_root = payload_root / "models"
    model_root.mkdir()
    payload_model_root.mkdir(parents=True)

    metrics = _complete_formal_multiclass_metrics()
    root_checkpoint = model_root / "endoscopy_multiclass.pt"
    root_metrics = model_root / "endoscopy_multiclass.metrics.json"
    torch.save(
        {
            "labels": REQUIRED_LABEL_IDS,
            "multiclass_model_id": metrics["multiclass_model_id"],
            "metrics": metrics,
            "scope_note": metrics["scope_note"],
        },
        root_checkpoint,
    )
    sidecar = {**metrics, "checkpoint_sha256": _file_sha256(root_checkpoint)}
    root_metrics.write_text(json.dumps(sidecar), encoding="utf-8")
    shutil.copy2(root_checkpoint, payload_model_root / root_checkpoint.name)
    shutil.copy2(root_metrics, payload_model_root / root_metrics.name)

    result = audit_multiclass_artifacts(model_root, [payload_root])

    assert result["findings"] == []
    assert result["artifacts"]["readiness"]["passed"] is True


def test_audit_multiclass_artifacts_detects_formal_checkpoint_metric_mismatch(tmp_path):
    torch = pytest.importorskip("torch")
    model_root = tmp_path / "models"
    payload_root = tmp_path / "payload"
    payload_model_root = payload_root / "models"
    model_root.mkdir()
    payload_model_root.mkdir(parents=True)

    sidecar_metrics = _complete_formal_multiclass_metrics()
    checkpoint_metrics = dict(sidecar_metrics)
    checkpoint_metrics["accuracy"] = 0.2
    root_checkpoint = model_root / "endoscopy_multiclass.pt"
    root_metrics = model_root / "endoscopy_multiclass.metrics.json"
    torch.save(
        {
            "labels": REQUIRED_LABEL_IDS,
            "multiclass_model_id": sidecar_metrics["multiclass_model_id"],
            "metrics": checkpoint_metrics,
            "scope_note": sidecar_metrics["scope_note"],
        },
        root_checkpoint,
    )
    sidecar = {**sidecar_metrics, "checkpoint_sha256": _file_sha256(root_checkpoint)}
    root_metrics.write_text(json.dumps(sidecar), encoding="utf-8")
    shutil.copy2(root_checkpoint, payload_model_root / root_checkpoint.name)
    shutil.copy2(root_metrics, payload_model_root / root_metrics.name)

    findings = audit_multiclass_artifacts(model_root, [payload_root])["findings"]

    assert any(item["problem"] == "multiclass_checkpoint_metric_mismatch" and item["detail"] == "accuracy" for item in findings)


def test_audit_optional_quality_model_artifacts_accepts_bound_model_pair(tmp_path):
    torch = pytest.importorskip("torch")
    model_root = tmp_path / "models"
    payload_root = tmp_path / "payload"
    payload_model_root = payload_root / "models"
    model_root.mkdir()
    payload_model_root.mkdir(parents=True)

    metrics = _complete_quality_metrics()
    root_checkpoint = model_root / "endoscopy_quality.pt"
    root_metrics = model_root / "endoscopy_quality.metrics.json"
    torch.save(
        {
            "labels": REQUIRED_QUALITY_LABEL_IDS,
            "quality_model_id": metrics["quality_model_id"],
            "metrics": metrics,
            "scope_note": metrics["scope_note"],
        },
        root_checkpoint,
    )
    sidecar = {**metrics, "checkpoint_sha256": _file_sha256(root_checkpoint)}
    root_metrics.write_text(json.dumps(sidecar), encoding="utf-8")
    shutil.copy2(root_checkpoint, payload_model_root / root_checkpoint.name)
    shutil.copy2(root_metrics, payload_model_root / root_metrics.name)

    result = audit_optional_quality_model_artifacts(model_root, [payload_root])

    assert result["findings"] == []


def test_audit_optional_quality_model_artifacts_detects_checkpoint_metric_mismatch(tmp_path):
    torch = pytest.importorskip("torch")
    model_root = tmp_path / "models"
    payload_root = tmp_path / "payload"
    payload_model_root = payload_root / "models"
    model_root.mkdir()
    payload_model_root.mkdir(parents=True)

    sidecar_metrics = _complete_quality_metrics()
    checkpoint_metrics = dict(sidecar_metrics)
    checkpoint_metrics["accuracy"] = 0.11
    root_checkpoint = model_root / "endoscopy_quality.pt"
    root_metrics = model_root / "endoscopy_quality.metrics.json"
    torch.save(
        {
            "labels": REQUIRED_QUALITY_LABEL_IDS,
            "quality_model_id": sidecar_metrics["quality_model_id"],
            "metrics": checkpoint_metrics,
            "scope_note": sidecar_metrics["scope_note"],
        },
        root_checkpoint,
    )
    sidecar = {**sidecar_metrics, "checkpoint_sha256": _file_sha256(root_checkpoint)}
    root_metrics.write_text(json.dumps(sidecar), encoding="utf-8")
    shutil.copy2(root_checkpoint, payload_model_root / root_checkpoint.name)
    shutil.copy2(root_metrics, payload_model_root / root_metrics.name)

    findings = audit_optional_quality_model_artifacts(model_root, [payload_root])["findings"]

    assert any(item["problem"] == "quality_checkpoint_metric_mismatch" and item["detail"] == "accuracy" for item in findings)


def test_audit_optional_quality_model_artifacts_rejects_payload_private_quality_model(tmp_path):
    torch = pytest.importorskip("torch")
    model_root = tmp_path / "models"
    payload_model_root = tmp_path / "payload" / "models"
    model_root.mkdir()
    payload_model_root.mkdir(parents=True)
    torch.save({"labels": REQUIRED_QUALITY_LABEL_IDS}, payload_model_root / "endoscopy_quality.pt")

    findings = audit_optional_quality_model_artifacts(model_root, [payload_model_root.parent])["findings"]

    assert any(item["problem"] == "unexpected_quality_model_payload_artifact" for item in findings)
