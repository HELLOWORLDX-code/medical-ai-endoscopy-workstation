"""Audit the latest release payload for local path leaks and packaging scope."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.model_readiness import assess_multiclass_readiness, assess_quality_model_readiness, load_metrics_file

USER_TOKEN = "jin" + "yuhao"
DEFAULT_PATTERNS = [
    ("C:" + "\\Users\\" + USER_TOKEN).encode("utf-8"),
    USER_TOKEN.encode("utf-8"),
    ("endoscopy" + "_ai_detect").encode("utf-8"),
]
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
DATA_EXTS = IMAGE_EXTS | {".csv", ".json", ".jsonl"}
MULTICLASS_MODEL = "endoscopy_multiclass.pt"
MULTICLASS_METRICS = "endoscopy_multiclass.metrics.json"
QUALITY_MODEL = "endoscopy_quality.pt"
QUALITY_METRICS = "endoscopy_quality.metrics.json"
REQUIRED_QUALITY_PAYLOAD_FILES = [
    Path("src/model_readiness.py"),
    Path("src/quality_detector.py"),
    Path("src/preflight.py"),
    Path("src/model_validation_dashboard.py"),
    Path("tools/train_quality_model.py"),
    Path("tools/evaluate_quality_model.py"),
    Path("tools/release_payload_audit.py"),
    Path("datasets/endoscopy_quality/README.md"),
]
REQUIRED_REPORT_RULE_PAYLOAD_FILES = [
    Path("src/ocr_report.py"),
    Path("rules/endoscopy_rules.json"),
    Path("rules/report_rule_eval_cases.json"),
    Path("rules/report_rule_ocr_noise_cases.json"),
    Path("rules/fusion_eval_cases.json"),
    Path("tools/evaluate_report_rules.py"),
    Path("tools/evaluate_fusion_rules.py"),
    Path("tools/evaluate_scene_advice.py"),
]
REQUIRED_MODEL_HANDOFF_PAYLOAD_FILES = [
    Path("src/model_handoff.py"),
    Path("tools/check_model_handoff.py"),
    Path("docs/MODEL_HANDOFF_CHECKLIST.md"),
]
REQUIRED_QUALITY_PAYLOAD_DIRS = [
    Path("datasets/endoscopy_quality/train/clear_endoscopy"),
    Path("datasets/endoscopy_quality/train/report_sheet"),
    Path("datasets/endoscopy_quality/train/low_quality"),
    Path("datasets/endoscopy_quality/train/non_endoscopy"),
    Path("datasets/endoscopy_quality/val/clear_endoscopy"),
    Path("datasets/endoscopy_quality/val/report_sheet"),
    Path("datasets/endoscopy_quality/val/low_quality"),
    Path("datasets/endoscopy_quality/val/non_endoscopy"),
    Path("datasets/endoscopy_quality/test/clear_endoscopy"),
    Path("datasets/endoscopy_quality/test/report_sheet"),
    Path("datasets/endoscopy_quality/test/low_quality"),
    Path("datasets/endoscopy_quality/test/non_endoscopy"),
]
REQUIRED_MULTICLASS_METRIC_FIELDS = {
    "accuracy",
    "balanced_accuracy",
    "high_risk_recall_min",
    "high_risk_recall_mean",
    "low_quality_recall",
    "per_class",
    "confusion_matrix",
}
REQUIRED_PER_CLASS_METRIC_FIELDS = {
    "precision",
    "recall",
    "sensitivity",
    "specificity",
    "f1",
    "support",
    "false_positive",
    "false_negative",
}
TOP_LEVEL_RATE_FIELDS = {"accuracy", "balanced_accuracy"}
OPTIONAL_TOP_LEVEL_RATE_FIELDS = {"high_risk_recall_min", "high_risk_recall_mean", "low_quality_recall"}
PER_CLASS_RATE_FIELDS = {"precision", "recall", "sensitivity", "specificity", "f1"}
PER_CLASS_COUNT_FIELDS = {"support", "false_positive", "false_negative"}
METRIC_TOLERANCE = 0.001


def latest_build_dir(kind: str) -> Path:
    release = ROOT / "release"
    dirs = sorted(
        release.glob(f"_build_self_extracting_{kind}_*"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not dirs:
        raise FileNotFoundError(f"Could not find release/_build_self_extracting_{kind}_*")
    return dirs[0]


def select_build_dir(kind: str, explicit: str | None = None) -> Path:
    if not explicit:
        return latest_build_dir(kind)
    path = Path(explicit).resolve()
    if not path.exists():
        raise FileNotFoundError(f"{kind} build directory does not exist: {path}")
    if not path.is_dir():
        raise NotADirectoryError(f"{kind} build path is not a directory: {path}")
    if not (path / "payload").is_dir():
        raise FileNotFoundError(f"{kind} build directory is missing payload/: {path}")
    expected_token = f"_build_self_extracting_{kind}_"
    if expected_token not in path.name:
        raise ValueError(f"{kind} build directory name must contain {expected_token}: {path}")
    return path


def stable_release_files() -> list[Path]:
    """Find user-facing installer files without relying on hard-coded Unicode names."""
    release = ROOT / "release"
    patterns = [
        "*最新版.vbs",
        "*最新版.cmd",
        "Xinjiang_Endoscopy_AI_Workstation_GUI_Setup_*.vbs",
        "Xinjiang_Endoscopy_AI_Workstation_OneClick_Setup_*.cmd",
    ]
    found: dict[str, Path] = {}
    for pattern in patterns:
        matches = [path for path in release.glob(pattern) if path.is_file()]
        if matches:
            path = max(matches, key=lambda p: p.stat().st_mtime)
            found[str(path.resolve())] = path
    return sorted(found.values(), key=lambda p: p.stat().st_mtime, reverse=True)


def scan_file(path: Path, patterns: list[bytes]) -> list[str]:
    try:
        data = path.read_bytes()
    except Exception:
        return []
    hits = []
    lower = data.lower()
    for pattern in patterns:
        if pattern.lower() in lower:
            hits.append(pattern.decode("utf-8", errors="ignore"))
    return hits


def scan_tree(root: Path, patterns: list[bytes]) -> list[dict[str, str]]:
    findings = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        hits = scan_file(path, patterns)
        for hit in hits:
            findings.append({"file": str(path), "pattern": hit})
    return findings


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def metric_finding(source: Path | str, problem: str, detail: str) -> dict[str, str]:
    return {"source": str(source), "problem": problem, "detail": detail}


def is_finite_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def is_non_negative_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_rate_field(value, source: Path | str, field_path: str, *, allow_none: bool = False) -> list[dict[str, str]]:
    if value is None and allow_none:
        return []
    if not is_finite_number(value) or float(value) < 0.0 or float(value) > 1.0:
        return [metric_finding(source, "invalid_metric_value", f"{field_path} must be between 0 and 1")]
    return []


def validate_count_field(value, source: Path | str, field_path: str) -> list[dict[str, str]]:
    if not is_non_negative_int(value):
        return [metric_finding(source, "invalid_metric_value", f"{field_path} must be a non-negative integer")]
    return []


def validate_expected_metric(value, expected: float, source: Path | str, field_path: str) -> list[dict[str, str]]:
    if not is_finite_number(value) or abs(float(value) - expected) > METRIC_TOLERANCE:
        return [
            metric_finding(
                source,
                "metric_value_mismatch",
                f"{field_path}={value} expected={round(expected, 6)}",
            )
        ]
    return []


def validate_multiclass_metrics(data: dict, source: Path | str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    missing = sorted(REQUIRED_MULTICLASS_METRIC_FIELDS - set(data))
    if missing:
        findings.append(metric_finding(source, "missing_metric_fields", ",".join(missing)))

    for field in sorted(TOP_LEVEL_RATE_FIELDS):
        if field in data:
            findings.extend(validate_rate_field(data.get(field), source, field))
    for field in sorted(OPTIONAL_TOP_LEVEL_RATE_FIELDS):
        if field in data:
            findings.extend(validate_rate_field(data.get(field), source, field, allow_none=True))

    labels = data.get("labels", [])
    if not isinstance(labels, list) or not labels:
        findings.append(metric_finding(source, "invalid_labels", "labels must be a non-empty list"))
        labels = []
    elif len(set(str(label) for label in labels)) != len(labels):
        findings.append(metric_finding(source, "invalid_labels", "labels must be unique"))

    matrix = data.get("confusion_matrix", [])
    matrix_valid = False
    if not isinstance(matrix, list) or len(matrix) != len(labels):
        findings.append(metric_finding(source, "invalid_confusion_matrix", "matrix must match labels length"))
    else:
        matrix_valid = True
        for row in matrix:
            if not isinstance(row, list) or len(row) != len(labels):
                findings.append(metric_finding(source, "invalid_confusion_matrix", "matrix must be square"))
                matrix_valid = False
                break
            for cell in row:
                if not is_non_negative_int(cell):
                    findings.append(metric_finding(source, "invalid_confusion_matrix", "matrix values must be non-negative integers"))
                    matrix_valid = False
                    break
            if not matrix_valid:
                break
    if matrix_valid:
        total = sum(sum(row) for row in matrix)
        correct = sum(matrix[i][i] for i in range(len(labels)))
        if total > 0 and "accuracy" in data:
            findings.extend(validate_expected_metric(data["accuracy"], correct / total, source, "accuracy"))

    per_class = data.get("per_class", {})
    if not isinstance(per_class, dict):
        findings.append(metric_finding(source, "invalid_per_class", "per_class must be an object"))
        return findings
    extra_labels = sorted(str(label) for label in per_class if str(label) not in {str(item) for item in labels})
    if extra_labels:
        findings.append(metric_finding(source, "unexpected_per_class_labels", ",".join(extra_labels)))

    expected_recalls: list[float] = []
    expected_low_quality_recall: float | None = None

    for idx, label in enumerate(labels):
        metrics = per_class.get(label)
        if not isinstance(metrics, dict):
            findings.append(metric_finding(source, "missing_per_class_label", str(label)))
            continue
        missing_class_fields = sorted(REQUIRED_PER_CLASS_METRIC_FIELDS - set(metrics))
        if missing_class_fields:
            findings.append(
                metric_finding(
                    source,
                    "missing_per_class_fields",
                    f"{label}:{','.join(missing_class_fields)}",
                )
            )
        for field in sorted(PER_CLASS_RATE_FIELDS):
            if field in metrics:
                findings.extend(validate_rate_field(metrics.get(field), source, f"per_class.{label}.{field}"))
        for field in sorted(PER_CLASS_COUNT_FIELDS):
            if field in metrics:
                findings.extend(validate_count_field(metrics.get(field), source, f"per_class.{label}.{field}"))
        if "recall" in metrics and "sensitivity" in metrics and is_finite_number(metrics["recall"]) and is_finite_number(metrics["sensitivity"]):
            if abs(float(metrics["recall"]) - float(metrics["sensitivity"])) > 0.0001:
                findings.append(metric_finding(source, "metric_value_mismatch", f"{label}: recall and sensitivity must match"))
        if matrix_valid:
            tp = matrix[idx][idx]
            row_sum = sum(matrix[idx])
            col_sum = sum(matrix[row_idx][idx] for row_idx in range(len(labels)))
            fn = row_sum - tp
            fp = col_sum - tp
            tn = sum(sum(row) for row in matrix) - tp - fn - fp
            expected_precision = tp / (tp + fp) if tp + fp else 0.0
            expected_recall = tp / (tp + fn) if tp + fn else 0.0
            expected_specificity = tn / (tn + fp) if tn + fp else 0.0
            expected_f1 = 2 * expected_precision * expected_recall / (expected_precision + expected_recall) if expected_precision + expected_recall else 0.0
            expected_recalls.append(expected_recall)
            if label == "low_quality":
                expected_low_quality_recall = expected_recall
            expected_rates = {
                "precision": expected_precision,
                "recall": expected_recall,
                "sensitivity": expected_recall,
                "specificity": expected_specificity,
                "f1": expected_f1,
            }
            for field, expected in expected_rates.items():
                if field in metrics:
                    findings.extend(validate_expected_metric(metrics[field], expected, source, f"per_class.{label}.{field}"))
            expected_counts = {
                "support": row_sum,
                "false_positive": fp,
                "false_negative": fn,
            }
            for field, expected in expected_counts.items():
                if field in metrics and is_non_negative_int(metrics[field]) and metrics[field] != expected:
                    findings.append(
                        metric_finding(
                            source,
                            "metric_count_mismatch",
                            f"per_class.{label}.{field}={metrics[field]} expected={expected}",
                        )
                    )
    if matrix_valid and expected_recalls:
        if "balanced_accuracy" in data:
            findings.extend(validate_expected_metric(data["balanced_accuracy"], sum(expected_recalls) / len(expected_recalls), source, "balanced_accuracy"))
        if expected_low_quality_recall is not None and "low_quality_recall" in data:
            findings.extend(validate_expected_metric(data["low_quality_recall"], expected_low_quality_recall, source, "low_quality_recall"))
    return findings


def load_json_metrics(path: Path) -> tuple[dict, list[dict[str, str]]]:
    if not path.exists():
        return {}, [metric_finding(path, "missing_file", "metrics JSON is missing")]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {}, [metric_finding(path, "invalid_json", str(exc))]
    if not isinstance(data, dict):
        return {}, [metric_finding(path, "invalid_json", "top-level JSON must be an object")]
    return data, validate_multiclass_metrics(data, path)


def load_checkpoint_metrics(path: Path) -> tuple[dict, list[dict[str, str]]]:
    if not path.exists():
        return {}, [metric_finding(path, "missing_file", "checkpoint is missing")]
    try:
        import torch
    except Exception as exc:
        return {}, [metric_finding(path, "torch_unavailable", str(exc))]
    try:
        checkpoint = torch.load(path, map_location="cpu")
    except Exception as exc:
        return {}, [metric_finding(path, "checkpoint_load_failed", str(exc))]
    if not isinstance(checkpoint, dict):
        return {}, [metric_finding(path, "invalid_checkpoint", "checkpoint must be a dict")]
    metrics = checkpoint.get("metrics")
    if not isinstance(metrics, dict):
        return {}, [metric_finding(path, "missing_checkpoint_metrics", "checkpoint['metrics'] is missing")]
    return metrics, validate_multiclass_metrics(metrics, f"{path}:metrics")


def compare_file_hash(reference: Path, candidate: Path, label: str) -> list[dict[str, str]]:
    if not reference.exists():
        return [metric_finding(reference, "missing_reference", label)]
    if not candidate.exists():
        return [metric_finding(candidate, "missing_payload_artifact", label)]
    reference_hash = file_sha256(reference)
    candidate_hash = file_sha256(candidate)
    if reference_hash != candidate_hash:
        return [
            metric_finding(
                candidate,
                "payload_artifact_out_of_sync",
                f"{label}: root={reference_hash} payload={candidate_hash}",
            )
        ]
    return []


def audit_required_quality_payload_items(payload_roots: list[Path]) -> dict:
    findings: list[dict[str, str]] = []
    artifacts = {"payloads": []}
    for payload_root in payload_roots:
        payload_artifact = {"root": str(payload_root), "files": [], "directories": []}
        for relative in REQUIRED_QUALITY_PAYLOAD_FILES:
            reference = ROOT / relative
            candidate = payload_root / relative
            findings.extend(compare_file_hash(reference, candidate, str(relative).replace("\\", "/")))
            payload_artifact["files"].append(
                {
                    "relative": str(relative).replace("\\", "/"),
                    "path": str(candidate),
                    "exists": candidate.is_file(),
                    "sha256": file_sha256(candidate) if candidate.is_file() else "",
                }
            )
        for relative in REQUIRED_QUALITY_PAYLOAD_DIRS:
            reference = ROOT / relative
            candidate = payload_root / relative
            if not reference.is_dir():
                findings.append(metric_finding(reference, "missing_reference_directory", str(relative).replace("\\", "/")))
            if not candidate.is_dir():
                findings.append(metric_finding(candidate, "missing_payload_directory", str(relative).replace("\\", "/")))
            payload_artifact["directories"].append(
                {
                    "relative": str(relative).replace("\\", "/"),
                    "path": str(candidate),
                    "exists": candidate.is_dir(),
                }
            )
        artifacts["payloads"].append(payload_artifact)
    return {"findings": findings, "artifacts": artifacts}


def audit_required_report_rule_payload_items(payload_roots: list[Path]) -> dict:
    findings: list[dict[str, str]] = []
    artifacts = {"payloads": []}
    for payload_root in payload_roots:
        payload_artifact = {"root": str(payload_root), "files": []}
        for relative in REQUIRED_REPORT_RULE_PAYLOAD_FILES:
            reference = ROOT / relative
            candidate = payload_root / relative
            findings.extend(compare_file_hash(reference, candidate, str(relative).replace("\\", "/")))
            payload_artifact["files"].append(
                {
                    "relative": str(relative).replace("\\", "/"),
                    "path": str(candidate),
                    "exists": candidate.is_file(),
                    "sha256": file_sha256(candidate) if candidate.is_file() else "",
                }
            )
        artifacts["payloads"].append(payload_artifact)
    return {"findings": findings, "artifacts": artifacts}


def audit_required_model_handoff_payload_items(payload_roots: list[Path]) -> dict:
    findings: list[dict[str, str]] = []
    artifacts = {"payloads": []}
    for payload_root in payload_roots:
        payload_artifact = {"root": str(payload_root), "files": []}
        for relative in REQUIRED_MODEL_HANDOFF_PAYLOAD_FILES:
            reference = ROOT / relative
            candidate = payload_root / relative
            findings.extend(compare_file_hash(reference, candidate, str(relative).replace("\\", "/")))
            payload_artifact["files"].append(
                {
                    "relative": str(relative).replace("\\", "/"),
                    "path": str(candidate),
                    "exists": candidate.is_file(),
                    "sha256": file_sha256(candidate) if candidate.is_file() else "",
                }
            )
        artifacts["payloads"].append(payload_artifact)
    return {"findings": findings, "artifacts": artifacts}


def stable_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def load_checkpoint_dict(path: Path) -> tuple[dict, list[dict[str, str]]]:
    if not path.exists():
        return {}, [metric_finding(path, "missing_file", "checkpoint is missing")]
    try:
        import torch
    except Exception as exc:
        return {}, [metric_finding(path, "torch_unavailable", str(exc))]
    try:
        checkpoint = torch.load(path, map_location="cpu")
    except Exception as exc:
        return {}, [metric_finding(path, "checkpoint_load_failed", str(exc))]
    if not isinstance(checkpoint, dict):
        return {}, [metric_finding(path, "invalid_checkpoint", "checkpoint must be a dict")]
    return checkpoint, []


def quality_checkpoint_consistency_findings(sidecar_metrics: dict, checkpoint: dict, source: Path | str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    checkpoint_labels = checkpoint.get("labels") or checkpoint.get("label_ids")
    if not isinstance(checkpoint_labels, list) or not checkpoint_labels:
        findings.append(metric_finding(source, "quality_checkpoint_missing_labels", "checkpoint labels are required"))
    elif list(sidecar_metrics.get("labels", [])) != [str(item) for item in checkpoint_labels]:
        findings.append(metric_finding(source, "quality_checkpoint_label_mismatch", "checkpoint labels differ from sidecar metrics"))

    checkpoint_metrics = checkpoint.get("metrics")
    if not isinstance(checkpoint_metrics, dict) or not checkpoint_metrics:
        findings.append(metric_finding(source, "quality_checkpoint_missing_embedded_metrics", "checkpoint['metrics'] is required"))
        return findings

    sidecar_model_id = str(sidecar_metrics.get("quality_model_id") or sidecar_metrics.get("model_id") or "")
    checkpoint_model_id = str(checkpoint.get("quality_model_id") or checkpoint.get("model_id") or "")
    checkpoint_metric_model_id = str(checkpoint_metrics.get("quality_model_id") or checkpoint_metrics.get("model_id") or "")
    if not sidecar_model_id or not checkpoint_model_id or not checkpoint_metric_model_id:
        findings.append(metric_finding(source, "quality_model_id_missing", "quality_model_id is required in sidecar, checkpoint and checkpoint metrics"))
    elif sidecar_model_id != checkpoint_model_id or sidecar_model_id != checkpoint_metric_model_id:
        findings.append(metric_finding(source, "quality_model_id_mismatch", "quality_model_id differs between sidecar and checkpoint"))

    if str(sidecar_metrics.get("scope_note", "")) != str(checkpoint.get("scope_note", "")):
        findings.append(metric_finding(source, "quality_scope_note_mismatch", "scope_note differs between sidecar and checkpoint"))

    required_metric_keys = [
        "quality_model_id",
        "accuracy",
        "balanced_accuracy",
        "rejection_recall_min",
        "rejection_recall_mean",
        "clear_endoscopy_precision",
        "per_class",
        "confusion_matrix",
    ]
    for key in required_metric_keys:
        if key not in sidecar_metrics:
            findings.append(metric_finding(source, "quality_sidecar_metric_missing_field", key))
            continue
        if key not in checkpoint_metrics:
            findings.append(metric_finding(source, "quality_checkpoint_metric_missing_field", key))
            continue
        if stable_json(sidecar_metrics.get(key)) != stable_json(checkpoint_metrics.get(key)):
            findings.append(metric_finding(source, "quality_checkpoint_metric_mismatch", key))
    return findings


def multiclass_checkpoint_consistency_findings(sidecar_metrics: dict, checkpoint: dict, source: Path | str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    checkpoint_labels = checkpoint.get("labels") or checkpoint.get("label_ids")
    if not isinstance(checkpoint_labels, list) or not checkpoint_labels:
        findings.append(metric_finding(source, "multiclass_checkpoint_missing_labels", "checkpoint labels are required"))
    elif list(sidecar_metrics.get("labels", [])) != [str(item) for item in checkpoint_labels]:
        findings.append(metric_finding(source, "multiclass_checkpoint_label_mismatch", "checkpoint labels differ from sidecar metrics"))

    checkpoint_metrics = checkpoint.get("metrics")
    if not isinstance(checkpoint_metrics, dict) or not checkpoint_metrics:
        findings.append(metric_finding(source, "multiclass_checkpoint_missing_embedded_metrics", "checkpoint['metrics'] is required"))
        return findings

    sidecar_model_id = str(sidecar_metrics.get("multiclass_model_id") or sidecar_metrics.get("model_id") or "")
    checkpoint_model_id = str(checkpoint.get("multiclass_model_id") or checkpoint.get("model_id") or "")
    checkpoint_metric_model_id = str(checkpoint_metrics.get("multiclass_model_id") or checkpoint_metrics.get("model_id") or "")
    if not sidecar_model_id or not checkpoint_model_id or not checkpoint_metric_model_id:
        findings.append(metric_finding(source, "multiclass_model_id_missing", "multiclass_model_id is required in sidecar, checkpoint and checkpoint metrics"))
    elif sidecar_model_id != checkpoint_model_id or sidecar_model_id != checkpoint_metric_model_id:
        findings.append(metric_finding(source, "multiclass_model_id_mismatch", "multiclass_model_id differs between sidecar and checkpoint"))

    if str(sidecar_metrics.get("scope_note", "")) != str(checkpoint.get("scope_note", "")):
        findings.append(metric_finding(source, "multiclass_scope_note_mismatch", "scope_note differs between sidecar and checkpoint"))

    required_metric_keys = [
        "multiclass_model_id",
        "labels",
        "accuracy",
        "balanced_accuracy",
        "high_risk_recall_min",
        "high_risk_recall_mean",
        "low_quality_recall",
        "per_class",
        "confusion_matrix",
    ]
    for key in required_metric_keys:
        if key not in sidecar_metrics:
            findings.append(metric_finding(source, "multiclass_sidecar_metric_missing_field", key))
            continue
        if key not in checkpoint_metrics:
            findings.append(metric_finding(source, "multiclass_checkpoint_metric_missing_field", key))
            continue
        if stable_json(sidecar_metrics.get(key)) != stable_json(checkpoint_metrics.get(key)):
            findings.append(metric_finding(source, "multiclass_checkpoint_metric_mismatch", key))
    return findings


def audit_optional_quality_model_artifacts(model_root: Path, payload_roots: list[Path]) -> dict:
    findings: list[dict[str, str]] = []
    root_checkpoint = model_root / QUALITY_MODEL
    root_metrics = model_root / QUALITY_METRICS
    root_has_checkpoint = root_checkpoint.exists()
    root_has_metrics = root_metrics.exists()
    artifacts = {
        "root_checkpoint": str(root_checkpoint),
        "root_metrics": str(root_metrics),
        "root_checkpoint_exists": root_has_checkpoint,
        "root_metrics_exists": root_has_metrics,
        "root_checkpoint_sha256": file_sha256(root_checkpoint) if root_has_checkpoint else "",
        "root_metrics_sha256": file_sha256(root_metrics) if root_has_metrics else "",
        "readiness": None,
        "payloads": [],
    }

    if root_has_checkpoint != root_has_metrics:
        findings.append(
            metric_finding(
                model_root,
                "quality_model_pair_incomplete",
                "endoscopy_quality.pt and endoscopy_quality.metrics.json must be copied as a pair",
            )
        )

    if root_has_checkpoint and root_has_metrics:
        metrics = load_metrics_file(root_metrics)
        readiness = assess_quality_model_readiness(metrics)
        artifacts["readiness"] = readiness
        root_checkpoint_data, root_checkpoint_findings = load_checkpoint_dict(root_checkpoint)
        findings.extend(root_checkpoint_findings)
        if not root_checkpoint_findings:
            findings.extend(quality_checkpoint_consistency_findings(metrics, root_checkpoint_data, root_checkpoint))
        if not readiness.get("passed"):
            findings.append(metric_finding(root_metrics, "quality_model_not_ready", str(readiness.get("status", ""))))
        expected_hash = str(metrics.get("checkpoint_sha256", "")).strip().lower()
        actual_hash = file_sha256(root_checkpoint).lower()
        if not expected_hash:
            findings.append(metric_finding(root_metrics, "quality_model_missing_checkpoint_sha256", QUALITY_METRICS))
        elif expected_hash != actual_hash:
            findings.append(
                metric_finding(
                    root_metrics,
                    "quality_model_hash_mismatch",
                    f"metrics={expected_hash} checkpoint={actual_hash}",
                )
            )
        for payload_root in payload_roots:
            payload_model_root = payload_root / "models"
            payload_checkpoint = payload_model_root / QUALITY_MODEL
            payload_metrics = payload_model_root / QUALITY_METRICS
            payload_metrics_data = load_metrics_file(payload_metrics)
            payload_readiness = assess_quality_model_readiness(payload_metrics_data)
            findings.extend(compare_file_hash(root_checkpoint, payload_checkpoint, QUALITY_MODEL))
            findings.extend(compare_file_hash(root_metrics, payload_metrics, QUALITY_METRICS))
            payload_artifact = {
                "root": str(payload_root),
                "checkpoint": str(payload_checkpoint),
                "metrics": str(payload_metrics),
                "checkpoint_exists": payload_checkpoint.exists(),
                "metrics_exists": payload_metrics.exists(),
                "checkpoint_sha256": file_sha256(payload_checkpoint) if payload_checkpoint.exists() else "",
                "metrics_sha256": file_sha256(payload_metrics) if payload_metrics.exists() else "",
                "readiness_passed": payload_readiness.get("passed"),
                "quality_model_id": payload_metrics_data.get("quality_model_id", "") if isinstance(payload_metrics_data, dict) else "",
            }
            artifacts["payloads"].append(payload_artifact)
            if payload_checkpoint.exists() and payload_metrics.exists():
                payload_checkpoint_data, payload_checkpoint_findings = load_checkpoint_dict(payload_checkpoint)
                findings.extend(payload_checkpoint_findings)
                if not payload_checkpoint_findings:
                    findings.extend(quality_checkpoint_consistency_findings(payload_metrics_data, payload_checkpoint_data, payload_checkpoint))
                payload_expected_hash = str(payload_metrics_data.get("checkpoint_sha256", "")).strip().lower()
                payload_actual_hash = file_sha256(payload_checkpoint).lower()
                if payload_expected_hash != payload_actual_hash:
                    findings.append(
                        metric_finding(
                            payload_metrics,
                            "payload_quality_model_hash_mismatch",
                            f"metrics={payload_expected_hash} checkpoint={payload_actual_hash}",
                        )
                    )
                if not payload_readiness.get("passed"):
                    findings.append(metric_finding(payload_metrics, "payload_quality_model_not_ready", str(payload_readiness.get("status", ""))))
    else:
        for payload_root in payload_roots:
            payload_model_root = payload_root / "models"
            payload_checkpoint = payload_model_root / QUALITY_MODEL
            payload_metrics = payload_model_root / QUALITY_METRICS
            if payload_checkpoint.exists() or payload_metrics.exists():
                findings.append(
                    metric_finding(
                        payload_model_root,
                        "unexpected_quality_model_payload_artifact",
                        "payload contains quality model artifacts that are absent from root models/",
                    )
                )
            artifacts["payloads"].append(
                {
                    "root": str(payload_root),
                    "checkpoint": str(payload_checkpoint),
                    "metrics": str(payload_metrics),
                    "checkpoint_exists": payload_checkpoint.exists(),
                    "metrics_exists": payload_metrics.exists(),
                }
            )

    return {"findings": findings, "artifacts": artifacts}


def audit_multiclass_artifacts(model_root: Path, payload_roots: list[Path]) -> dict:
    findings: list[dict[str, str]] = []
    root_metrics = model_root / MULTICLASS_METRICS
    root_checkpoint = model_root / MULTICLASS_MODEL
    root_metrics_data, root_metrics_findings = load_json_metrics(root_metrics)
    root_checkpoint_metrics, root_checkpoint_findings = load_checkpoint_metrics(root_checkpoint)
    findings.extend(root_metrics_findings)
    findings.extend(root_checkpoint_findings)
    root_readiness = assess_multiclass_readiness(root_metrics_data)

    artifacts = {
        "root_metrics": str(root_metrics),
        "root_checkpoint": str(root_checkpoint),
        "root_metrics_sha256": file_sha256(root_metrics) if root_metrics.exists() else "",
        "root_checkpoint_sha256": file_sha256(root_checkpoint) if root_checkpoint.exists() else "",
        "root_metric_labels": root_metrics_data.get("labels", []) if isinstance(root_metrics_data, dict) else [],
        "root_checkpoint_metric_labels": root_checkpoint_metrics.get("labels", []) if isinstance(root_checkpoint_metrics, dict) else [],
        "readiness": root_readiness,
        "payloads": [],
    }

    if root_readiness.get("passed"):
        expected_hash = str(root_metrics_data.get("checkpoint_sha256", "")).strip().lower()
        actual_hash = file_sha256(root_checkpoint).lower() if root_checkpoint.exists() else ""
        if not expected_hash:
            findings.append(metric_finding(root_metrics, "multiclass_missing_checkpoint_sha256", MULTICLASS_METRICS))
        elif expected_hash != actual_hash:
            findings.append(metric_finding(root_metrics, "multiclass_hash_mismatch", f"metrics={expected_hash} checkpoint={actual_hash}"))
        root_checkpoint_data, root_checkpoint_data_findings = load_checkpoint_dict(root_checkpoint)
        findings.extend(root_checkpoint_data_findings)
        if not root_checkpoint_data_findings:
            findings.extend(multiclass_checkpoint_consistency_findings(root_metrics_data, root_checkpoint_data, root_checkpoint))

    for payload_root in payload_roots:
        payload_model_root = payload_root / "models"
        payload_metrics = payload_model_root / MULTICLASS_METRICS
        payload_checkpoint = payload_model_root / MULTICLASS_MODEL
        payload_metrics_data, payload_metrics_findings = load_json_metrics(payload_metrics)
        payload_checkpoint_metrics, payload_checkpoint_findings = load_checkpoint_metrics(payload_checkpoint)
        payload_readiness = assess_multiclass_readiness(payload_metrics_data)
        findings.extend(payload_metrics_findings)
        findings.extend(payload_checkpoint_findings)
        findings.extend(compare_file_hash(root_metrics, payload_metrics, MULTICLASS_METRICS))
        findings.extend(compare_file_hash(root_checkpoint, payload_checkpoint, MULTICLASS_MODEL))
        if payload_readiness.get("passed"):
            payload_expected_hash = str(payload_metrics_data.get("checkpoint_sha256", "")).strip().lower()
            payload_actual_hash = file_sha256(payload_checkpoint).lower() if payload_checkpoint.exists() else ""
            if not payload_expected_hash:
                findings.append(metric_finding(payload_metrics, "payload_multiclass_missing_checkpoint_sha256", MULTICLASS_METRICS))
            elif payload_expected_hash != payload_actual_hash:
                findings.append(metric_finding(payload_metrics, "payload_multiclass_hash_mismatch", f"metrics={payload_expected_hash} checkpoint={payload_actual_hash}"))
            payload_checkpoint_data, payload_checkpoint_data_findings = load_checkpoint_dict(payload_checkpoint)
            findings.extend(payload_checkpoint_data_findings)
            if not payload_checkpoint_data_findings:
                findings.extend(multiclass_checkpoint_consistency_findings(payload_metrics_data, payload_checkpoint_data, payload_checkpoint))
        artifacts["payloads"].append(
            {
                "root": str(payload_root),
                "metrics": str(payload_metrics),
                "checkpoint": str(payload_checkpoint),
                "metrics_sha256": file_sha256(payload_metrics) if payload_metrics.exists() else "",
                "checkpoint_sha256": file_sha256(payload_checkpoint) if payload_checkpoint.exists() else "",
                "metric_labels": payload_metrics_data.get("labels", []) if isinstance(payload_metrics_data, dict) else [],
                "checkpoint_metric_labels": payload_checkpoint_metrics.get("labels", []) if isinstance(payload_checkpoint_metrics, dict) else [],
                "readiness_passed": payload_readiness.get("passed"),
            }
        )

    return {"findings": findings, "artifacts": artifacts}


def inspect_payload(kind: str, payload_root: Path) -> dict:
    model_root = payload_root / "models"
    dataset_root = payload_root / "datasets"
    runtime_root = payload_root / "runtime"
    dataset_files = [
        p
        for p in dataset_root.rglob("*")
        if p.is_file() and p.suffix.lower() in DATA_EXTS
    ] if dataset_root.exists() else []
    runtime_files = [p for p in runtime_root.rglob("*") if p.is_file()] if runtime_root.exists() else []
    backup_files = [p for p in payload_root.rglob("*.bak*") if p.is_file()]
    payload_models = sorted(model_root.glob("*")) if model_root.exists() else []
    return {
        "kind": kind,
        "root": str(payload_root),
        "dataset_data_files": len(dataset_files),
        "dataset_data_sample": [str(p) for p in dataset_files[:10]],
        "runtime_files": len(runtime_files),
        "runtime_sample": [str(p) for p in runtime_files[:10]],
        "backup_files": [str(p) for p in backup_files],
        "models": [
            {"name": p.name, "bytes": p.stat().st_size}
            for p in payload_models
            if p.is_file()
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit latest release payload")
    parser.add_argument("--json", default=str(ROOT / "outputs" / "release_payload_audit.json"))
    parser.add_argument("--vbs-build", default=None, help="Explicit release/_build_self_extracting_vbs_* directory to audit.")
    parser.add_argument("--cmd-build", default=None, help="Explicit release/_build_self_extracting_cmd_* directory to audit.")
    args = parser.parse_args()

    vbs_build = select_build_dir("vbs", args.vbs_build)
    cmd_build = select_build_dir("cmd", args.cmd_build)
    payload_roots = [vbs_build / "payload", cmd_build / "payload"]
    direct_files = stable_release_files() + [
        ROOT / "models" / "endoscopy_lesion.pt",
        ROOT / "models" / "endoscopy_multiclass.pt",
    ]
    for optional in (ROOT / "models" / QUALITY_MODEL, ROOT / "models" / QUALITY_METRICS):
        if optional.exists():
            direct_files.append(optional)

    findings = []
    for payload in payload_roots:
        findings.extend(scan_tree(payload, DEFAULT_PATTERNS))
    for path in direct_files:
        for hit in scan_file(path, DEFAULT_PATTERNS):
            findings.append({"file": str(path), "pattern": hit})

    payload_audits = [
        inspect_payload("vbs", vbs_build / "payload"),
        inspect_payload("cmd", cmd_build / "payload"),
    ]
    dataset_data_count = sum(item["dataset_data_files"] for item in payload_audits)
    runtime_file_count = sum(item["runtime_files"] for item in payload_audits)
    backup_files = [path for item in payload_audits for path in item["backup_files"]]
    multiclass_audit = audit_multiclass_artifacts(ROOT / "models", payload_roots)
    multiclass_findings = multiclass_audit["findings"]
    quality_payload_audit = audit_required_quality_payload_items(payload_roots)
    quality_payload_findings = quality_payload_audit["findings"]
    report_rule_payload_audit = audit_required_report_rule_payload_items(payload_roots)
    report_rule_payload_findings = report_rule_payload_audit["findings"]
    model_handoff_payload_audit = audit_required_model_handoff_payload_items(payload_roots)
    model_handoff_payload_findings = model_handoff_payload_audit["findings"]
    quality_model_audit = audit_optional_quality_model_artifacts(ROOT / "models", payload_roots)
    quality_model_findings = quality_model_audit["findings"]
    result = {
        "passed": (
            not findings
            and dataset_data_count == 0
            and runtime_file_count == 0
            and not backup_files
            and not multiclass_findings
            and not quality_payload_findings
            and not report_rule_payload_findings
            and not model_handoff_payload_findings
            and not quality_model_findings
        ),
        "vbs_build": str(vbs_build),
        "cmd_build": str(cmd_build),
        "findings": findings,
        "multiclass_metric_findings": multiclass_findings,
        "multiclass_artifacts": multiclass_audit["artifacts"],
        "quality_payload_findings": quality_payload_findings,
        "quality_payload_artifacts": quality_payload_audit["artifacts"],
        "report_rule_payload_findings": report_rule_payload_findings,
        "report_rule_payload_artifacts": report_rule_payload_audit["artifacts"],
        "model_handoff_payload_findings": model_handoff_payload_findings,
        "model_handoff_payload_artifacts": model_handoff_payload_audit["artifacts"],
        "quality_model_findings": quality_model_findings,
        "quality_model_artifacts": quality_model_audit["artifacts"],
        "payloads": payload_audits,
        "scanned_release_files": [str(p) for p in direct_files if p.exists()],
        "dataset_data_files_in_payload": dataset_data_count,
        "dataset_image_files_in_payload": dataset_data_count,
        "runtime_files_in_payload": runtime_file_count,
        "backup_files_in_payload": backup_files,
        "payload_models": payload_audits[0]["models"],
    }

    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
