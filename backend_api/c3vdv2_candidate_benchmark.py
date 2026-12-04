"""Evaluate depth/pose candidate outputs against verified C3VD truth.

The evaluator is deliberately model-agnostic: a future network writes one
``.npz`` per frame with ``depth_mm`` and ``pose_c2w``. This module evaluates
that output only against a checksum-verified public phantom dataset. It does
not run a model, load patient input, or enable mesh generation.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .geometry_truth_registry import GeometryTruthRegistryError, resolve_geometry_truth_bundle
from .c3vdv2_truth_projection import (
    C3VDv2TruthProjectionError,
    generate_omnidirectional_ray_map,
    project_registered_truth_frame,
)


# A dense-reconstruction candidate has to explain which pixels it trusts.  An
# unmasked depth map cannot be admitted because reflections and occlusions are
# common in endoscopy and would otherwise silently contaminate the benchmark.
REQUIRED_OUTPUT_KEYS = {"depth_mm", "pose_c2w", "confidence", "valid_mask"}
REQUIRED_METRICS = (
    "depth_error_mm",
    "trajectory_drift",
    "point_surface_distance_mm",
    "valid_reconstruction_rate",
)


class C3VDv2CandidateBenchmarkError(ValueError):
    """Raised when a candidate package is incomplete or unsafe to evaluate."""


def evaluate_c3vdv2_candidate_manifest(source: Path, *, truth_registry_path: Path | None = None) -> dict[str, Any]:
    """Evaluate an offline depth/pose candidate manifest and return JSON-safe metrics."""
    try:
        manifest = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise C3VDv2CandidateBenchmarkError("Candidate benchmark manifest is unreadable.") from exc
    if not isinstance(manifest, dict):
        raise C3VDv2CandidateBenchmarkError("Candidate benchmark manifest must be a JSON object.")
    truth_bundle_id = _required_text(manifest.get("truth_bundle_id"), "truth_bundle_id")
    try:
        truth_bundle = resolve_geometry_truth_bundle(truth_bundle_id, truth_registry_path)
    except GeometryTruthRegistryError as exc:
        raise C3VDv2CandidateBenchmarkError(str(exc)) from exc
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise C3VDv2CandidateBenchmarkError("Candidate benchmark manifest must contain at least one case.")
    minimum_valid_ratio = _bounded_float(manifest.get("minimum_valid_ratio", 0.65), "minimum_valid_ratio", 0.05, 1.0)
    root = source.parent.resolve()
    case_reports = []
    for raw_case in cases:
        if not isinstance(raw_case, dict):
            raise C3VDv2CandidateBenchmarkError("Each candidate benchmark case must be an object.")
        case_reports.append(
            _evaluate_case(
                raw_case,
                root=root,
                archive=truth_bundle.archive,
                intrinsics=truth_bundle.intrinsics,
                expected_archive_md5=truth_bundle.archive_md5,
                expected_intrinsics_sha256=truth_bundle.intrinsics_sha256,
                stride=truth_bundle.stride,
                allowed_frame_indices=truth_bundle.allowed_frame_indices,
                minimum_valid_ratio=minimum_valid_ratio,
            )
        )
    temporal_drift, temporal_window_valid = _evaluate_temporal_drift(case_reports, truth_bundle.stride)
    for case in case_reports:
        case["metrics"]["trajectory_drift"] = temporal_drift
        case["complete"] = temporal_window_valid and all(value is not None for value in case["metrics"].values())
    metrics = {
        name: _mean_or_none([case["metrics"].get(name) for case in case_reports])
        for name in REQUIRED_METRICS
    }
    metrics["trajectory_drift"] = temporal_drift
    valid_case_count = sum(1 for case in case_reports if case["complete"])
    for case in case_reports:
        case.pop("_candidate_origin", None)
        case.pop("_truth_origin", None)
    return {
        "dataset_id": truth_bundle.dataset_id,
        "truth_bundle_id": truth_bundle.bundle_id,
        "truth_source_url": truth_bundle.source_url,
        "candidate_id": _required_text(manifest.get("candidate_id"), "candidate_id"),
        "case_count": len(case_reports),
        "valid_case_count": valid_case_count,
        "metrics": metrics,
        "status": "research_evidence_ready"
        if temporal_window_valid and valid_case_count >= 3 and all(metrics[name] is not None for name in REQUIRED_METRICS)
        else "insufficient_ground_truth_or_candidate_output",
        "temporal_window_valid": temporal_window_valid,
        "cases": case_reports,
        "clinical_scope": "research_benchmark_only_not_for_patient_claims",
        "notice": (
            "Candidate depth/pose outputs were compared only with verified public phantom truth. "
            "This report does not enable a patient mesh, measurement, or diagnosis."
        ),
    }


def _evaluate_case(
    case: dict[str, Any],
    *,
    root: Path,
    archive: Path,
    intrinsics: Path,
    expected_archive_md5: str,
    expected_intrinsics_sha256: str,
    stride: int,
    minimum_valid_ratio: float,
    allowed_frame_indices: frozenset[int],
) -> dict[str, Any]:
    case_id = _required_text(case.get("case_id"), "case_id")
    frame_index = _bounded_int(case.get("frame_index"), "frame_index", 0, 100000)
    if frame_index not in allowed_frame_indices:
        raise C3VDv2CandidateBenchmarkError(f"{case_id}: frame_index is not part of the registered truth bundle.")
    prediction_file = _relative_existing_file(root, case.get("prediction_npz"), "prediction_npz")
    try:
        import numpy as np
    except ImportError as exc:
        raise C3VDv2CandidateBenchmarkError("NumPy is required for candidate evaluation.") from exc
    try:
        with np.load(prediction_file, allow_pickle=False) as prediction:
            missing = REQUIRED_OUTPUT_KEYS - set(prediction.files)
            if missing:
                raise C3VDv2CandidateBenchmarkError(f"{case_id}: missing candidate keys: {', '.join(sorted(missing))}.")
            depth_mm = np.asarray(prediction["depth_mm"], dtype=np.float64)
            pose = np.asarray(prediction["pose_c2w"], dtype=np.float64)
            confidence = np.asarray(prediction["confidence"], dtype=np.float64)
            raw_valid_mask = np.asarray(prediction["valid_mask"])
    except C3VDv2CandidateBenchmarkError:
        raise
    except (OSError, ValueError) as exc:
        raise C3VDv2CandidateBenchmarkError(f"{case_id}: candidate NPZ is invalid.") from exc
    if depth_mm.ndim != 2 or pose.shape != (4, 4) or not np.isfinite(pose).all():
        raise C3VDv2CandidateBenchmarkError(f"{case_id}: candidate depth or pose has an invalid shape.")
    if not _is_c3vdv2_row_vector_camera_to_world(pose, np):
        raise C3VDv2CandidateBenchmarkError(
            f"{case_id}: pose_c2w must be a finite rigid 4x4 camera-to-world transform "
            "using the C3VDv2 row-vector convention."
        )
    if confidence.shape != depth_mm.shape:
        raise C3VDv2CandidateBenchmarkError(f"{case_id}: confidence shape does not match depth.")
    if raw_valid_mask.dtype != np.bool_ or raw_valid_mask.shape != depth_mm.shape:
        raise C3VDv2CandidateBenchmarkError(f"{case_id}: valid_mask shape does not match depth.")
    valid_mask = raw_valid_mask
    if not np.isfinite(confidence).all() or np.any(confidence < 0.0) or np.any(confidence > 1.0):
        raise C3VDv2CandidateBenchmarkError(f"{case_id}: confidence must contain finite probabilities from 0 to 1.")
    try:
        truth = project_registered_truth_frame(
            archive,
            intrinsics,
            frame_index,
            expected_archive_md5=expected_archive_md5,
            expected_intrinsics_sha256=expected_intrinsics_sha256,
            stride=stride,
        )
    except C3VDv2TruthProjectionError as exc:
        raise C3VDv2CandidateBenchmarkError(f"{case_id}: {exc}") from exc
    pixels = truth.source_pixels_xy
    if not len(pixels) or pixels[:, 1].max() >= depth_mm.shape[0] or pixels[:, 0].max() >= depth_mm.shape[1]:
        raise C3VDv2CandidateBenchmarkError(f"{case_id}: candidate depth shape does not cover truth pixels.")
    predicted_depth = depth_mm[pixels[:, 1], pixels[:, 0]]
    usable = np.isfinite(predicted_depth) & (predicted_depth > 0.0)
    confidence_values = confidence[pixels[:, 1], pixels[:, 0]]
    usable &= confidence_values >= 0.5
    usable &= valid_mask[pixels[:, 1], pixels[:, 0]]
    valid_ratio = float(usable.mean())
    truth_depth = truth.points_camera_mm[:, 2]
    depth_error = float(np.mean(np.abs(predicted_depth[usable] - truth_depth[usable]))) if np.any(usable) else None
    point_surface_error = None
    if np.any(usable):
        # Candidate depth is converted with the same verified ray model, then
        # compared to the matched public truth point for each sampled pixel.
        ray_parameters = _load_intrinsics_for_rays(intrinsics, expected_intrinsics_sha256)
        rays = generate_omnidirectional_ray_map(ray_parameters, np)
        candidate_rays = rays[pixels[usable, 1], pixels[usable, 0]]
        candidate_camera = np.column_stack(
            [
                predicted_depth[usable] * candidate_rays[:, 0] / candidate_rays[:, 2],
                predicted_depth[usable] * candidate_rays[:, 1] / candidate_rays[:, 2],
                predicted_depth[usable],
            ]
        )
        candidate_world = (np.column_stack([candidate_camera, np.ones((candidate_camera.shape[0], 1))]) @ pose)[:, :3]
        point_surface_error = float(np.mean(np.linalg.norm(candidate_world - truth.points_world_mm[usable], axis=1)))
    truth_pose = _truth_pose(archive, frame_index, np)
    candidate_origin = (np.asarray([0.0, 0.0, 0.0, 1.0]) @ pose)[:3]
    truth_origin = (np.asarray([0.0, 0.0, 0.0, 1.0]) @ truth_pose)[:3]
    reconstruction_rate = 1.0 if valid_ratio >= minimum_valid_ratio and point_surface_error is not None else 0.0
    metrics = {
        "depth_error_mm": depth_error,
        "trajectory_drift": None,
        "point_surface_distance_mm": point_surface_error,
        "valid_reconstruction_rate": reconstruction_rate,
    }
    return {
        "case_id": case_id,
        "frame_index": frame_index,
        "prediction_file": prediction_file.name,
        "sampled_truth_points": int(len(pixels)),
        "candidate_valid_ratio": round(valid_ratio, 6),
        "metrics": metrics,
        "complete": all(value is not None for value in metrics.values()),
        "_candidate_origin": [float(value) for value in candidate_origin],
        "_truth_origin": [float(value) for value in truth_origin],
    }


def _evaluate_temporal_drift(cases: list[dict[str, Any]], stride: int) -> tuple[float | None, bool]:
    """Compute relative consecutive-motion error from a fixed continuous window.

    A single pose can look plausible while having no usable motion estimate, so
    this metric deliberately requires at least three registered frames.  The
    candidate cannot choose a sparse or non-contiguous window after seeing its
    results.
    """
    ordered = sorted(cases, key=lambda value: int(value["frame_index"]))
    if len(ordered) < 3 or len({int(value["frame_index"]) for value in ordered}) != len(ordered):
        return None, False
    allowed_gap = max(1, stride * 2)
    if any(int(current["frame_index"]) - int(previous["frame_index"]) > allowed_gap for previous, current in zip(ordered, ordered[1:])):
        return None, False
    deltas = []
    for previous, current in zip(ordered, ordered[1:]):
        candidate_delta = [current["_candidate_origin"][index] - previous["_candidate_origin"][index] for index in range(3)]
        truth_delta = [current["_truth_origin"][index] - previous["_truth_origin"][index] for index in range(3)]
        deltas.append(math.sqrt(sum((candidate_delta[index] - truth_delta[index]) ** 2 for index in range(3))))
    return float(sum(deltas) / len(deltas)), True


def _truth_pose(archive: Path, frame_index: int, np: Any) -> Any:
    """Read the registered public truth camera-to-world pose for comparison."""
    from .c3vdv2_study_bundle import _read_pose_rows
    from zipfile import ZipFile

    with ZipFile(archive) as bundle:
        poses = _read_pose_rows(bundle)
    return np.asarray(poses[frame_index], dtype=np.float64).reshape((4, 4))


def _is_c3vdv2_row_vector_camera_to_world(pose: Any, np: Any) -> bool:
    """Accept an SE(3) pose in C3VDv2's official row-vector convention.

    C3VDv2 maps ``[x, y, z, 1] @ pose`` to world coordinates, so translation
    belongs to the *last row*. A column-vector validation here would silently
    reject every real translated camera pose.
    """
    if not np.allclose(pose[:3, 3], np.asarray([0.0, 0.0, 0.0]), atol=1e-5):
        return False
    rotation = pose[:3, :3]
    return bool(
        np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-4)
        and np.isclose(np.linalg.det(rotation), 1.0, atol=1e-4)
    )


def _load_intrinsics_for_rays(source: Path, expected_sha256: str) -> dict[str, float]:
    from .c3vdv2_camera_calibration import inspect_camera_intrinsics

    return inspect_camera_intrinsics(source, expected_sha256=expected_sha256).parameters


def _mean_or_none(values: list[Any]) -> float | None:
    valid = [float(value) for value in values if isinstance(value, (float, int)) and math.isfinite(float(value))]
    return float(sum(valid) / len(valid)) if valid else None


def _relative_existing_file(root: Path, value: Any, field: str) -> Path:
    text = _required_text(value, field)
    candidate = (root / text).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise C3VDv2CandidateBenchmarkError(f"{field} must reference an existing file below the manifest directory.")
    return candidate


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise C3VDv2CandidateBenchmarkError(f"{field} must be a non-empty string.")
    return value.strip()


def _bounded_int(value: Any, field: str, minimum: int, maximum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise C3VDv2CandidateBenchmarkError(f"{field} must be an integer from {minimum} to {maximum}.")
    return value


def _bounded_float(value: Any, field: str, minimum: float, maximum: float) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)) or not minimum <= float(value) <= maximum:
        raise C3VDv2CandidateBenchmarkError(f"{field} must be a number from {minimum} to {maximum}.")
    return float(value)
