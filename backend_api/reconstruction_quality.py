"""Conservative quality gate for local endoscopy-video reconstruction.

The gate decides whether a video has enough stable visual information for a
relative sparse map attempt. It never promotes an uncalibrated video to a
metric mesh and deliberately returns a visible failure state when quality is
poor instead of fabricating a surface.
"""

from __future__ import annotations

import math
from typing import Any

from .geometry_preprocess import endoscopy_view_mask


QUALITY_NOTICE = (
    "视频质量结论仅用于决定是否可尝试本地相对空间地图；不代表患者解剖结构、"
    "病灶尺寸或可用于诊断的三维重建。AI结果仅供医生复核参考，不作为独立诊断结论。"
)

RECONSTRUCTION_WINDOW_VERSION = "continuous_center_12s_v1"
RECONSTRUCTION_WINDOW_SECONDS = 12
RECONSTRUCTION_QUALITY_SAMPLE_COUNT = 36


def reconstruction_window_spec(
    *,
    fps: float,
    frame_count: int,
    reconstruction_frame_count: int = RECONSTRUCTION_QUALITY_SAMPLE_COUNT,
) -> dict[str, Any]:
    """Return one shared continuous window for quality evidence and mapping.

    The quality gate always samples the maximum bounded set. A reconstruction
    with fewer frames can only use an evenly spaced subset of those exact
    evidence frames, so it cannot silently extend beyond the quality-checked
    interval.
    """
    if not math.isfinite(fps) or fps <= 0 or frame_count < 24:
        raise ValueError("video metadata is insufficient for a reconstruction window")
    requested = max(8, min(RECONSTRUCTION_QUALITY_SAMPLE_COUNT, int(reconstruction_frame_count)))
    window_frames = min(frame_count, max(96, int(round(fps * RECONSTRUCTION_WINDOW_SECONDS))))
    window_start = max(0, (frame_count - window_frames) // 2)
    evidence_indexes = sorted({
        window_start + int(round((window_frames - 1) * position / max(1, RECONSTRUCTION_QUALITY_SAMPLE_COUNT - 1)))
        for position in range(RECONSTRUCTION_QUALITY_SAMPLE_COUNT)
    })
    reconstruction_positions = sorted({
        int(round((len(evidence_indexes) - 1) * position / max(1, requested - 1)))
        for position in range(requested)
    })
    reconstruction_indexes = [evidence_indexes[position] for position in reconstruction_positions]
    return {
        "version": RECONSTRUCTION_WINDOW_VERSION,
        "window_start_frame": window_start,
        "window_end_frame": window_start + window_frames - 1,
        "window_frame_count": window_frames,
        "quality_frame_indices": evidence_indexes,
        "reconstruction_frame_indices": reconstruction_indexes,
    }


def keyframe_quality_from_metrics(*, sharpness: float, specular_ratio: float) -> dict[str, Any]:
    """Explain whether one review keyframe is visually suitable for geometry review."""
    reasons: list[str] = []
    if sharpness < 40:
        reasons.append("清晰度偏低")
    if specular_ratio > 0.25:
        reasons.append("强反光偏高")
    score = round(max(0.0, min(100.0, sharpness / 1.2)) * 0.65 + max(0.0, min(100.0, (1.0 - specular_ratio / 0.4) * 100.0)) * 0.35, 1)
    state = "usable" if not reasons else "limited" if score >= 45 else "not_usable"
    return {
        "state": state,
        "score": score,
        "sharpness": round(max(0.0, sharpness), 2),
        "specular_ratio": round(max(0.0, min(1.0, specular_ratio)), 4),
        "reasons": reasons,
    }


def quality_from_metrics(
    *,
    checked_frames: int,
    valid_frames: int,
    sharpness_mean: float,
    specular_ratio: float,
    stable_pair_ratio: float,
    geometric_inlier_ratio: float,
    median_motion_px: float,
    calibrated_camera: bool = False,
    valid_view_ratio: float = 1.0,
    nonrigid_or_occluded_pair_ratio: float = 0.0,
) -> dict[str, Any]:
    """Convert bounded visual metrics into a fail-closed reconstruction gate."""
    reasons: list[str] = []
    if valid_frames < 10:
        reasons.append("可用连续帧不足，无法验证稳定视差。")
    if sharpness_mean < 40:
        reasons.append("画面清晰度偏低，运动模糊或失焦会破坏特征匹配。")
    if specular_ratio > 0.25:
        reasons.append("强反光区域比例偏高，亮斑不能作为稳定三维特征。")
    if valid_view_ratio < 0.45:
        reasons.append("有效内镜视野过小，无法可靠排除边缘和文字叠加对匹配的影响。")
    if stable_pair_ratio < 0.45:
        reasons.append("连续帧稳定匹配不足，镜头运动或组织形变不满足相对建图条件。")
    if nonrigid_or_occluded_pair_ratio > 0.35:
        reasons.append("可评估连续帧中疑似非刚性或遮挡匹配过多，不能用于三维几何。")
    if geometric_inlier_ratio < 0.55:
        reasons.append("匹配特征缺少稳定单一相机几何，可能存在组织形变、遮挡或快速转动。")
    if median_motion_px < 0.7:
        reasons.append("相邻帧视差过小，缺少可恢复空间关系的有效运动。")
    if median_motion_px > 72:
        reasons.append("相邻帧运动过大，匹配关系不稳定。")

    sharpness_score = max(0.0, min(1.0, sharpness_mean / 90.0))
    reflection_score = max(0.0, min(1.0, 1.0 - specular_ratio / 0.35))
    view_score = max(0.0, min(1.0, valid_view_ratio / 0.75))
    motion_score = 1.0 if 1.0 <= median_motion_px <= 42.0 else 0.45
    score = round(
        (
            sharpness_score * 0.25
            + reflection_score * 0.16
            + view_score * 0.08
            + stable_pair_ratio * 0.27
            + geometric_inlier_ratio * 0.17
            + motion_score * 0.07
        )
        * 100,
        1,
    )
    score = max(0.0, round(score - min(18.0, nonrigid_or_occluded_pair_ratio * 25.0), 1))

    if reasons:
        state = "not_reconstructable"
        message = "不建议重建：" + "；".join(reasons)
    elif (
        calibrated_camera
        and score >= 78
        and stable_pair_ratio >= 0.65
        and geometric_inlier_ratio >= 0.68
        and specular_ratio <= 0.16
        and nonrigid_or_occluded_pair_ratio <= 0.25
    ):
        state = "relative_map_candidate"
        message = "视频通过初步质量检查，可生成经标定设备的相对空间地图；当前不会生成患者网格。"
    else:
        state = "relative_map_only"
        message = "视频通过初步质量检查，但当前仅允许生成非计量相对空间地图；未标定或未验证时不生成网格。"

    return {
        "state": state,
        "score": score,
        "checked_frames": checked_frames,
        "valid_frames": valid_frames,
        "sharpness_mean": round(sharpness_mean, 2),
        "specular_ratio": round(specular_ratio, 4),
        "valid_view_ratio": round(valid_view_ratio, 4),
        "stable_pair_ratio": round(stable_pair_ratio, 4),
        "geometric_inlier_ratio": round(geometric_inlier_ratio, 4),
        "nonrigid_or_occluded_pair_ratio": round(nonrigid_or_occluded_pair_ratio, 4),
        "median_motion_px": round(median_motion_px, 3),
        "calibrated_camera": calibrated_camera,
        "reasons": reasons,
        "message": message,
        "notice": QUALITY_NOTICE,
    }


def assess_reconstruction_quality(
    capture: Any,
    cv2: Any,
    np: Any,
    *,
    fps: float,
    frame_count: int,
    calibrated_camera: bool = False,
) -> dict[str, Any]:
    """Measure the same continuous window that reconstruction is allowed to use."""
    window = reconstruction_window_spec(fps=fps, frame_count=frame_count)
    indexes = list(window["quality_frame_indices"])
    orb = cv2.ORB_create(nfeatures=900, fastThreshold=14)
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
    sharpness_values: list[float] = []
    reflection_values: list[float] = []
    view_coverage_values: list[float] = []
    motion_values: list[float] = []
    geometric_inlier_values: list[float] = []
    stable_pairs = 0
    evaluated_pairs = 0
    nonrigid_or_occluded_pairs = 0
    valid_frames = 0
    previous: tuple[Any, Any] | None = None

    for frame_index in indexes:
        if not capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index):
            continue
        ok, frame = capture.read()
        if not ok or frame is None:
            continue
        if max(frame.shape[0], frame.shape[1]) > 640:
            scale = 640.0 / max(frame.shape[0], frame.shape[1])
            frame = cv2.resize(frame, (max(1, int(frame.shape[1] * scale)), max(1, int(frame.shape[0] * scale))), interpolation=cv2.INTER_AREA)
        view_mask, view_report = endoscopy_view_mask(frame, cv2, np)
        valid_pixels = view_mask > 0
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        laplacian = cv2.Laplacian(gray, cv2.CV_64F)
        sharpness_values.append(float(laplacian[valid_pixels].var()) if np.any(valid_pixels) else 0.0)
        maximum = frame.max(axis=2)
        minimum = frame.min(axis=2)
        reflection_values.append(float(np.mean(((maximum >= 235) & ((maximum - minimum) <= 60))[valid_pixels])) if np.any(valid_pixels) else 1.0)
        view_coverage_values.append(float(view_report["view_coverage_ratio"]))
        keypoints, descriptor = orb.detectAndCompute(gray, view_mask)
        valid_frames += 1
        if previous is not None and descriptor is not None and previous[1] is not None and len(keypoints) >= 40 and len(previous[0]) >= 40:
            pairs = matcher.knnMatch(previous[1], descriptor, k=2)
            good = [first for pair in pairs if len(pair) == 2 for first, second in [pair] if first.distance < 0.72 * second.distance]
            if len(good) >= 30:
                left = np.float32([previous[0][item.queryIdx].pt for item in good])
                right = np.float32([keypoints[item.trainIdx].pt for item in good])
                motion = float(np.median(np.linalg.norm(left - right, axis=1)))
                try:
                    fundamental, inlier_mask = cv2.findFundamentalMat(
                        left,
                        right,
                        cv2.FM_RANSAC,
                        1.5,
                        0.995,
                    )
                except Exception:
                    # Degenerate views (for example an almost textureless wall)
                    # are insufficient geometry, not a reason to crash import.
                    fundamental, inlier_mask = None, None
                geometric_inlier_ratio = (
                    float(np.mean(inlier_mask.ravel() > 0))
                    if fundamental is not None and inlier_mask is not None and len(inlier_mask) == len(good)
                    else 0.0
                )
                if math.isfinite(motion) and math.isfinite(geometric_inlier_ratio):
                    motion_values.append(motion)
                    geometric_inlier_values.append(geometric_inlier_ratio)
                    evaluated_pairs += 1
                    if 0.7 <= motion <= 72.0 and geometric_inlier_ratio >= 0.55:
                        stable_pairs += 1
                    elif 0.7 <= motion <= 72.0 and geometric_inlier_ratio < 0.55:
                        # This is a conservative geometry warning, not a diagnosis of tissue motion.
                        nonrigid_or_occluded_pairs += 1
        previous = (keypoints, descriptor)

    checked_frames = len(indexes)
    pair_count = max(1, valid_frames - 1)
    quality = quality_from_metrics(
        checked_frames=checked_frames,
        valid_frames=valid_frames,
        sharpness_mean=float(np.mean(sharpness_values)) if sharpness_values else 0.0,
        specular_ratio=float(np.mean(reflection_values)) if reflection_values else 1.0,
        valid_view_ratio=float(np.mean(view_coverage_values)) if view_coverage_values else 0.0,
        stable_pair_ratio=stable_pairs / pair_count,
        geometric_inlier_ratio=float(np.median(geometric_inlier_values)) if geometric_inlier_values else 0.0,
        nonrigid_or_occluded_pair_ratio=(
            nonrigid_or_occluded_pairs / evaluated_pairs if evaluated_pairs >= 4 else 0.0
        ),
        median_motion_px=float(np.median(motion_values)) if motion_values else 0.0,
        calibrated_camera=calibrated_camera,
    )
    quality["assessment_window"] = {
        "version": window["version"],
        "window_start_frame": window["window_start_frame"],
        "window_end_frame": window["window_end_frame"],
        "window_frame_count": window["window_frame_count"],
        "quality_frame_indices": indexes,
        "quality_frame_count": len(indexes),
        "notice": "重建只能使用本连续窗口内、且属于本质量证据集合的帧。",
    }
    return quality
