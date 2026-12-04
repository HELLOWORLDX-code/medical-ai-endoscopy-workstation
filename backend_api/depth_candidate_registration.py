"""Create a fail-closed manifest for a validated research depth/pose candidate.

This utility never runs a model and never enables patient mesh generation.  It
only turns a completed, checksum-verifiable benchmark report into the manifest
consumed by :mod:`backend_api.depth_model_registry`.  The candidate checkpoint
and evidence report must already be staged under the same local model folder.
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from .depth_model_registry import REQUIRED_METRICS, REQUIRED_THRESHOLD_FIELDS


class DepthCandidateRegistrationError(ValueError):
    """Raised when benchmark evidence cannot safely be registered."""


def register_research_candidate(
    *,
    candidate_id: str,
    version: str,
    checkpoint: Path,
    benchmark_report: Path,
    output_manifest: Path,
    device_profiles: list[str],
    validated_calibration_profiles: dict[str, str],
    model_provenance: dict[str, Any],
    minimum_validation_case_count: int,
    research_acceptance_thresholds: dict[str, Any],
    runtime_output_contract: dict[str, Any],
) -> dict[str, Any]:
    """Write a research-only manifest after validating offline evidence.

    The destination folder is the evidence boundary.  Requiring both the
    checkpoint and benchmark report beneath it prevents the public manifest
    from silently pointing outside the packaged/reviewed model tree.
    """
    identifier = _required_text(candidate_id, "candidate_id")
    model_version = _required_text(version, "version")
    profiles = sorted({_required_text(value, "device_profile") for value in device_profiles})
    if not profiles:
        raise DepthCandidateRegistrationError("At least one calibrated device profile is required.")
    calibration_profiles = _validated_calibration_profiles(validated_calibration_profiles)
    if set(calibration_profiles) != set(profiles):
        raise DepthCandidateRegistrationError("Each device profile must be bound to exactly one immutable calibration SHA-256.")
    if not isinstance(minimum_validation_case_count, int) or isinstance(minimum_validation_case_count, bool) or minimum_validation_case_count < 1:
        raise DepthCandidateRegistrationError("minimum_validation_case_count must be a positive integer.")
    thresholds = _validated_thresholds(research_acceptance_thresholds)
    output_contract = _validated_runtime_output_contract(runtime_output_contract)
    provenance = _validated_model_provenance(model_provenance)

    root = output_manifest.expanduser().resolve().parent
    model_path = _existing_file_inside(checkpoint, root, "checkpoint")
    report_path = _existing_file_inside(benchmark_report, root, "benchmark_report")
    report = _read_json_object(report_path, "benchmark_report")
    if report.get("status") != "research_evidence_ready":
        raise DepthCandidateRegistrationError("Benchmark report is not marked research_evidence_ready.")
    valid_case_count = report.get("valid_case_count")
    if not isinstance(valid_case_count, int) or isinstance(valid_case_count, bool) or valid_case_count < minimum_validation_case_count:
        raise DepthCandidateRegistrationError("Benchmark report does not meet the required validated case count.")
    metrics = report.get("metrics")
    if not isinstance(metrics, dict) or not REQUIRED_METRICS <= set(metrics):
        raise DepthCandidateRegistrationError("Benchmark report is missing required geometry metrics.")
    if not all(_finite_number(metrics[name]) for name in REQUIRED_METRICS):
        raise DepthCandidateRegistrationError("Benchmark report contains non-finite geometry metrics.")
    if not _metrics_meet_thresholds(metrics, thresholds):
        raise DepthCandidateRegistrationError("Benchmark metrics do not meet the pre-registered research thresholds.")

    output_manifest.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "model_id": identifier,
        "version": model_version,
        "validation_status": "local_evidence_candidate",
        "device_profiles": profiles,
        "validated_calibration_profiles": calibration_profiles,
        "model_provenance": provenance,
        "model_path": model_path.relative_to(root).as_posix(),
        "checkpoint_sha256": _sha256_file(model_path),
        "geometry_benchmark_report": report_path.relative_to(root).as_posix(),
        "geometry_benchmark_report_sha256": _sha256_file(report_path),
        "minimum_validation_case_count": minimum_validation_case_count,
        "research_acceptance_thresholds": thresholds,
        "runtime_output_contract": output_contract,
        "metrics": {name: float(metrics[name]) for name in sorted(REQUIRED_METRICS)},
        "registered_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "clinical_scope": "research_candidate_only_no_patient_mesh_or_measurement",
        "notice": "该清单仅登记本地证据候选，不代表独立几何验证；不开启患者网格、毫米测量或诊断结论。",
    }
    output_manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def _read_json_object(path: Path, field: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DepthCandidateRegistrationError(f"{field} is unreadable.") from exc
    if not isinstance(value, dict):
        raise DepthCandidateRegistrationError(f"{field} must be a JSON object.")
    return value


def _existing_file_inside(path: Path, root: Path, field: str) -> Path:
    resolved = path.expanduser().resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise DepthCandidateRegistrationError(f"{field} must be staged inside the manifest folder.") from exc
    if not resolved.is_file():
        raise DepthCandidateRegistrationError(f"{field} does not exist or is not a file.")
    return resolved


def _required_text(value: object, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise DepthCandidateRegistrationError(f"{field} is required.")
    return text


def _finite_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _validated_thresholds(value: dict[str, Any]) -> dict[str, float]:
    if not isinstance(value, dict) or not REQUIRED_THRESHOLD_FIELDS <= set(value):
        raise DepthCandidateRegistrationError("Pre-registered research thresholds are incomplete.")
    if not all(_finite_number(value[name]) for name in REQUIRED_THRESHOLD_FIELDS):
        raise DepthCandidateRegistrationError("Pre-registered research thresholds must be finite numbers.")
    thresholds = {name: float(value[name]) for name in REQUIRED_THRESHOLD_FIELDS}
    if any(thresholds[name] < 0.0 for name in REQUIRED_THRESHOLD_FIELDS - {"min_valid_reconstruction_rate"}):
        raise DepthCandidateRegistrationError("Maximum error thresholds cannot be negative.")
    if not 0.05 <= thresholds["min_valid_reconstruction_rate"] <= 1.0:
        raise DepthCandidateRegistrationError("min_valid_reconstruction_rate must be between 0.05 and 1.0.")
    return thresholds


def _validated_runtime_output_contract(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DepthCandidateRegistrationError("runtime_output_contract must be an object.")
    depth_unit = str(value.get("depth_unit") or "").strip()
    conventions = value.get("pose_conventions")
    scope = str(value.get("scope") or "").strip()
    minimum_depth_mm = value.get("minimum_depth_mm")
    maximum_depth_mm = value.get("maximum_depth_mm")
    minimum_valid_depth_ratio = value.get("minimum_valid_depth_ratio")
    max_adjacent_median_depth_ratio = value.get("max_adjacent_median_depth_ratio")
    allowed = {"c2w_meters_column", "c2w_millimeters_row"}
    if depth_unit != "mm" or not isinstance(conventions, list) or not conventions or any(item not in allowed for item in conventions):
        raise DepthCandidateRegistrationError("runtime_output_contract must declare millimetres and supported pose conventions.")
    if scope != "research_candidate_only_no_patient_mesh":
        raise DepthCandidateRegistrationError("runtime_output_contract scope must remain research-only.")
    if (
        not _finite_number(minimum_depth_mm)
        or not _finite_number(maximum_depth_mm)
        or not _finite_number(minimum_valid_depth_ratio)
        or not _finite_number(max_adjacent_median_depth_ratio)
        or not 1.0 <= float(minimum_depth_mm) <= 100.0
        or not float(minimum_depth_mm) < float(maximum_depth_mm) <= 500.0
        or not 0.10 <= float(minimum_valid_depth_ratio) <= 0.90
        or not 1.10 <= float(max_adjacent_median_depth_ratio) <= 5.0
    ):
        raise DepthCandidateRegistrationError("runtime_output_contract must declare validated depth range, coverage, and adjacent-frame scale bounds.")
    return {
        "depth_unit": depth_unit,
        "pose_conventions": sorted(set(conventions)),
        "scope": scope,
        "minimum_depth_mm": float(minimum_depth_mm),
        "maximum_depth_mm": float(maximum_depth_mm),
        "minimum_valid_depth_ratio": float(minimum_valid_depth_ratio),
        "max_adjacent_median_depth_ratio": float(max_adjacent_median_depth_ratio),
    }


def _validated_calibration_profiles(value: dict[str, str]) -> dict[str, str]:
    if not isinstance(value, dict) or not value:
        raise DepthCandidateRegistrationError("validated_calibration_profiles must map each profile ID to an immutable SHA-256.")
    normalized: dict[str, str] = {}
    for profile_id, profile_hash in value.items():
        identifier = _required_text(profile_id, "validated_calibration_profile")
        checksum = str(profile_hash or "").strip().lower()
        if len(checksum) != 64 or any(character not in "0123456789abcdef" for character in checksum):
            raise DepthCandidateRegistrationError("Every validated calibration profile must contain a SHA-256.")
        normalized[identifier] = checksum
    return dict(sorted(normalized.items()))


def _validated_model_provenance(value: dict[str, Any]) -> dict[str, Any]:
    from .depth_model_registry import _model_provenance

    normalized = _model_provenance(value)
    if normalized is None:
        raise DepthCandidateRegistrationError("model_provenance must declare an HTTPS source, explicit code/weight licenses, and a reviewed runtime environment.")
    return normalized


def _metrics_meet_thresholds(metrics: dict[str, Any], thresholds: dict[str, float]) -> bool:
    return bool(
        float(metrics["depth_error_mm"]) <= thresholds["max_depth_error_mm"]
        and float(metrics["trajectory_drift"]) <= thresholds["max_trajectory_drift"]
        and float(metrics["point_surface_distance_mm"]) <= thresholds["max_point_surface_distance_mm"]
        and float(metrics["valid_reconstruction_rate"]) >= thresholds["min_valid_reconstruction_rate"]
    )


def _sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _main() -> int:
    parser = argparse.ArgumentParser(description="Register a benchmark-validated endoscopy depth/pose research candidate.")
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--benchmark-report", type=Path, required=True)
    parser.add_argument("--output-manifest", type=Path, required=True)
    parser.add_argument("--device-profile", action="append", default=[])
    parser.add_argument("--validated-calibration-profiles-json", type=Path, required=True)
    parser.add_argument("--model-provenance-json", type=Path, required=True)
    parser.add_argument("--minimum-cases", type=int, required=True)
    parser.add_argument("--thresholds-json", type=Path, required=True)
    parser.add_argument("--runtime-output-contract-json", type=Path, required=True)
    args = parser.parse_args()
    thresholds = _read_json_object(args.thresholds_json, "thresholds_json")
    runtime_output_contract = _read_json_object(args.runtime_output_contract_json, "runtime_output_contract_json")
    validated_calibration_profiles = _read_json_object(args.validated_calibration_profiles_json, "validated_calibration_profiles_json")
    model_provenance = _read_json_object(args.model_provenance_json, "model_provenance_json")
    try:
        result = register_research_candidate(
            candidate_id=args.candidate_id,
            version=args.version,
            checkpoint=args.checkpoint,
            benchmark_report=args.benchmark_report,
            output_manifest=args.output_manifest,
            device_profiles=args.device_profile,
            validated_calibration_profiles=validated_calibration_profiles,
            model_provenance=model_provenance,
            minimum_validation_case_count=args.minimum_cases,
            research_acceptance_thresholds=thresholds,
            runtime_output_contract=runtime_output_contract,
        )
    except DepthCandidateRegistrationError as exc:
        parser.error(str(exc))
    print(json.dumps({key: result[key] for key in ("model_id", "version", "validation_status", "clinical_scope")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
