"""Run a model-agnostic C3VDv2 depth/pose candidate evaluation.

The input manifest points at a checksum-verified public research archive and
relative NPZ prediction files. This command writes a research report only; it
does not install a model or change desktop mesh capability.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.c3vdv2_candidate_benchmark import (  # noqa: E402
    C3VDv2CandidateBenchmarkError,
    evaluate_c3vdv2_candidate_manifest,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate depth/pose NPZ outputs against verified C3VDv2 truth.")
    parser.add_argument("--input", type=Path, required=True, help="Candidate manifest JSON")
    parser.add_argument("--output", type=Path, required=True, help="Research benchmark report JSON")
    args = parser.parse_args()
    try:
        result = evaluate_c3vdv2_candidate_manifest(args.input)
    except (C3VDv2CandidateBenchmarkError, OSError) as exc:
        print(json.dumps({"evaluated": False, "message": str(exc)}, ensure_ascii=False))
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"evaluated": True, "status": result["status"], "output": str(args.output.resolve())}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
