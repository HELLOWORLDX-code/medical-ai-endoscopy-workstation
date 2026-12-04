"""Conservative exclusion of persistent corner-overlay feature risks.

Some endoscopy video exports include fixed time stamps, device labels, or other
high-contrast corner overlays inside the circular view.  Those pixels can be
mistaken for stable geometry features.  This helper intentionally does *not*
claim to read text: it only excludes small, bright, low-saturation components
that stay at the same corner coordinates across a bounded frame set.

It must not be treated as an instrument, foam, tissue, or lesion segmenter.
"""

from __future__ import annotations

import math
from typing import Any


def persistent_corner_overlay_masks(
    frames: list[Any],
    cv2: Any,
    np: Any,
    *,
    corner_fraction: float = 0.28,
    persistence_ratio: float = 0.65,
) -> tuple[list[Any], dict[str, Any]]:
    """Return 255-valid masks excluding only persistent corner-overlay risks.

    A frame set smaller than three is intentionally left untouched because
    temporal persistence cannot be established.  A stationary specular point
    can also be excluded by this conservative feature-only guard; that is safe
    for matching and is reported as an overlay *risk*, never as text.
    """
    if not 0.1 <= corner_fraction <= 0.45:
        raise ValueError("corner_fraction must be between 0.1 and 0.45")
    if not 0.5 <= persistence_ratio <= 1.0:
        raise ValueError("persistence_ratio must be between 0.5 and 1.0")
    if not frames:
        return [], {
            "state": "not_assessable",
            "screened_frame_count": 0,
            "excluded_pixel_ratio": 0.0,
            "notice": "No frames were available for persistent overlay-risk screening.",
            "limitations": ["No text-recognition or instrument mask is implied."],
        }

    shape = getattr(frames[0], "shape", ())
    if len(shape) != 3 or shape[0] < 8 or shape[1] < 8:
        raise ValueError("overlay-risk screening requires non-empty color frames")
    height, width = int(shape[0]), int(shape[1])
    if any(getattr(frame, "shape", ())[:2] != (height, width) for frame in frames):
        raise ValueError("overlay-risk screening requires frames with one shared resolution")

    full_valid = np.full((height, width), 255, dtype=np.uint8)
    if len(frames) < 3:
        return [full_valid.copy() for _ in frames], {
            "state": "not_assessable",
            "screened_frame_count": len(frames),
            "excluded_pixel_ratio": 0.0,
            "notice": "Fewer than three frames were available; no temporal overlay-risk mask was applied.",
            "limitations": ["No text-recognition or instrument mask is implied."],
        }

    y, x = np.ogrid[:height, :width]
    edge_x = max(1, int(round(width * corner_fraction)))
    edge_y = max(1, int(round(height * corner_fraction)))
    corner_zone = (
        ((x < edge_x) & (y < edge_y))
        | ((x >= width - edge_x) & (y < edge_y))
        | ((x < edge_x) & (y >= height - edge_y))
        | ((x >= width - edge_x) & (y >= height - edge_y))
    )
    image_area = height * width
    minimum_component_area = max(2, int(round(image_area * 0.000004)))
    # Exported time stamps often join a few glyphs into one compact component.
    # Keep the upper bound small enough to reject tissue regions, while not
    # silently missing ordinary overlays on low-resolution videos.
    maximum_component_area = max(24, int(round(image_area * 0.005)))
    candidates: list[Any] = []

    for frame in frames:
        maximum = frame.max(axis=2)
        minimum = frame.min(axis=2)
        bright_neutral = ((maximum >= 185) & ((maximum - minimum) <= 65) & corner_zone).astype(np.uint8)
        count, labels, stats, _centers = cv2.connectedComponentsWithStats(bright_neutral, connectivity=8)
        candidate = np.zeros((height, width), dtype=np.uint8)
        for label in range(1, count):
            area = int(stats[label, cv2.CC_STAT_AREA])
            if minimum_component_area <= area <= maximum_component_area:
                candidate[labels == label] = 255
        candidates.append(candidate)

    required_frames = max(2, int(math.ceil(len(candidates) * persistence_ratio)))
    support = np.add.reduce([(candidate > 0).astype(np.uint16) for candidate in candidates])
    persistent = (support >= required_frames).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    excluded = cv2.dilate(persistent, kernel, iterations=1)
    valid_mask = cv2.bitwise_not(excluded)
    excluded_ratio = round(float(np.mean(excluded > 0)), 6)
    return [valid_mask.copy() for _ in frames], {
        "state": "persistent_corner_overlay_risk_mask_applied" if np.any(excluded) else "no_persistent_corner_overlay_risk",
        "screened_frame_count": len(frames),
        "required_persistent_frame_count": required_frames,
        "excluded_pixel_ratio": excluded_ratio,
        "notice": (
            "Only persistent high-contrast corner components were excluded from feature matching. "
            "This is an overlay-risk heuristic, not text recognition."
        ),
        "limitations": [
            "No instrument, foam, tissue, or lesion segmentation is implied.",
            "Central overlays and moving overlays are not reliably detected by this heuristic.",
        ],
    }
