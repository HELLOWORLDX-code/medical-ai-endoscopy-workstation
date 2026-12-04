"""Generate a non-clinical parallax video and smoke-test sparse reconstruction.

This validates OpenCV/FFmpeg runtime wiring only. It is not clinical evidence
and must never be used to claim reconstruction accuracy on endoscopy video.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.reconstruction_service import reconstruct_sparse_point_cloud
from backend_api.video_service import inspect_video


def make_parallax_video(path: Path) -> None:
    width, height, fps, frame_count = 640, 480, 25, 132
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    if not writer.isOpened():
        raise RuntimeError("Synthetic MP4 writer is unavailable.")
    rng = np.random.default_rng(20260721)
    points = np.column_stack((
        rng.uniform(-4.5, 4.5, 1300),
        rng.uniform(-3.4, 3.4, 1300),
        rng.uniform(5.0, 16.0, 1300),
    ))
    colors = rng.integers(60, 230, (len(points), 3), dtype=np.uint8)
    focal = 430.0
    try:
        for index in range(frame_count):
            frame = np.full((height, width, 3), (42, 68, 92), dtype=np.uint8)
            camera_x = (index - frame_count / 2) * 0.045
            camera_y = np.sin(index / 21) * 0.055
            camera_z = index * 0.006
            projected = points.copy()
            projected[:, 0] -= camera_x
            projected[:, 1] -= camera_y
            projected[:, 2] -= camera_z
            xs = focal * projected[:, 0] / projected[:, 2] + width / 2
            ys = focal * projected[:, 1] / projected[:, 2] + height / 2
            for point_index, (x, y) in enumerate(zip(xs, ys)):
                if 3 <= x < width - 3 and 3 <= y < height - 3:
                    radius = int(np.clip(6.5 / projected[point_index, 2] * 7, 1, 4))
                    color = tuple(int(value) for value in colors[point_index])
                    cv2.circle(frame, (int(x), int(y)), radius, color, -1, lineType=cv2.LINE_AA)
            cv2.putText(frame, "synthetic geometry validation", (12, height - 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (190, 190, 190), 1, cv2.LINE_AA)
            writer.write(frame)
    finally:
        writer.release()


def main() -> None:
    with TemporaryDirectory() as temporary:
        video = Path(temporary) / "synthetic_parallax.mp4"
        make_parallax_video(video)
        inspection = inspect_video(video, sample_count=8)
        result = reconstruct_sparse_point_cloud(
            video,
            max_frames=36,
            quality_gate=inspection["reconstruction_quality"],
        )
        assert result["point_count"] >= 180
        assert result["accepted_pairs"] >= 3
        assert len(result["camera_trajectory"]) >= 2
        assert result["metric_scale_available"] is False
        assert all({"source_frame_index", "source_timestamp_ms", "source_pixel_x", "source_pixel_y"} <= point.keys() for point in result["points"])
        preprocessing = result.get("feature_preprocessing")
        assert isinstance(preprocessing, dict)
        assert preprocessing.get("state") == "view_and_specular_feature_mask_applied"
        assert int(preprocessing.get("input_frame_count") or 0) >= result["frame_count_used"]
        print(json.dumps({
            "inspection": {
                "duration_ms": inspection["duration_ms"],
                "quality_state": inspection["reconstruction_quality"]["state"],
                "keyframes": len(inspection["keyframes"]),
            },
            "reconstruction": {
                "point_count": result["point_count"],
                "accepted_pairs": result["accepted_pairs"],
                "frame_count_used": result["frame_count_used"],
                "traceable_points": len(result["points"]),
                "trajectory_points": len(result["camera_trajectory"]),
                "metric_scale_available": result["metric_scale_available"],
                "feature_preprocessing": {
                    "input_frame_count": preprocessing["input_frame_count"],
                    "mean_specular_pixel_ratio": preprocessing["mean_specular_pixel_ratio"],
                    "mean_masked_feature_pixel_ratio": preprocessing["mean_masked_feature_pixel_ratio"],
                },
            },
        }, ensure_ascii=False))


if __name__ == "__main__":
    main()
