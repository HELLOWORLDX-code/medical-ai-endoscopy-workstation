"""Conservative frame preparation for endoscopy geometry research.

The helper removes only the obvious black surround outside an endoscopic
field-of-view.  It never invents or fills image content, and it does not claim
to segment tissue, foam, instruments, or lesions.
"""

from __future__ import annotations

from typing import Any


def endoscopy_view_mask(frame: Any, cv2: Any, np: Any) -> tuple[Any, dict[str, object]]:
    """Return a central non-black field-of-view mask and its auditable state."""
    if frame is None or getattr(frame, "ndim", 0) != 3 or frame.shape[0] < 8 or frame.shape[1] < 8:
        raise ValueError("geometry preprocessing requires a non-empty color frame")
    height, width = frame.shape[:2]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    non_black = (gray > 10).astype(np.uint8)
    kernel_size = max(3, min(21, (min(height, width) // 80) * 2 + 1))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    closed = cv2.morphologyEx(non_black, cv2.MORPH_CLOSE, kernel)
    count, labels, stats, _centers = cv2.connectedComponentsWithStats(closed, connectivity=8)
    image_area = height * width
    center_label = int(labels[height // 2, width // 2])
    chosen_label = 0
    if center_label > 0 and int(stats[center_label, cv2.CC_STAT_AREA]) >= image_area * 0.2:
        chosen_label = center_label
    elif count > 1:
        candidate_labels = range(1, count)
        chosen_label = max(candidate_labels, key=lambda label: int(stats[label, cv2.CC_STAT_AREA]))
    candidate = (labels == chosen_label).astype(np.uint8) * 255 if chosen_label else np.zeros((height, width), dtype=np.uint8)
    coverage = float(np.mean(candidate > 0))
    if coverage < 0.35:
        # Do not crop aggressively when a dark clinical frame defeats the
        # simple border detector.  The caller retains the evidence and will
        # use its independent quality gates instead.
        return np.full((height, width), 255, dtype=np.uint8), {
            "state": "border_not_reliably_detected",
            "view_coverage_ratio": 1.0,
            "notice": "未可靠识别圆形黑边；本帧未做视野裁切，后续质量闸门仍会独立检查。",
        }
    return candidate, {
        "state": "central_view_mask_applied",
        "view_coverage_ratio": round(coverage, 4),
        "notice": "仅屏蔽内镜有效视野外的黑色边缘；未对组织、病灶或遮挡做内容补全。",
    }


def endoscopy_geometry_feature_mask(frame: Any, cv2: Any, np: Any) -> tuple[Any, dict[str, object]]:
    """Return a feature-only mask that excludes obvious specular highlights.

    This is intentionally not an anatomy, instrument, foam, or lesion
    segmentation.  It only removes the saturated near-white pixels that are
    particularly likely to destabilise feature matching in a monocular video.
    The original frame remains untouched and the masked fraction is returned
    for later review.
    """
    view_mask, view_report = endoscopy_view_mask(frame, cv2, np)
    maximum = frame.max(axis=2)
    minimum = frame.min(axis=2)
    highlight = ((maximum >= 240) & ((maximum - minimum) <= 55) & (view_mask > 0)).astype(np.uint8) * 255
    height, width = frame.shape[:2]
    kernel_size = 3 if min(height, width) < 480 else 5
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    expanded = cv2.dilate(highlight, kernel, iterations=1)
    feature_mask = cv2.bitwise_and(view_mask, cv2.bitwise_not(expanded))
    view_pixels = max(1, int(np.count_nonzero(view_mask)))
    return feature_mask, {
        "state": "view_and_specular_feature_mask_applied",
        "view": view_report,
        "specular_pixel_ratio": round(float(np.count_nonzero(highlight)) / view_pixels, 6),
        "masked_feature_pixel_ratio": round(float(np.count_nonzero(expanded & (view_mask > 0))) / view_pixels, 6),
        "notice": (
            "仅从特征匹配中排除内镜视野外黑边和明显强反光像素；"
            "不分割或补全组织、息肉、器械、泡沫、残渣或文字叠加。"
        ),
        "limitations": [
            "强反光阈值是保守特征筛除，不是临床图像分割结果。",
            "器械、泡沫、残渣和文字仅在有独立可审计模型结果时另行处理。",
        ],
    }
