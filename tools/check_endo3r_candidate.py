"""Inspect an isolated official Endo3R candidate package before research use."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.endo3r_candidate_preflight import write_endo3r_preflight  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Preflight an official Endo3R research package without running model code.")
    parser.add_argument("--package-root", type=Path, required=True, help="Isolated package folder containing source/ and checkpoints/.")
    parser.add_argument("--output", type=Path, help="Optional JSON output below the package folder.")
    args = parser.parse_args()
    try:
        result = write_endo3r_preflight(args.package_root, args.output)
    except (OSError, ValueError) as exc:
        print(json.dumps({"state": "research_preflight_error", "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"state": result["state"], "blockers": result["blockers"], "next_step": result["next_step"]}, ensure_ascii=False))
    return 0 if result["state"] == "research_preflight_ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
