"""Build auditable feature masks from existing V24 obstruction detections.

The geometry pipeline must not use a lesion detector to fabricate a lesion
surface.  This module only turns explicit ``quality_or_obstruction`` findings
into conservative exclusion rectangles.  It has no model dependency and can
be independently tested before the on-demand model screen is wired into a
slow reconstruction task.
"""

from __future__ import annotations

from typing import Any


def obstruction_mask_from_findings(
    frame_shape: tuple[int, ...],
    findings: list[dict[str, Any]],
    np: Any,
    *,
    padding_ratio: float = 0.035,
    maximum_direct_mask_area_ratio: float = 0.18,
    whole_frame_obstruction_area_ratio: float = 0.85,
) -> tuple[Any, dict[str, Any]]:
    """Return a 255-valid mask that excludes only V24 obstruction boxes."""
    if len(frame_shape) < 2 or frame_shape[0] < 1 or frame_shape[1] < 1:
        raise ValueError("frame_shape must include positive height and width")
    if not 0.0 <= padding_ratio <= 0.15:
        raise ValueError("padding_ratio must be between 0 and 0.15")
    if not 0.05 <= maximum_direct_mask_area_ratio <= 0.5:
        raise ValueError("maximum_direct_mask_area_ratio must be between 0.05 and 0.5")
    if not maximum_direct_mask_area_ratio < whole_frame_obstruction_area_ratio <= 1.0:
        raise ValueError("whole_frame_obstruction_area_ratio must be greater than the direct-mask limit")

    height, width = int(frame_shape[0]), int(frame_shape[1])
    mask = np.full((height, width), 255, dtype=np.uint8)
    excluded: list[dict[str, Any]] = []
    review_only_large_boxes: list[dict[str, Any]] = []
    pad_x = max(1, int(round(width * padding_ratio)))
    pad_y = max(1, int(round(height * padding_ratio)))

    for finding in findings:
        if str(finding.get("type")) != "quality_or_obstruction":
            continue
        if str(finding.get("class_name")) != "residue":
            continue
        box = finding.get("box")
        if not isinstance(box, dict):
            continue
        try:
            center_x = float(box["x"])
            center_y = float(box["y"])
            box_width = float(box["w"])
            box_height = float(box["h"])
        except (KeyError, TypeError, ValueError):
            continue
        if not all(0.0 <= value <= 1.0 for value in (center_x, center_y, box_width, box_height)):
            continue
        if box_width <= 0.0 or box_height <= 0.0:
            continue
        box_area_ratio = box_width * box_height
        if maximum_direct_mask_area_ratio < box_area_ratio < whole_frame_obstruction_area_ratio:
            review_only_large_boxes.append(
                {
                    "class_name": "residue",
                    "source_models": list(finding.get("evidence_models") or []),
                    "box_area_ratio": round(box_area_ratio, 6),
                }
            )
            continue
        left = max(0, int(round((center_x - box_width / 2.0) * width)) - pad_x)
        top = max(0, int(round((center_y - box_height / 2.0) * height)) - pad_y)
        right = min(width, int(round((center_x + box_width / 2.0) * width)) + pad_x)
        bottom = min(height, int(round((center_y + box_height / 2.0) * height)) + pad_y)
        if right <= left or bottom <= top:
            continue
        mask[top:bottom, left:right] = 0
        excluded.append(
            {
                "class_name": "residue",
                "source_models": list(finding.get("evidence_models") or []),
                "box_xyxy": [left, top, right, bottom],
            }
        )

    masked_ratio = round(float((mask == 0).mean()), 6)
    if excluded:
        state = "obstruction_mask_applied"
    elif review_only_large_boxes:
        state = "large_obstruction_box_review_only"
    else:
        state = "no_obstruction_box_detected"
    return mask, {
        "state": state,
        "excluded_box_count": len(excluded),
        "review_only_large_box_count": len(review_only_large_boxes),
        "masked_pixel_ratio": masked_ratio,
        "excluded": excluded,
        "review_only_large_boxes": review_only_large_boxes,
        "notice": (
            "仅将适合局部排除的V24残渣或遮挡小框用于特征掩膜；"
            "大范围候选框只保留为复核警示，避免把框内正常组织误当作像素级残渣全部删除。"
            "息肉候选不会被掩膜，也不会被直接塑造成三维表面。"
        ),
        "limitations": [
            "检测框不是像素级遮挡分割结果。",
            "本掩膜不代表器械、叠加文字或反光的完整分割。",
        ],
    }
