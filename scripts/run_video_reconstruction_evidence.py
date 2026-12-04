"""Read-only evidence runner for a local continuous-video reconstruction check."""

from __future__ import annotations

import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.reconstruction_service import reconstruct_sparse_point_cloud
from backend_api.video_service import VideoServiceError, inspect_video


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: run_video_reconstruction_evidence.py <local-video>")
    source = Path(sys.argv[1]).resolve()
    if not source.is_file():
        raise SystemExit("The requested local video does not exist.")
    inspection = inspect_video(source, sample_count=8)
    output: dict[str, object] = {
        "file_name": source.name,
        "inspection": {
            "duration_ms": inspection["duration_ms"],
            "resolution": [inspection["width"], inspection["height"]],
            "quality": inspection["reconstruction_quality"],
            "keyframe_quality": [frame["quality"] for frame in inspection["keyframes"]],
        },
    }
    if inspection["reconstruction_quality"]["state"] == "not_reconstructable":
        output["reconstruction"] = {"state": "blocked", "reason": inspection["reconstruction_quality"]["message"]}
    else:
        try:
            result = reconstruct_sparse_point_cloud(
                source,
                max_frames=36,
                quality_gate=inspection["reconstruction_quality"],
            )
            output["reconstruction"] = {
                "state": "completed",
                "point_count": result["point_count"],
                "accepted_pairs": result["accepted_pairs"],
                "traceable_points": sum("source_frame_index" in point for point in result["points"]),
                "trajectory_points": len(result["camera_trajectory"]),
                "metric_scale_available": result["metric_scale_available"],
                "quality_message": result["quality_message"],
            }
        except VideoServiceError as exc:
            output["reconstruction"] = {"state": "rejected", "code": exc.code, "reason": exc.message, "retryable": exc.retryable}
    print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    main()
