"""Fail-closed TSDF fusion for independently validated dense research outputs.

This module deliberately has no image-to-depth heuristic.  It accepts only a
sequence emitted by an admitted depth/pose runtime: calibrated RGB frames,
depth in millimetres, confidence, and camera-to-world poses.  It is a research
integration primitive, not a patient mesh switch.
"""

from __future__ import annotations

import importlib
import math
from hashlib import sha256
from typing import Any, Mapping, Sequence

from .dense_fusion_authorization import VerifiedDenseFusionContext


# This is a fail-closed sanity envelope for the future TSDF primitive. A real
# device/model admission must still register narrower validated bounds.
_MIN_DEPTH_MM = 5.0
_MAX_DEPTH_MM = 250.0
_MIN_VALID_DEPTH_COVERAGE = 0.15
_MAX_ADJACENT_DEPTH_MEDIAN_RATIO = 3.0


class DenseReconstructionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def fuse_verified_depth_sequence(
    frames: Sequence[Mapping[str, Any]],
    *,
    context: VerifiedDenseFusionContext,
    voxel_length_mm: float = 1.0,
    sdf_trunc_mm: float = 4.0,
) -> dict[str, Any]:
    """Reject patient mesh creation until an external trust service exists.

    Python objects and local JSON files are not a trustworthy authorization
    boundary for a patient-specific mesh.  Keeping this public API closed also
    prevents a manually constructed context from turning research data into a
    clinical-looking mesh.  The offline fusion primitive below is retained for
    isolated benchmark development only and has no application route.
    """
    del frames, context, voxel_length_mm, sdf_trunc_mm
    raise DenseReconstructionError(
        "DENSE_PATIENT_MESH_FUSION_DISABLED",
        "患者三维网格融合尚未开放：缺少独立签名的设备、病例和模型验证凭据。",
    )


def _fuse_offline_geometry_benchmark(
    frames: Sequence[Mapping[str, Any]],
    *,
    context: VerifiedDenseFusionContext,
    voxel_length_mm: float = 1.0,
    sdf_trunc_mm: float = 4.0,
) -> dict[str, Any]:
    """Offline algorithm primitive only; never expose through a patient route."""
    if not isinstance(context, VerifiedDenseFusionContext):
        raise DenseReconstructionError(
            "DENSE_AUTHORIZATION_REQUIRED",
            "稠密融合只能接收已由本地病例授权服务校验的上下文。",
        )
    capability = context.capability
    quality_gate = context.quality_gate
    camera_calibration = context.camera_calibration
    model_provenance = context.model_provenance
    if capability.get("state") != "device_case_approved" or capability.get("mesh_enabled") is not True:
        raise DenseReconstructionError(
            "DENSE_PATIENT_MESH_NOT_APPROVED",
            "当前深度/位姿模型尚未通过设备级和病例级网格批准，未生成患者网格。",
        )
    _verify_quality_gate(quality_gate)
    _verify_calibration(camera_calibration)
    _verify_model_provenance(capability, model_provenance)
    if not 24 <= len(frames) <= 72:
        raise DenseReconstructionError("DENSE_SEQUENCE_LENGTH_INVALID", "稠密融合仅接受 24 至 72 帧连续、已验证的深度与位姿输出。")
    if not (math.isfinite(voxel_length_mm) and math.isfinite(sdf_trunc_mm) and 0.1 <= voxel_length_mm <= 5 and sdf_trunc_mm >= voxel_length_mm * 2):
        raise DenseReconstructionError("DENSE_FUSION_PARAMETERS_INVALID", "TSDF 体素或截断距离参数无效。")
    try:
        np = importlib.import_module("numpy")
    except Exception as exc:
        raise DenseReconstructionError("DENSE_RUNTIME_NOT_READY", "本机缺少稠密融合所需数值运行时，未生成网格。") from exc

    matrix = _camera_matrix(camera_calibration, np)
    expected_frames = _frame_manifest(context.frame_manifest, quality_gate)
    verified_frames = [_verified_frame(frame, np, quality_gate, camera_calibration, expected_frames) for frame in frames]
    _verify_sequence_coverage(verified_frames)
    try:
        o3d = importlib.import_module("open3d")
    except Exception as exc:
        raise DenseReconstructionError("DENSE_RUNTIME_NOT_READY", "本机未安装 Open3D 稠密融合运行时，未生成网格。") from exc
    volume = o3d.pipelines.integration.ScalableTSDFVolume(
        voxel_length=voxel_length_mm / 1000.0,
        sdf_trunc=sdf_trunc_mm / 1000.0,
        color_type=o3d.pipelines.integration.TSDFVolumeColorType.RGB8,
    )
    source_frames: list[dict[str, int]] = []
    for index, frame in enumerate(verified_frames):
        color, depth_m, pose, timestamp_ms, frame_index, frame_hash = frame
        if color.shape[:2] != depth_m.shape:
            raise DenseReconstructionError("DENSE_OUTPUT_SHAPE_INVALID", f"第 {index + 1} 帧的颜色和深度尺寸不一致。")
        intrinsic = o3d.camera.PinholeCameraIntrinsic(color.shape[1], color.shape[0], matrix[0, 0], matrix[1, 1], matrix[0, 2], matrix[1, 2])
        rgbd = o3d.geometry.RGBDImage.create_from_color_and_depth(
            o3d.geometry.Image(color),
            o3d.geometry.Image(depth_m.astype(np.float32)),
            depth_scale=1.0,
            depth_trunc=0.25,
            convert_rgb_to_intensity=False,
        )
        # Open3D expects world-to-camera; admitted runtimes emit c2w and the
        # inversion is explicit so conventions cannot silently drift.
        volume.integrate(rgbd, intrinsic, np.linalg.inv(pose))
        source_frames.append({"source_frame_index": frame_index, "source_timestamp_ms": timestamp_ms, "frame_sha256": frame_hash})
    mesh = volume.extract_triangle_mesh()
    mesh.remove_duplicated_vertices()
    mesh.remove_degenerate_triangles()
    vertices = len(mesh.vertices)
    triangles = len(mesh.triangles)
    if vertices < 64 or triangles < 64:
        raise DenseReconstructionError("DENSE_MESH_INSUFFICIENT", "已验证深度序列未形成足够可信的 TSDF 表面，未输出网格。")
    return {
        "state": "approved_mesh_ready",
        "mesh": mesh,
        "vertex_count": vertices,
        "triangle_count": triangles,
        "source_frames": source_frames,
        "metric_scale_available": True,
        "fusion_provenance": {
            "source_video_sha256": str(quality_gate["source_video_sha256"]),
            "quality_report_sha256": str(quality_gate["report_sha256"]),
            "calibration_profile_id": str(camera_calibration["profile_id"]),
            "calibration_profile_sha256": str(camera_calibration["profile_sha256"]),
            "model_id": str(model_provenance["model_id"]),
            "model_version": str(model_provenance["version"]),
            "checkpoint_sha256": str(model_provenance["checkpoint_sha256"]),
            "depth_unit": "mm",
            "pose_convention": "c2w_meters",
            "voxel_length_mm": voxel_length_mm,
            "sdf_trunc_mm": sdf_trunc_mm,
            "dense_authorization_id": context.authorization_id,
            "frame_manifest_sha256": context.frame_manifest_sha256,
        },
        "notice": "该网格仅供医生复核；不作为独立诊断结论，病灶体积和手术定位仍须在对应设备批准范围内使用。",
    }


def _camera_matrix(calibration: Mapping[str, Any], np: Any) -> Any:
    values = calibration.get("camera_matrix")
    if not isinstance(values, list) or len(values) != 9:
        raise DenseReconstructionError("DENSE_CALIBRATION_INVALID", "设备标定缺少相机内参矩阵。")
    matrix = np.asarray(values, dtype=np.float64).reshape((3, 3))
    if not np.isfinite(matrix).all() or matrix[0, 0] <= 0 or matrix[1, 1] <= 0:
        raise DenseReconstructionError("DENSE_CALIBRATION_INVALID", "设备标定相机内参无效。")
    return matrix


def _verify_quality_gate(quality: Mapping[str, Any]) -> None:
    if quality.get("state") != "relative_map_candidate":
        raise DenseReconstructionError("DENSE_QUALITY_INSUFFICIENT", "视频质量未达到稠密研究融合要求。")
    required = ("source_video_sha256", "report_sha256", "window_start_ms", "window_end_ms", "checked_frames")
    if not all(quality.get(key) is not None for key in required):
        raise DenseReconstructionError("DENSE_QUALITY_EVIDENCE_MISSING", "稠密融合缺少已签名质量报告、视频来源或连续窗口证据。")
    if not _sha256(quality["source_video_sha256"]) or not _sha256(quality["report_sha256"]):
        raise DenseReconstructionError("DENSE_QUALITY_EVIDENCE_INVALID", "质量报告来源或完整性哈希无效。")
    if not isinstance(quality["checked_frames"], int) or quality["checked_frames"] < 24 or not isinstance(quality["window_start_ms"], int) or not isinstance(quality["window_end_ms"], int) or quality["window_end_ms"] <= quality["window_start_ms"]:
        raise DenseReconstructionError("DENSE_QUALITY_EVIDENCE_INVALID", "质量报告不包含足够连续视频窗口。")


def _verify_calibration(calibration: Mapping[str, Any]) -> None:
    if calibration.get("state") != "matched_validated":
        raise DenseReconstructionError("DENSE_CALIBRATION_REQUIRED", "稠密研究融合必须使用精确匹配且已验证的设备标定。")
    if not isinstance(calibration.get("profile_id"), str) or not _sha256(calibration.get("profile_sha256")):
        raise DenseReconstructionError("DENSE_CALIBRATION_EVIDENCE_MISSING", "稠密融合缺少已验证标定档案与完整性哈希。")
    distortion = calibration.get("distortion_coefficients")
    if not isinstance(distortion, list) or not 4 <= len(distortion) <= 14:
        raise DenseReconstructionError("DENSE_CALIBRATION_INVALID", "设备标定缺少有效畸变参数，未进行融合。")


def _verify_model_provenance(capability: Mapping[str, Any], provenance: Mapping[str, Any]) -> None:
    required = ("model_id", "version", "checkpoint_sha256")
    if not all(isinstance(provenance.get(key), str) and str(provenance[key]).strip() for key in required):
        raise DenseReconstructionError("DENSE_MODEL_PROVENANCE_MISSING", "稠密输出缺少模型标识、版本或权重哈希，未进行融合。")
    for key in required:
        expected = str(capability.get(key) or "").strip().lower()
        actual = str(provenance.get(key) or "").strip().lower()
        if not expected or actual != expected:
            raise DenseReconstructionError("DENSE_MODEL_PROVENANCE_MISMATCH", "稠密输出与已验证候选模型的标识或权重哈希不一致。")


def _verified_frame(frame: Mapping[str, Any], np: Any, quality: Mapping[str, Any], calibration: Mapping[str, Any], expected_frames: Mapping[int, tuple[int, str]]) -> tuple[Any, Any, Any, int, int, str]:
    color = np.asarray(frame.get("color_rgb"))
    depth_mm = np.asarray(frame.get("depth_mm"), dtype=np.float64)
    confidence = np.asarray(frame.get("confidence"), dtype=np.float64)
    pose = np.asarray(frame.get("pose_c2w"), dtype=np.float64)
    timestamp_ms = frame.get("source_timestamp_ms")
    frame_index = frame.get("source_frame_index")
    frame_hash = str(frame.get("frame_sha256") or "").lower()
    if color.ndim != 3 or color.shape[2] != 3 or color.dtype != np.uint8 or depth_mm.ndim != 2 or confidence.shape != depth_mm.shape:
        raise DenseReconstructionError("DENSE_OUTPUT_SHAPE_INVALID", "深度模型输出缺少匹配的 RGB、深度或置信度图。")
    if pose.shape != (4, 4) or not np.isfinite(pose).all() or not isinstance(timestamp_ms, int) or not isinstance(frame_index, int):
        raise DenseReconstructionError("DENSE_OUTPUT_PROVENANCE_INVALID", "深度模型输出缺少有效位姿或来源帧信息。")
    if frame.get("source_video_sha256") != quality.get("source_video_sha256") or not _sha256(frame_hash):
        raise DenseReconstructionError("DENSE_FRAME_SOURCE_MISMATCH", "待融合帧不属于已验证的视频来源或缺少帧哈希。")
    if sha256(color.tobytes()).hexdigest() != frame_hash:
        raise DenseReconstructionError("DENSE_FRAME_CONTENT_MISMATCH", "待融合 RGB 像素与已批准的原始帧哈希不一致。")
    expected = expected_frames.get(frame_index)
    if expected is None or expected != (timestamp_ms, frame_hash):
        raise DenseReconstructionError("DENSE_FRAME_MANIFEST_MISMATCH", "待融合帧不在当前病例已批准的连续视频帧清单中。")
    if frame.get("calibration_profile_id") != calibration.get("profile_id") or frame.get("undistorted") is not True:
        raise DenseReconstructionError("DENSE_FRAME_CALIBRATION_MISMATCH", "待融合帧未按已验证设备档案去畸变。")
    if frame.get("depth_unit") != "mm" or frame.get("pose_convention") != "c2w_meters":
        raise DenseReconstructionError("DENSE_OUTPUT_CONVENTION_INVALID", "深度单位或位姿约定未声明为已验证的 mm / c2w_meters。")
    if not np.allclose(pose[3], np.asarray([0.0, 0.0, 0.0, 1.0]), atol=1e-5):
        raise DenseReconstructionError("DENSE_OUTPUT_POSE_INVALID", "相机位姿齐次矩阵无效。")
    rotation = pose[:3, :3]
    if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-4) or not np.isclose(np.linalg.det(rotation), 1.0, atol=1e-4):
        raise DenseReconstructionError("DENSE_OUTPUT_POSE_INVALID", "相机位姿旋转矩阵不是有效刚体变换。")
    if not np.isfinite(depth_mm).all() or not np.isfinite(confidence).all() or np.any(confidence < 0) or np.any(confidence > 1):
        raise DenseReconstructionError("DENSE_OUTPUT_INVALID", "深度或置信度输出无效。")
    # Low-confidence, out-of-envelope pixels remain empty rather than becoming
    # an invented smooth wall or a distant/near-field surface.
    valid_depth = (confidence >= 0.65) & (depth_mm >= _MIN_DEPTH_MM) & (depth_mm <= _MAX_DEPTH_MM)
    depth_m = np.where(valid_depth, depth_mm / 1000.0, 0.0)
    if float((depth_m > 0).mean()) < _MIN_VALID_DEPTH_COVERAGE:
        raise DenseReconstructionError("DENSE_FRAME_COVERAGE_INSUFFICIENT", "单帧有效深度覆盖不足，保留空洞且不参与融合。")
    return color, depth_m, pose, timestamp_ms, frame_index, frame_hash


def _verify_sequence_coverage(frames: Sequence[tuple[Any, Any, Any, int, int, str]]) -> None:
    indexes = [frame[4] for frame in frames]
    timestamps = [frame[3] for frame in frames]
    if len(set(indexes)) != len(indexes) or any(current <= previous for previous, current in zip(indexes, indexes[1:])) or any(current <= previous for previous, current in zip(timestamps, timestamps[1:])):
        raise DenseReconstructionError("DENSE_SEQUENCE_NOT_CONTINUOUS", "待融合帧必须来自同一视频的连续递增时间窗口，不能重复或倒序。")
    np = importlib.import_module("numpy")
    previous_median: float | None = None
    for frame in frames:
        depth_m = frame[1]
        valid_depth = depth_m[depth_m > 0]
        if not len(valid_depth):
            raise DenseReconstructionError("DENSE_FRAME_COVERAGE_INSUFFICIENT", "单帧没有可用深度，未进行融合。")
        median_depth = float(np.median(valid_depth))
        if previous_median is not None:
            ratio = max(median_depth, previous_median) / min(median_depth, previous_median)
            if ratio > _MAX_ADJACENT_DEPTH_MEDIAN_RATIO:
                raise DenseReconstructionError("DENSE_DEPTH_SCALE_DRIFT", "连续帧深度尺度突变超过安全上限，未进行融合。")
        previous_median = median_depth


def _frame_manifest(manifest: Mapping[str, Any], quality: Mapping[str, Any]) -> dict[int, tuple[int, str]]:
    if not isinstance(manifest, Mapping) or manifest.get("source_video_sha256") != quality.get("source_video_sha256"):
        raise DenseReconstructionError("DENSE_FRAME_MANIFEST_INVALID", "病例授权缺少匹配的视频帧清单。")
    preprocessing = manifest.get("preprocessing")
    if not isinstance(preprocessing, Mapping) or preprocessing.get("color_order") != "rgb" or preprocessing.get("undistorted") is not True:
        raise DenseReconstructionError("DENSE_FRAME_MANIFEST_INVALID", "病例授权缺少经去畸变的 RGB 帧清单证据。")
    records = manifest.get("frames")
    if not isinstance(records, list) or not 24 <= len(records) <= 72:
        raise DenseReconstructionError("DENSE_FRAME_MANIFEST_INVALID", "病例授权的连续视频帧清单无效。")
    indexed: dict[int, tuple[int, str]] = {}
    for record in records:
        if not isinstance(record, Mapping):
            raise DenseReconstructionError("DENSE_FRAME_MANIFEST_INVALID", "病例授权的帧清单记录无效。")
        index = record.get("source_frame_index")
        timestamp = record.get("source_timestamp_ms")
        frame_hash = str(record.get("frame_sha256") or "").lower()
        if not isinstance(index, int) or not isinstance(timestamp, int) or not _sha256(frame_hash) or index in indexed:
            raise DenseReconstructionError("DENSE_FRAME_MANIFEST_INVALID", "病例授权的帧清单完整性校验失败。")
        indexed[index] = (timestamp, frame_hash)
    return indexed


def _sha256(value: Any) -> bool:
    text = str(value or "").lower()
    return len(text) == 64 and all(character in "0123456789abcdef" for character in text)
