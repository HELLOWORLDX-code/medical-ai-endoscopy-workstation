"""Register a manually downloaded official C3VDv2 truth bundle for research."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

# Allow the documented `python tools\\...py` command to import project modules.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.c3vdv2_study_bundle import C3VDv2BundleError, register_study_bundle


def main() -> int:
    parser = argparse.ArgumentParser(description="登记 C3VDv2 像素真值研究压缩包（不解压、不进入临床病例库）")
    parser.add_argument("--archive", type=Path, required=True, help="从 C3VDv2 官方页面下载的 registered video ZIP")
    parser.add_argument("--expected-md5", required=True, help="官方文件页显示的 MD5")
    parser.add_argument("--output", type=Path, required=True, help="研究登记 JSON 输出路径")
    args = parser.parse_args()
    try:
        record = register_study_bundle(args.archive, args.output, expected_md5=args.expected_md5)
    except (C3VDv2BundleError, OSError) as exc:
        print(json.dumps({"registered": False, "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"registered": True, **record}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
