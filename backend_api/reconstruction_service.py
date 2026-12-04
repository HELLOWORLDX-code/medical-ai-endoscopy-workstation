"""Conservative sparse reconstruction from an authorized endoscopy video.

This is a relative, non-metric point cloud for local visual review.  It does
not estimate lesion size and deliberately fails when the video does not carry
enough stable geometry for a defensible reconstruction attempt.
"""

from __future__ import annotations

import importlib
import math
from pathlib import Path
import time
from collections.abc import Callable
from typing import Any

from .geometry_preprocess import endoscopy_geometry_feature_mask
from .geometry_semantic_mask import obstruction_mask_from_findings
from .geometry_overlay_risk import persistent_corner_overlay_masks
from .reconstruction_quality import RECONSTRUCTION_WINDOW_VERSION, reconstruction_window_spec
from .video_service import VideoServiceError


RECONSTRUCTION_NOTICE = (
    "三维结果仅为连续视频的非计量稀疏点云辅助浏览，不代表真实解剖尺寸，"
    "不能替代原始视频阅片、医生复核或诊断。"
)
MIN_GEOMETRY_VALID_PIXEL_RATIO = 0.18


def reconstruct_sparse_point_cloud(
    source: Path,
    *,
    max_frames: int = 36,
    max_points: int = 3500,
    quality_gate: dict[str, Any],
    camera_calibration: dict[str, Any] | None = None,
    semantic_screen: Callable[[Any], dict[str, Any]] | None = None,
    progress: Callable[[int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Return a bounded relative point cloud or fail closed with a public error."""
    _raise_if_cancelled(should_cancel)
    if not isinstance(quality_gate, dict):
        raise VideoServiceError(
            "RECONSTRUCTION_QUALITY_EVIDENCE_MISSING",
            "当前视频缺少可验证的质量证据，已阻止重建；请重新导入视频后再尝试。",
            retryable=True,
        )
    if quality_gate.get("state") == "not_reconstructable":
        raise VideoServiceError(
            "RECONSTRUCTION_QUALITY_INSUFFICIENT",
            str(quality_gate.get("message") or "视频质量不足，未生成相对空间地图。"),
        )
    try:
        cv2 = importlib.import_module("cv2")
        np = importlib.import_module("numpy")
    except Exception as exc:
        raise VideoServiceError("RECONSTRUCTION_RUNTIME_NOT_READY", "本地三维重建组件不可用。", retryable=True) from exc

    required_timeout_constants = ("CAP_FFMPEG", "CAP_PROP_OPEN_TIMEOUT_MSEC", "CAP_PROP_READ_TIMEOUT_MSEC")
    if any(not hasattr(cv2, name) for name in required_timeout_constants):
        raise VideoServiceError("RECONSTRUCTION_RUNTIME_NOT_READY", "本地视频组件不支持安全读取超时，已阻止三维重建。", retryable=True)
    try:
        capture = cv2.VideoCapture(
            str(source),
            cv2.CAP_FFMPEG,
            [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 4000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 4000],
        )
    except Exception as exc:
        raise VideoServiceError("RECONSTRUCTION_RUNTIME_NOT_READY", "无法启用带超时保护的本地三维读取器。", retryable=True) from exc
    if not capture.isOpened():
        capture.release()
        raise VideoServiceError("RECONSTRUCTION_VIDEO_OPEN_FAILED", "无法读取当前检查视频，未生成三维结果。")
    try:
        if progress:
            progress(16, "正在核验视频帧、清晰度和连续性。")
        fps = float(capture.get(cv2.CAP_PROP_FPS))
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if not all(math.isfinite(value) for value in (fps, frame_count, width, height)) or fps <= 0 or frame_count < 24 or width < 160 or height < 120:
            raise VideoServiceError("RECONSTRUCTION_INPUT_INSUFFICIENT", "视频帧数或清晰度不足，未生成三维结果。")

        # Use a subset of the exact frames covered by the inspection-time
        # quality evidence; never expand beyond that continuous window.
        window = reconstruction_window_spec(
            fps=fps,
            frame_count=frame_count,
            reconstruction_frame_count=max_frames,
        )
        indexes = list(window["reconstruction_frame_indices"])
        _require_quality_evidence_for_window(quality_gate, window=window, indexes=indexes)
        use_calibration = bool(camera_calibration and camera_calibration.get("state") == "matched_validated")
        calibration_matrix = None
        distortion_coefficients = None
        if use_calibration:
            try:
                matrix_values = list(camera_calibration.get("camera_matrix") or [])
                distortion_values = list(camera_calibration.get("distortion_coefficients") or [])
                if len(matrix_values) != 9 or not 4 <= len(distortion_values) <= 14:
                    raise ValueError("missing optical parameters")
                calibration_matrix = np.asarray(matrix_values, dtype=np.float64).reshape((3, 3))
                distortion_coefficients = np.asarray(distortion_values, dtype=np.float64).reshape((-1, 1))
                if not np.isfinite(calibration_matrix).all() or not np.isfinite(distortion_coefficients).all():
                    raise ValueError("non-finite optical parameters")
            except (TypeError, ValueError) as exc:
                raise VideoServiceError("RECONSTRUCTION_CALIBRATION_INVALID", "已匹配的设备标定档案无效，已停止本次空间建图。") from exc
        frames: list[tuple[int, Any, Any]] = []
        feature_preprocessing_reports: list[dict[str, Any]] = []
        deadline = time.monotonic() + 45
        for position, frame_index in enumerate(indexes):
            _raise_if_cancelled(should_cancel)
            if time.monotonic() >= deadline:
                raise VideoServiceError("RECONSTRUCTION_TIMEOUT", "三维重建超过本地安全时限，未生成结果。", retryable=True)
            capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
            ok, frame = capture.read()
            if ok and frame is not None:
                if calibration_matrix is not None and distortion_coefficients is not None:
                    frame = cv2.undistort(frame, calibration_matrix, distortion_coefficients)
                scale = min(1.0, 640.0 / max(frame.shape[0], frame.shape[1]))
                if scale < 1.0:
                    frame = cv2.resize(frame, (max(1, int(frame.shape[1] * scale)), max(1, int(frame.shape[0] * scale))), interpolation=cv2.INTER_AREA)
                feature_mask, feature_report = endoscopy_geometry_feature_mask(frame, cv2, np)
                frames.append((frame_index, frame, feature_mask))
                feature_preprocessing_reports.append({"source_frame_index": frame_index, **feature_report})
            if progress and position % 4 == 0:
                progress(20 + int(position / max(1, len(indexes)) * 20), "正在提取连续视频帧用于本地重建。")
        if len(frames) < 8:
            raise VideoServiceError("RECONSTRUCTION_INPUT_INSUFFICIENT", "可用连续视频帧不足，未生成三维结果。")

        frames, semantic_geometry_screen = _screen_geometry_frames(
            frames,
            cv2=cv2,
            np=np,
            semantic_screen=semantic_screen,
            progress=progress,
            should_cancel=should_cancel,
        )
        if len(frames) < 8:
            raise VideoServiceError(
                "RECONSTRUCTION_SEMANTIC_SCREEN_INSUFFICIENT",
                "局部遮挡筛查后可用于重建的连续帧仍不足。请换用镜头移动更平稳、遮挡和残渣更少的视频片段。",
            )

        h, w = frames[0][1].shape[:2]
        if calibration_matrix is not None:
            scale_x = w / max(1, width)
            scale_y = h / max(1, height)
            camera = calibration_matrix.copy()
            camera[0, 0] *= scale_x
            camera[0, 2] *= scale_x
            camera[1, 1] *= scale_y
            camera[1, 2] *= scale_y
        else:
            focal = max(w, h) * 0.82
            camera = np.array([[focal, 0.0, w / 2.0], [0.0, focal, h / 2.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        orb = cv2.ORB_create(nfeatures=1200, fastThreshold=12)
        matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
        best_points: list[dict[str, float | int]] = []
        best_pairs = 0
        best_inliers = 0
        best_trajectory: list[dict[str, float | int]] = []
        segment_points: list[dict[str, float | int]] = []
        segment_pairs = 0
        segment_inliers = 0
        segment_trajectory: list[dict[str, float | int]] = []
        # The camera is uncalibrated, so this pose chain has only relative
        # scale. It still keeps all accepted pair clouds in one coordinate
        # frame instead of overlaying unrelated local clouds.
        world_rotation = np.eye(3, dtype=np.float64)
        world_translation = np.zeros((3, 1), dtype=np.float64)

        def retain_segment() -> None:
            nonlocal best_points, best_pairs, best_inliers, best_trajectory
            if segment_pairs > best_pairs or (segment_pairs == best_pairs and len(segment_points) > len(best_points)):
                best_points = list(segment_points)
                best_pairs = segment_pairs
                best_inliers = segment_inliers
                best_trajectory = list(segment_trajectory)

        def reset_segment() -> tuple[Any, Any, list[dict[str, float | int]], int, int, list[dict[str, float | int]]]:
            retain_segment()
            return (
                np.eye(3, dtype=np.float64),
                np.zeros((3, 1), dtype=np.float64),
                [],
                0,
                0,
                [],
            )

        for pair_position, ((left_index, left, left_mask), (_right_index, right, right_mask)) in enumerate(zip(frames, frames[1:])):
            _raise_if_cancelled(should_cancel)
            left_gray = cv2.cvtColor(left, cv2.COLOR_BGR2GRAY)
            right_gray = cv2.cvtColor(right, cv2.COLOR_BGR2GRAY)
            key_left, descriptor_left = orb.detectAndCompute(left_gray, left_mask)
            key_right, descriptor_right = orb.detectAndCompute(right_gray, right_mask)
            if descriptor_left is None or descriptor_right is None or len(key_left) < 80 or len(key_right) < 80:
                world_rotation, world_translation, segment_points, segment_pairs, segment_inliers, segment_trajectory = reset_segment()
                continue
            pairs = matcher.knnMatch(descriptor_left, descriptor_right, k=2)
            good = [
                first
                for first, second in pairs
                if first.distance < 0.72 * second.distance
                and _point_in_mask(key_left[first.queryIdx].pt, left_mask)
                and _point_in_mask(key_right[first.trainIdx].pt, right_mask)
            ]
            if len(good) < 48:
                world_rotation, world_translation, segment_points, segment_pairs, segment_inliers, segment_trajectory = reset_segment()
                continue
            left_points = np.float32([key_left[item.queryIdx].pt for item in good])
            right_points = np.float32([key_right[item.trainIdx].pt for item in good])
            essential, inlier_mask = cv2.findEssentialMat(left_points, right_points, camera, method=cv2.RANSAC, prob=0.999, threshold=1.2)
            if essential is None or inlier_mask is None:
                world_rotation, world_translation, segment_points, segment_pairs, segment_inliers, segment_trajectory = reset_segment()
                continue
            recovered, rotation, translation, pose_mask = cv2.recoverPose(essential, left_points, right_points, camera, mask=inlier_mask)
            if recovered < 28:
                world_rotation, world_translation, segment_points, segment_pairs, segment_inliers, segment_trajectory = reset_segment()
                continue
            selected = pose_mask.ravel() > 0
            if int(selected.sum()) < 28:
                world_rotation, world_translation, segment_points, segment_pairs, segment_inliers, segment_trajectory = reset_segment()
                continue
            median_motion = float(np.median(np.linalg.norm(left_points[selected] - right_points[selected], axis=1)))
            if not math.isfinite(median_motion) or median_motion < 0.8 or median_motion > 96:
                world_rotation, world_translation, segment_points, segment_pairs, segment_inliers, segment_trajectory = reset_segment()
                continue
            l = left_points[selected].T
            r = right_points[selected].T
            projection_left = camera @ np.hstack((np.eye(3), np.zeros((3, 1))))
            projection_right = camera @ np.hstack((rotation, translation))
            cloud = cv2.triangulatePoints(projection_left, projection_right, l, r)
            homogeneous = cloud[3]
            finite = np.abs(homogeneous) > 1e-8
            if int(finite.sum()) < 28:
                world_rotation, world_translation, segment_points, segment_pairs, segment_inliers, segment_trajectory = reset_segment()
                continue
            cloud = (cloud[:3, finite] / homogeneous[finite]).T
            selected_points = left_points[selected][finite]
            reprojection = projection_right @ np.vstack((cloud.T, np.ones((1, cloud.shape[0]))))
            reprojection = (reprojection[:2] / reprojection[2]).T
            reprojection_error = float(np.mean(np.linalg.norm(reprojection - right_points[selected][finite], axis=1)))
            if not math.isfinite(reprojection_error) or reprojection_error > 2.5:
                world_rotation, world_translation, segment_points, segment_pairs, segment_inliers, segment_trajectory = reset_segment()
                continue
            world_cloud = (world_rotation.T @ (cloud.T - world_translation)).T
            for local_point, world_point, (pixel_x, pixel_y) in zip(cloud, world_cloud, selected_points):
                _raise_if_cancelled(should_cancel)
                local_z = float(local_point[2])
                x, y, z = [float(value) for value in world_point]
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)) or local_z <= 0 or local_z > 80:
                    continue
                ix, iy = int(round(pixel_x)), int(round(pixel_y))
                if not (0 <= ix < left.shape[1] and 0 <= iy < left.shape[0]):
                    continue
                blue, green, red = [int(value) for value in left[iy, ix]]
                segment_points.append({
                    "x": round(float(x), 4),
                    "y": round(float(y), 4),
                    "z": round(float(z), 4),
                    "r": red,
                    "g": green,
                    "b": blue,
                    "source_frame_index": left_index,
                    "source_timestamp_ms": int(round(left_index / fps * 1000)),
                    "source_pixel_x": round(float(pixel_x / scale), 2),
                    "source_pixel_y": round(float(pixel_y / scale), 2),
                })
            segment_pairs += 1
            segment_inliers += int(finite.sum())
            world_rotation = rotation @ world_rotation
            world_translation = rotation @ world_translation + translation
            camera_position = -world_rotation.T @ world_translation
            if not segment_trajectory:
                segment_trajectory.append({"source_frame_index": left_index, "source_timestamp_ms": int(round(left_index / fps * 1000)), "x": 0.0, "y": 0.0, "z": 0.0})
            segment_trajectory.append({
                "source_frame_index": _right_index,
                "source_timestamp_ms": int(round(_right_index / fps * 1000)),
                "x": round(float(camera_position[0, 0]), 4),
                "y": round(float(camera_position[1, 0]), 4),
                "z": round(float(camera_position[2, 0]), 4),
            })
            if progress:
                progress(42 + int((pair_position + 1) / max(1, len(frames) - 1) * 45), "正在匹配连续帧并计算相对空间点云。")

        retain_segment()
        if best_pairs < 3 or len(best_points) < 180 or best_inliers < 120 or len(best_trajectory) < 2:
            raise VideoServiceError("RECONSTRUCTION_QUALITY_INSUFFICIENT", "视频缺少稳定连续视差、有效运动或特征匹配，未生成可信三维点云。")
        step = max(1, math.ceil(len(best_points) / max_points))
        sampled = best_points[::step][:max_points]
        if progress:
            progress(96, "正在整理可旋转查看的本地点云结果。")
        result = {
            "state": "completed",
            "point_count": len(sampled),
            "accepted_pairs": best_pairs,
            "frame_count_used": len(frames),
            "source_window_start_ms": int(round(int(window["window_start_frame"]) / fps * 1000)),
            "source_window_end_ms": int(round(int(window["window_end_frame"]) / fps * 1000)),
            "source_frame_indices": [frame_index for frame_index, _frame, _mask in frames],
            "points": sampled,
            "camera_trajectory": best_trajectory,
            "calibration_used": calibration_matrix is not None,
            "metric_scale_available": False,
            "mesh_generated": False,
            "clinical_scope": "relative_sparse_map_only_no_mesh_or_measurement",
            "semantic_geometry_screen": semantic_geometry_screen,
            "feature_preprocessing": _summarize_feature_preprocessing(feature_preprocessing_reports),
            "notice": RECONSTRUCTION_NOTICE,
            "quality_message": "已生成单个连续片段的相对稀疏点云；仅供局部空间关系浏览，不提供毫米测量、真实网格或病灶体积。" if calibration_matrix is None else "已按匹配设备档案去畸变并使用相机内参生成相对稀疏点云；当前仍未完成尺度与网格验证，不提供毫米测量、真实网格或病灶体积。",
        }
        if quality_gate is not None:
            result["reconstruction_quality"] = quality_gate
        return result
    except VideoServiceError:
        raise
    except Exception as exc:
        raise VideoServiceError("RECONSTRUCTION_FAILED", "三维重建发生异常，未生成结果。", retryable=True) from exc
    finally:
        capture.release()


def _raise_if_cancelled(should_cancel: Callable[[], bool] | None) -> None:
    if should_cancel is not None and should_cancel():
        raise VideoServiceError("RECONSTRUCTION_CANCELLED", "三维重建已取消，未生成结果。")


def _require_quality_evidence_for_window(
    quality_gate: dict[str, Any] | None,
    *,
    window: dict[str, Any],
    indexes: list[int],
) -> None:
    """Fail closed when inspection evidence cannot cover the mapping frames."""
    if quality_gate is None:
        raise VideoServiceError(
            "RECONSTRUCTION_QUALITY_EVIDENCE_MISSING",
            "当前视频缺少与建图窗口一致的质量证据，请重新导入视频后再尝试。",
            retryable=True,
        )
    assessment = quality_gate.get("assessment_window")
    if not isinstance(assessment, dict):
        raise VideoServiceError(
            "RECONSTRUCTION_QUALITY_EVIDENCE_MISSING",
            "当前视频缺少与建图窗口一致的质量证据，请重新导入视频后再尝试。",
            retryable=True,
        )
    required_version = str(window.get("version") or "")
    quality_indexes = assessment.get("quality_frame_indices")
    assessed_start = assessment.get("window_start_frame")
    assessed_end = assessment.get("window_end_frame")
    if (
        str(assessment.get("version") or "") != RECONSTRUCTION_WINDOW_VERSION
        or required_version != RECONSTRUCTION_WINDOW_VERSION
        or not isinstance(assessed_start, int)
        or not isinstance(assessed_end, int)
        or assessed_start != int(window["window_start_frame"])
        or assessed_end != int(window["window_end_frame"])
        or not isinstance(quality_indexes, list)
        or not set(indexes).issubset({int(value) for value in quality_indexes if isinstance(value, int)})
    ):
        raise VideoServiceError(
            "RECONSTRUCTION_QUALITY_EVIDENCE_MISMATCH",
            "当前视频质量证据不能覆盖本次建图帧，已阻止重建；请重新导入视频后再尝试。",
            retryable=True,
        )


def _summarize_feature_preprocessing(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep conservative preprocessing reviewable without retaining pixels."""
    if not reports:
        return {
            "state": "not_available",
            "input_frame_count": 0,
            "notice": "未获得可审计的几何特征预处理记录。",
        }
    masked = [float(report.get("masked_feature_pixel_ratio") or 0.0) for report in reports]
    specular = [float(report.get("specular_pixel_ratio") or 0.0) for report in reports]
    view_states = sorted({str((report.get("view") or {}).get("state") or "unknown") for report in reports})
    return {
        "state": "view_and_specular_feature_mask_applied",
        "input_frame_count": len(reports),
        "mean_specular_pixel_ratio": round(sum(specular) / len(specular), 6),
        "mean_masked_feature_pixel_ratio": round(sum(masked) / len(masked), 6),
        "view_mask_states": view_states,
        "notice": (
            "本地几何匹配已排除黑边与明显强反光像素；原始影像未被修改。"
            "该步骤不分割或补全组织、息肉、器械、泡沫、残渣或文字叠加。"
        ),
        "limitations": [
            "强反光筛除仅用于降低特征匹配干扰，不构成临床分割。",
            "器械、泡沫、残渣和文字仅在有独立可审计证据时另行处理。",
        ],
    }


def _screen_geometry_frames(
    frames: list[tuple[int, Any, Any]],
    *,
    cv2: Any,
    np: Any,
    semantic_screen: Callable[[Any], dict[str, Any]] | None,
    progress: Callable[[int, str], None] | None,
    should_cancel: Callable[[], bool] | None,
) -> tuple[list[tuple[int, Any, Any]], dict[str, Any]]:
    """Screen a bounded continuous subset before geometry matching.

    The V24 ensemble is invoked only after an explicit reconstruction request.
    Each retained frame gets an obstruction exclusion mask; polyp boxes never
    become a mask or a 3D surface.
    """
    if semantic_screen is None:
        return frames, {
            "state": "not_requested",
            "screened_frame_count": 0,
            "retained_frame_count": len(frames),
            "notice": "本次仅应用有效内镜视野与明显反光特征掩膜。",
        }

    positions_to_screen = list(range(len(frames)))
    maximum_screened_frames = len(positions_to_screen)
    overlay_masks, overlay_report = persistent_corner_overlay_masks(
        [frame for _frame_index, frame, _view_mask in frames],
        cv2,
        np,
    )
    retained_by_position: dict[int, tuple[int, Any, Any]] = {}
    frame_reports: list[dict[str, Any]] = []
    screened_positions: set[int] = set()
    sequence = 0
    while positions_to_screen:
        position = positions_to_screen.pop(0)
        if position in screened_positions:
            continue
        screened_positions.add(position)
        sequence += 1
        _raise_if_cancelled(should_cancel)
        frame_index, frame, view_mask = frames[position]
        try:
            screen = semantic_screen(frame)
        except Exception as exc:
            raise VideoServiceError(
                "RECONSTRUCTION_SEMANTIC_SCREEN_UNAVAILABLE",
                "本地遮挡筛查未能完成，已停止生成相对空间地图。请确认本地模型已加载后重试。",
                retryable=True,
            ) from exc
        if str(screen.get("state")) != "completed":
            raise VideoServiceError(
                "RECONSTRUCTION_SEMANTIC_SCREEN_UNAVAILABLE",
                "本地遮挡筛查未返回可审计结果，已停止生成相对空间地图。",
                retryable=True,
            )
        obstruction_mask, obstruction_report = obstruction_mask_from_findings(
            frame.shape,
            list(screen.get("obstruction_candidates") or []),
            np,
        )
        combined_mask = cv2.bitwise_and(view_mask, overlay_masks[position])
        combined_mask = cv2.bitwise_and(combined_mask, obstruction_mask)
        retained_ratio = float(np.mean(combined_mask > 0))
        accepted = retained_ratio >= MIN_GEOMETRY_VALID_PIXEL_RATIO
        frame_reports.append(
            {
                "source_frame_index": frame_index,
                "accepted": accepted,
                "valid_pixel_ratio": round(retained_ratio, 6),
                "minimum_valid_pixel_ratio": MIN_GEOMETRY_VALID_PIXEL_RATIO,
                "corner_overlay_risk": {
                    "state": overlay_report["state"],
                    "excluded_pixel_ratio": overlay_report["excluded_pixel_ratio"],
                },
                "obstruction": obstruction_report,
                "lesion_candidate_count": len(list(screen.get("lesion_candidates") or [])),
            }
        )
        if accepted:
            retained_by_position[position] = (frame_index, frame, combined_mask)
        if progress:
            progress(
                42 + int(sequence / max(1, maximum_screened_frames) * 16),
                "正在筛查遮挡候选区域并准备本地几何匹配。",
            )

    retained = [retained_by_position[position] for position in sorted(retained_by_position)]
    return retained, {
        "state": "completed",
        "runtime": "v24_three_model_ensemble",
        "corner_overlay_risk": overlay_report,
        "screened_frame_count": len(screened_positions),
        "retained_frame_count": len(retained),
        "frame_reports": frame_reports,
        "notice": (
            "几何匹配仅排除了持续角标风险和模型明确标出的残渣或遮挡区域；"
            "病灶候选框不会被直接塑造成三维表面。"
        ),
        "limitations": [
            "参与建图的连续帧会逐帧执行本地遮挡筛查；当前单次任务最多处理36帧。",
            "每帧至少保留18%的有效特征区域；随后仍需通过独立的特征匹配、视差和点云质量检查。",
            "当前采用候选框掩膜，不是像素级伪影分割。",
        ],
    }


def _point_in_mask(point: tuple[float, float], mask: Any) -> bool:
    """Keep only features that belong to the detected valid endoscopy view."""
    x, y = int(round(point[0])), int(round(point[1]))
    return 0 <= y < mask.shape[0] and 0 <= x < mask.shape[1] and int(mask[y, x]) > 0
