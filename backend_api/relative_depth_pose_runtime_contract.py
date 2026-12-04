"""Validate scale-unknown endoscopy depth/pose outputs for research review.

Some monocular endoscopy models emit internally consistent depth and camera
poses without a device-validated physical scale.  Those outputs can support a
relative research visualization, but must never be upgraded to millimetres,
patient mesh fusion, lesion volume, or navigation.
"""

from __future__ import annotations

from hashlib import sha256
from typing import Any, Mapping, Sequence


class RelativeDepthPoseContractError(ValueError):
    """Raised when an uncalibrated candidate bundle is not self-consistent."""


_SUPPORTED_POSE_CONVENTION = "c2w_model_relative"
_MINIMUM_CONFIDENCE = 0.65
_MINIMUM_VALID_RATIO = 0.15
_MAX_ADJACENT_DEPTH_RATIO = 3.0


def normalize_relative_depth_pose_outputs(
    outputs: Sequence[Mapping[str, Any]],
    *,
    capability: Mapping[str, Any],
    frame_manifest: Mapping[str, Any],
    pose_convention: str,
    depth_unit: str,
) -> list[dict[str, Any]]:
    """Return only scale-unknown, source-bound research records.

    The caller must provide the frame manifest generated from the original
    video import.  The function compares exact RGB byte hashes so a model
    output cannot silently be paired with another video or a substituted
    screenshot.
    """
    if capability.get("state") != "research_candidate_local_evidence" or capability.get("mesh_enabled") is not False:
        raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_CANDIDATE_NOT_ADMITTED")
    contract = capability.get("relative_runtime_output_contract")
    if not isinstance(contract, Mapping) or (
        contract.get("depth_unit") != "model_relative"
        or contract.get("pose_conventions") != [_SUPPORTED_POSE_CONVENTION]
        or contract.get("scope") != "relative_geometry_research_only_no_mesh_or_measurement"
        or contract.get("allow_uncalibrated_video") is not True
    ):
        raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_MODEL_CONTRACT_MISMATCH")
    if pose_convention != _SUPPORTED_POSE_CONVENTION or depth_unit != "model_relative":
        raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_CONVENTION_INVALID")
    if not 24 <= len(outputs) <= 72:
        raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_SEQUENCE_LENGTH_INVALID")

    np = _numpy()
    expected = _frame_manifest_records(frame_manifest)
    normalized: list[dict[str, Any]] = []
    previous_median: float | None = None
    for position, raw in enumerate(outputs):
        color = np.asarray(raw.get("color_rgb"))
        depth = np.asarray(raw.get("depth_relative"), dtype=np.float64)
        confidence = np.asarray(raw.get("confidence"), dtype=np.float64)
        pose = np.asarray(raw.get("pose_c2w"), dtype=np.float64)
        frame_index = raw.get("source_frame_index")
        timestamp_ms = raw.get("source_timestamp_ms")
        if (
            color.ndim != 3
            or color.shape[2] != 3
            or color.dtype != np.uint8
            or depth.ndim != 2
            or confidence.shape != depth.shape
            or color.shape[:2] != depth.shape
            or not isinstance(frame_index, int)
            or not isinstance(timestamp_ms, int)
        ):
            raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_OUTPUT_SHAPE_INVALID")
        if pose.shape != (4, 4) or not np.isfinite(pose).all() or not _rigid_pose(pose, np):
            raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_INVALID")
        if not np.isfinite(depth).all() or not np.isfinite(confidence).all() or np.any(confidence < 0) or np.any(confidence > 1):
            raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_OUTPUT_INVALID")
        expected_record = expected.get(frame_index)
        actual_hash = sha256(color.tobytes()).hexdigest()
        if expected_record != (timestamp_ms, actual_hash):
            raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_RGB_HASH_MISMATCH")
        valid = (confidence >= _MINIMUM_CONFIDENCE) & (depth > 0)
        if float(np.mean(valid)) < _MINIMUM_VALID_RATIO:
            raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_COVERAGE_INSUFFICIENT")
        median = float(np.median(depth[valid]))
        if previous_median is not None:
            ratio = max(median, previous_median) / min(median, previous_median)
            if ratio > _MAX_ADJACENT_DEPTH_RATIO:
                raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_SCALE_DRIFT")
        previous_median = median
        normalized.append(
            {
                "color_rgb": color,
                "depth_relative": depth.astype(np.float32),
                "confidence": confidence.astype(np.float32),
                "pose_c2w": pose.astype(np.float64),
                "source_frame_index": frame_index,
                "source_timestamp_ms": timestamp_ms,
                "source_frame_sha256": actual_hash,
                "depth_unit": "model_relative",
                "pose_convention": _SUPPORTED_POSE_CONVENTION,
                "metric_scale_available": False,
                "clinical_scope": "relative_geometry_research_only_no_mesh_or_measurement",
            }
        )
    _strictly_ordered(normalized)
    return normalized


def _frame_manifest_records(manifest: Mapping[str, Any]) -> dict[int, tuple[int, str]]:
    preprocessing = manifest.get("preprocessing")
    records = manifest.get("frames")
    if (
        not isinstance(preprocessing, Mapping)
        or preprocessing.get("color_order") != "rgb"
        or preprocessing.get("undistorted") not in {True, False}
        or str(preprocessing.get("calibration_state") or "") not in {"uncalibrated", "resolution_mismatch", "profile_not_validated", "matched_validated"}
    ):
        raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_MANIFEST_INVALID")
    if not isinstance(records, list) or not 24 <= len(records) <= 72:
        raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_MANIFEST_INVALID")
    normalized: dict[int, tuple[int, str]] = {}
    for record in records:
        if not isinstance(record, Mapping):
            raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_MANIFEST_INVALID")
        index = record.get("source_frame_index")
        timestamp = record.get("source_timestamp_ms")
        frame_hash = str(record.get("frame_sha256") or "").lower()
        if not isinstance(index, int) or not isinstance(timestamp, int) or not _sha256(frame_hash) or index in normalized:
            raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_MANIFEST_INVALID")
        normalized[index] = (timestamp, frame_hash)
    return normalized


def _strictly_ordered(records: Sequence[Mapping[str, Any]]) -> None:
    indexes = [int(record["source_frame_index"]) for record in records]
    timestamps = [int(record["source_timestamp_ms"]) for record in records]
    if any(current <= previous for previous, current in zip(indexes, indexes[1:])) or any(current <= previous for previous, current in zip(timestamps, timestamps[1:])):
        raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_SEQUENCE_ORDER_INVALID")


def _rigid_pose(pose: Any, np: Any) -> bool:
    if not np.allclose(pose[3], np.asarray([0.0, 0.0, 0.0, 1.0]), atol=1e-5):
        return False
    rotation = pose[:3, :3]
    return bool(np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-4) and np.isclose(np.linalg.det(rotation), 1.0, atol=1e-4))


def _numpy() -> Any:
    try:
        import numpy as np
    except Exception as exc:  # pragma: no cover - environment failure
        raise RelativeDepthPoseContractError("RELATIVE_DEPTH_POSE_NUMPY_UNAVAILABLE") from exc
    return np


def _sha256(value: str) -> bool:
    return len(value) == 64 and all(character in "0123456789abcdef" for character in value)
