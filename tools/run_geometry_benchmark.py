"""Run a local, truth-labelled geometry benchmark for a candidate model.

Usage:
  python tools/run_geometry_benchmark.py --input path\\to\\geometry_benchmark.json --output outputs\\geometry_benchmark.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend_api.geometry_benchmark import GeometryBenchmarkError, evaluate_geometry_file  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="离线评估带几何真值的内镜深度/位姿候选模型")
    parser.add_argument("--input", required=True, type=Path, help="包含预测和独立真值对应关系的 JSON 文件")
    parser.add_argument("--output", required=True, type=Path, help="本地 JSON 评估报告输出位置")
    args = parser.parse_args()
    try:
        report = evaluate_geometry_file(args.input, args.output)
    except GeometryBenchmarkError as exc:
        print(json.dumps({"passed": False, "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"passed": report["status"] == "research_evidence_ready", **report}, ensure_ascii=False))
    return 0 if report["status"] == "research_evidence_ready" else 3


if __name__ == "__main__":
    raise SystemExit(main())
