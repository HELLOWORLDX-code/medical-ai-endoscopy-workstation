"""Run the local video quality gate and record its reconstruction decision.

This is a validation utility for public research samples or separately
authorized, de-identified videos.  It never creates a patient mesh.  When the
quality gate rejects a video, that rejection is written as the expected result
instead of being hidden behind a placeholder 3D view.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.reconstruction_service import reconstruct_sparse_point_cloud
from backend_api.video_service import VideoServiceError, inspect_video


def validate_video_geometry_gate(video: Path, output_dir: Path) -> dict[str, Any]:
    """Inspect a video and verify that the reconstruction gate is enforced."""
    source = video.expanduser().resolve()
    destination = output_dir.expanduser().resolve()
    if not source.is_file():
        raise ValueError("video must be an existing file")
    destination.mkdir(parents=True, exist_ok=True)

    inspection = inspect_video(source, sample_count=8)
    quality = dict(inspection["reconstruction_quality"])
    inspection_path = destination / "video_inspection.json"
    inspection_path.write_text(json.dumps(inspection, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    attempt: dict[str, Any]
    try:
        result = reconstruct_sparse_point_cloud(source, quality_gate=quality)
    except VideoServiceError as exc:
        attempt = {
            "state": "blocked_as_expected" if quality.get("state") == "not_reconstructable" else "reconstruction_blocked",
            "quality_state": quality.get("state"),
            "error_code": exc.code,
            "retryable": exc.retryable,
            "mesh_generated": False,
        }
    else:
        attempt = {
            "state": "relative_sparse_map_generated",
            "quality_state": quality.get("state"),
            "point_count": result.get("point_count"),
            "mesh_generated": False,
            "clinical_scope": result.get("clinical_scope"),
        }
    attempt["notice"] = "AI结果仅供医生复核参考，不作为独立诊断结论。"
    attempt["source_file_name"] = source.name
    attempt_path = destination / "reconstruction_gate_attempt.json"
    attempt_path.write_text(json.dumps(attempt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "inspection_path": str(inspection_path),
        "attempt_path": str(attempt_path),
        "quality_state": quality.get("state"),
        "attempt": attempt,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate the local video geometry quality gate without creating a mesh.")
    parser.add_argument("--video", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = validate_video_geometry_gate(args.video, args.output_dir)
    except (OSError, ValueError, VideoServiceError) as exc:
        print(json.dumps({"state": "validation_failed", "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
