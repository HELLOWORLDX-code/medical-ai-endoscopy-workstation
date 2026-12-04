"""Register C3VDv2 omnidirectional camera intrinsics for research audit."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.c3vdv2_camera_calibration import C3VDv2CalibrationError, register_camera_intrinsics  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="登记 C3VDv2 全向相机参数（研究用途，不启用反投影或网格）")
    parser.add_argument("--source", type=Path, required=True, help="官方 C3VDv2 下载的 camera_intrinsics.txt")
    parser.add_argument("--expected-sha256", required=True, help="本地核验后的 SHA-256")
    parser.add_argument("--output", type=Path, required=True, help="本地相机参数登记 JSON 输出路径")
    args = parser.parse_args()
    try:
        record = register_camera_intrinsics(args.source, args.output, expected_sha256=args.expected_sha256)
    except (C3VDv2CalibrationError, OSError) as exc:
        print(json.dumps({"registered": False, "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"registered": True, **record}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
