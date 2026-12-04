"""Check C3VDv2 truth-frame admission without making a mesh.

Usage:
  python tools/inspect_c3vdv2_truth_frame.py --archive D:\\research\\c3vd.zip --expected-md5 ... --frame-index 0
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.c3vdv2_study_bundle import C3VDv2BundleError, load_registered_truth_frame  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="检查一帧 C3VDv2 RGB、深度与位姿真值（研究用途，不生成网格）")
    parser.add_argument("--archive", type=Path, required=True, help="已从 C3VDv2 官方页面下载的 registered video ZIP")
    parser.add_argument("--expected-md5", required=True, help="官方文件页显示的 MD5")
    parser.add_argument("--frame-index", type=int, required=True, help="从零开始的 RGB/深度/位姿帧序号")
    parser.description = "Check whether a C3VDv2 truth frame is admitted; unverified poses are refused."
    args = parser.parse_args()
    try:
        result = load_registered_truth_frame(
            args.archive,
            args.frame_index,
            expected_md5=args.expected_md5,
        ).public_dict()
    except (C3VDv2BundleError, OSError) as exc:
        print(json.dumps({"inspected": False, "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"inspected": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
