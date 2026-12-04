from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe the local reconstruction obstruction screen.")
    parser.add_argument("video", type=Path)
    args = parser.parse_args()

    import cv2
    import numpy as np

    from backend_api import legacy_bridge
    from backend_api.geometry_preprocess import endoscopy_geometry_feature_mask
    from backend_api.reconstruction_service import _screen_geometry_frames
    from backend_api.video_service import inspect_video

    video = args.video.expanduser().resolve()
    quality = inspect_video(video, 8)["reconstruction_quality"]
    indexes = quality["assessment_window"]["quality_frame_indices"]
    capture = cv2.VideoCapture(str(video))
    frames = []
    try:
        for frame_index in indexes:
            capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
            ok, frame = capture.read()
            if ok and frame is not None:
                mask, _report = endoscopy_geometry_feature_mask(frame, cv2, np)
                frames.append((frame_index, frame, mask))
    finally:
        capture.release()

    retained, report = _screen_geometry_frames(
        frames,
        cv2=cv2,
        np=np,
        semantic_screen=lambda frame: legacy_bridge.analyze_geometry_frame(frame, use_gpu=False),
        progress=None,
        should_cancel=None,
    )
    summary = {
        "video": video.name,
        "quality_score": quality["score"],
        "screened_frame_count": report["screened_frame_count"],
        "retained_frame_count": len(retained),
        "corner_overlay_excluded_ratio": report["corner_overlay_risk"]["excluded_pixel_ratio"],
        "frames": [
            {
                "source_frame_index": item["source_frame_index"],
                "accepted": item["accepted"],
                "valid_pixel_ratio": item["valid_pixel_ratio"],
                "obstruction_masked_ratio": item["obstruction"]["masked_pixel_ratio"],
                "obstruction_box_count": item["obstruction"]["excluded_box_count"],
            }
            for item in report["frame_reports"]
        ],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
