"""Normalize verified research depth/pose outputs without enabling patient meshes.

Candidate projects frequently use different camera-pose conventions. C3VDv2,
for example, stores a row-vector, millimetre camera-to-world matrix, whereas
the local TSDF primitive accepts a column-vector, metre camera-to-world matrix.
This module makes that conversion explicit, hashes the exact RGB input again,
and refuses every ambiguous convention. It is a research-output boundary; it
neither loads a checkpoint nor creates a mesh.
"""

from __future__ import annotations

from hashlib import sha256
from typing import Any, Mapping, Sequence


class DepthPoseRuntimeContractError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


SUPPORTED_POSE_CONVENTIONS = frozenset({"c2w_meters_column", "c2w_millimeters_row"})


def normalize_research_depth_pose_outputs(
    outputs: Sequence[Mapping[str, Any]],
    *,
    capability: Mapping[str, Any],
    calibration: Mapping[str, Any],
    frame_manifest: Mapping[str, Any],
    pose_convention: str,
    depth_unit: str,
) -> list[dict[str, Any]]:
    """Return TSDF-shaped records for offline research validation only.

    The returned records deliberately retain ``research_candidate_only``. The
    dense fusion service separately requires a device/case approval context,
    so calling this function can never turn a candidate checkpoint into a
    patient mesh.
    """
    try:
        import numpy as np
    except Exception as exc:
        raise DepthPoseRuntimeContractError("DEPTH_POSE_RUNTIME_NOT_READY", "NumPy is required to validate depth/pose outputs.") from exc
    if capability.get("state") != "research_candidate_local_evidence" or capability.get("mesh_enabled") is not False:
        raise DepthPoseRuntimeContractError("DEPTH_POSE_CANDIDATE_NOT_ADMITTED", "Only an admitted research candidate may enter this output contract.")
    if pose_convention not in SUPPORTED_POSE_CONVENTIONS or depth_unit != "mm":
        raise DepthPoseRuntimeContractError("DEPTH_POSE_CONVENTION_UNSUPPORTED", "Depth must be millimetres and pose convention must be explicitly supported.")
    output_contract = _verify_model_output_contract(capability, pose_convention, depth_unit)
    profile_id = _validated_profile(calibration, capability)
    expected = _verified_manifest(frame_manifest, calibration)
    if not 24 <= len(outputs) <= 72:
        raise DepthPoseRuntimeContractError("DEPTH_POSE_SEQUENCE_LENGTH_INVALID", "Research validation requires one ordered window of 24 to 72 frames.")

    normalized: list[dict[str, Any]] = []
    previous_index = -1
    previous_timestamp = -1
    previous_depth_median: float | None = None
    for position, output in enumerate(outputs, start=1):
        index = output.get("source_frame_index")
        timestamp = output.get("source_timestamp_ms")
        expected_record = expected.get(index) if isinstance(index, int) else None
        if expected_record is None or expected_record[0] != timestamp:
            raise DepthPoseRuntimeContractError("DEPTH_POSE_FRAME_NOT_AUTHORIZED", f"Output frame {position} is not in the verified source manifest.")
        if index <= previous_index or not isinstance(timestamp, int) or timestamp <= previous_timestamp:
            raise DepthPoseRuntimeContractError("DEPTH_POSE_SEQUENCE_INVALID", "Candidate outputs must preserve the ordered source-frame sequence.")
        color = np.asarray(output.get("color_rgb"))
        depth = np.asarray(output.get("depth_mm"), dtype=np.float64)
        confidence = np.asarray(output.get("confidence"), dtype=np.float64)
        pose = np.asarray(output.get("pose_c2w"), dtype=np.float64)
        if color.ndim != 3 or color.shape[2] != 3 or color.dtype != np.uint8 or color.shape[0] < 160 or color.shape[1] < 160:
            raise DepthPoseRuntimeContractError("DEPTH_POSE_OUTPUT_SHAPE_INVALID", "Candidate output is missing a usable RGB source frame.")
        if sha256(color.tobytes()).hexdigest() != expected_record[1]:
            raise DepthPoseRuntimeContractError("DEPTH_POSE_RGB_HASH_MISMATCH", "Candidate RGB pixels differ from the signed preprocessed source frame.")
        if depth.shape != color.shape[:2] or confidence.shape != depth.shape:
            raise DepthPoseRuntimeContractError("DEPTH_POSE_OUTPUT_SHAPE_INVALID", "Depth and confidence must match the exact RGB frame geometry.")
        if not np.isfinite(depth).all() or not np.isfinite(confidence).all() or np.any(confidence < 0.0) or np.any(confidence > 1.0):
            raise DepthPoseRuntimeContractError("DEPTH_POSE_OUTPUT_INVALID", "Depth or confidence contains an invalid value.")
        valid_depth = (
            (confidence >= 0.65)
            & (depth >= output_contract["minimum_depth_mm"])
            & (depth <= output_contract["maximum_depth_mm"])
        )
        if float(np.mean(valid_depth)) < output_contract["minimum_valid_depth_ratio"]:
            raise DepthPoseRuntimeContractError("DEPTH_POSE_DEPTH_COVERAGE_INSUFFICIENT", "Candidate depth does not meet the registered valid-coverage threshold.")
        depth_median = float(np.median(depth[valid_depth]))
        if previous_depth_median is not None:
            depth_ratio = max(depth_median, previous_depth_median) / min(depth_median, previous_depth_median)
            if depth_ratio > output_contract["max_adjacent_median_depth_ratio"]:
                raise DepthPoseRuntimeContractError("DEPTH_POSE_SCALE_DRIFT", "Adjacent candidate depth maps exceed the registered scale-stability bound.")
        normalized_pose = _normalize_pose(pose, pose_convention, np)
        normalized.append({
            "color_rgb": color,
            "depth_mm": np.where(valid_depth, depth, 0.0),
            "confidence": confidence,
            "pose_c2w": normalized_pose,
            "source_frame_index": index,
            "source_timestamp_ms": timestamp,
            "source_video_sha256": str(frame_manifest["source_video_sha256"]),
            "frame_sha256": expected_record[1],
            "calibration_profile_id": profile_id,
            "undistorted": True,
            "depth_unit": "mm",
            "pose_convention": "c2w_meters",
            "clinical_scope": "research_candidate_only_no_patient_mesh",
        })
        previous_index, previous_timestamp, previous_depth_median = index, timestamp, depth_median
    return normalized


def _validated_profile(calibration: Mapping[str, Any], capability: Mapping[str, Any]) -> str:
    if calibration.get("state") != "matched_validated":
        raise DepthPoseRuntimeContractError("DEPTH_POSE_CALIBRATION_REQUIRED", "A matched, validated device calibration is required.")
    profile_id = str(calibration.get("profile_id") or "").strip()
    profile_hash = str(calibration.get("profile_sha256") or "").lower()
    supported_profiles = capability.get("validated_calibration_profiles")
    if not profile_id or len(profile_hash) != 64 or any(char not in "0123456789abcdef" for char in profile_hash):
        raise DepthPoseRuntimeContractError("DEPTH_POSE_CALIBRATION_REQUIRED", "Calibration identity or checksum is missing.")
    if not isinstance(supported_profiles, Mapping) or supported_profiles.get(profile_id) != profile_hash:
        raise DepthPoseRuntimeContractError("DEPTH_POSE_DEVICE_PROFILE_MISMATCH", "The candidate was not validated for this device calibration profile.")
    return profile_id


def _verify_model_output_contract(capability: Mapping[str, Any], pose_convention: str, depth_unit: str) -> dict[str, float | str | list[str]]:
    contract = capability.get("runtime_output_contract")
    if not isinstance(contract, Mapping):
        raise DepthPoseRuntimeContractError("DEPTH_POSE_MODEL_CONTRACT_MISSING", "The research candidate has no registered runtime output contract.")
    conventions = contract.get("pose_conventions")
    if (
        contract.get("depth_unit") != depth_unit
        or contract.get("scope") != "research_candidate_only_no_patient_mesh"
        or not isinstance(conventions, list)
        or pose_convention not in conventions
    ):
        raise DepthPoseRuntimeContractError("DEPTH_POSE_MODEL_CONTRACT_MISMATCH", "The requested runtime convention is not registered for this candidate version.")
    required = ("minimum_depth_mm", "maximum_depth_mm", "minimum_valid_depth_ratio", "max_adjacent_median_depth_ratio")
    if any(not isinstance(contract.get(key), (int, float)) or isinstance(contract.get(key), bool) for key in required):
        raise DepthPoseRuntimeContractError("DEPTH_POSE_MODEL_CONTRACT_MISMATCH", "The candidate has no valid depth range and scale-stability contract.")
    minimum_depth_mm = float(contract["minimum_depth_mm"])
    maximum_depth_mm = float(contract["maximum_depth_mm"])
    minimum_valid_depth_ratio = float(contract["minimum_valid_depth_ratio"])
    max_adjacent_median_depth_ratio = float(contract["max_adjacent_median_depth_ratio"])
    if (
        not 1.0 <= minimum_depth_mm <= 100.0
        or not minimum_depth_mm < maximum_depth_mm <= 500.0
        or not 0.10 <= minimum_valid_depth_ratio <= 0.90
        or not 1.10 <= max_adjacent_median_depth_ratio <= 5.0
    ):
        raise DepthPoseRuntimeContractError("DEPTH_POSE_MODEL_CONTRACT_MISMATCH", "The candidate depth range or stability bounds are invalid.")
    return {
        "minimum_depth_mm": minimum_depth_mm,
        "maximum_depth_mm": maximum_depth_mm,
        "minimum_valid_depth_ratio": minimum_valid_depth_ratio,
        "max_adjacent_median_depth_ratio": max_adjacent_median_depth_ratio,
    }


def _verified_manifest(manifest: Mapping[str, Any], calibration: Mapping[str, Any]) -> dict[int, tuple[int, str]]:
    video_hash = str(manifest.get("source_video_sha256") or "").lower()
    if len(video_hash) != 64 or any(char not in "0123456789abcdef" for char in video_hash):
        raise DepthPoseRuntimeContractError("DEPTH_POSE_MANIFEST_INVALID", "The source-video checksum is invalid.")
    preprocessing = manifest.get("preprocessing")
    if not isinstance(preprocessing, Mapping) or preprocessing.get("color_order") != "rgb" or preprocessing.get("undistorted") is not True:
        raise DepthPoseRuntimeContractError("DEPTH_POSE_MANIFEST_INVALID", "The frame manifest lacks calibrated RGB preprocessing evidence.")
    if preprocessing.get("calibration_profile_id") != calibration.get("profile_id") or preprocessing.get("calibration_profile_sha256") != calibration.get("profile_sha256"):
        raise DepthPoseRuntimeContractError("DEPTH_POSE_MANIFEST_INVALID", "The frame manifest calibration does not match this runtime calibration.")
    records = manifest.get("frames")
    if not isinstance(records, list) or not 24 <= len(records) <= 72:
        raise DepthPoseRuntimeContractError("DEPTH_POSE_MANIFEST_INVALID", "The frame manifest does not describe one valid continuous window.")
    result: dict[int, tuple[int, str]] = {}
    previous_index = -1
    previous_timestamp = -1
    for record in records:
        if not isinstance(record, Mapping):
            raise DepthPoseRuntimeContractError("DEPTH_POSE_MANIFEST_INVALID", "The frame manifest contains an invalid record.")
        index = record.get("source_frame_index")
        timestamp = record.get("source_timestamp_ms")
        frame_hash = str(record.get("frame_sha256") or "").lower()
        if (
            not isinstance(index, int)
            or not isinstance(timestamp, int)
            or index <= previous_index
            or timestamp <= previous_timestamp
            or index in result
            or len(frame_hash) != 64
            or any(char not in "0123456789abcdef" for char in frame_hash)
        ):
            raise DepthPoseRuntimeContractError("DEPTH_POSE_MANIFEST_INVALID", "The frame manifest lacks a valid source identity.")
        result[index] = (timestamp, frame_hash)
        previous_index = index
        previous_timestamp = timestamp
    return result


def _normalize_pose(pose: Any, convention: str, np: Any) -> Any:
    if pose.shape != (4, 4) or not np.isfinite(pose).all():
        raise DepthPoseRuntimeContractError("DEPTH_POSE_POSE_INVALID", "Camera pose must be a finite 4 by 4 matrix.")
    if convention == "c2w_meters_column":
        matrix = pose.astype(np.float64, copy=True)
        if not np.allclose(matrix[3], np.asarray([0.0, 0.0, 0.0, 1.0]), atol=1e-5):
            raise DepthPoseRuntimeContractError("DEPTH_POSE_POSE_INVALID", "Column-vector pose has an invalid homogeneous row.")
    else:
        if not np.allclose(pose[:3, 3], np.asarray([0.0, 0.0, 0.0]), atol=1e-5) or not np.isclose(pose[3, 3], 1.0, atol=1e-5):
            raise DepthPoseRuntimeContractError("DEPTH_POSE_POSE_INVALID", "Row-vector pose has an invalid homogeneous column.")
        matrix = pose.T.astype(np.float64, copy=True)
        matrix[:3, 3] /= 1000.0
    rotation = matrix[:3, :3]
    if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-4) or not np.isclose(np.linalg.det(rotation), 1.0, atol=1e-4):
        raise DepthPoseRuntimeContractError("DEPTH_POSE_POSE_INVALID", "Camera pose rotation is not rigid.")
    return matrix
