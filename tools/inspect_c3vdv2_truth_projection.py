"""Inspect a research-only C3VD/C3VDv2 truth projection.

This command prints metadata only. It intentionally does not write a patient
artifact, create a mesh, or enable the desktop application's mesh capability.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.c3vdv2_truth_projection import (  # noqa: E402
    C3VDv2TruthProjectionError,
    project_registered_truth_frame,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check whether a C3VD research projection is admitted; unverified pose data is refused.")
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--intrinsics", type=Path, required=True)
    parser.add_argument("--frame-index", type=int, required=True)
    parser.add_argument("--expected-archive-md5")
    parser.add_argument("--expected-intrinsics-sha256")
    parser.add_argument("--stride", type=int, default=8)
    args = parser.parse_args()
    try:
        result = project_registered_truth_frame(
            args.archive,
            args.intrinsics,
            args.frame_index,
            expected_archive_md5=args.expected_archive_md5,
            expected_intrinsics_sha256=args.expected_intrinsics_sha256,
            stride=args.stride,
        ).public_dict()
    except (C3VDv2TruthProjectionError, OSError) as exc:
        print(json.dumps({"projected": False, "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"projected": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
