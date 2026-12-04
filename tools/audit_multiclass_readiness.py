"""Audit multi-class classifier readiness gates.

This script is meant for release and competition checks. It does not train a
model; it reads the saved metrics and explains whether the model is still a
pilot or ready for doctor-supervised validation.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.model_readiness import assess_multiclass_readiness, load_metrics_file


def main() -> int:
    parser = argparse.ArgumentParser(description="检查多病种分类模型准入状态")
    parser.add_argument("--metrics", default=str(ROOT / "models" / "endoscopy_multiclass.metrics.json"))
    parser.add_argument("--json", default=str(ROOT / "outputs" / "multiclass_readiness_audit.json"))
    parser.add_argument("--min-support-per-class", type=int, default=300)
    parser.add_argument("--min-accuracy", type=float, default=0.85)
    parser.add_argument("--min-recall", type=float, default=0.80)
    parser.add_argument("--min-high-risk-recall", type=float, default=0.90)
    parser.add_argument("--min-low-quality-recall", type=float, default=0.85)
    parser.add_argument("--strict", action="store_true", help="准入未通过时返回非0退出码")
    args = parser.parse_args()

    metrics = load_metrics_file(args.metrics)
    result = assess_multiclass_readiness(
        metrics,
        min_support_per_class=args.min_support_per_class,
        min_accuracy=args.min_accuracy,
        min_recall=args.min_recall,
        min_high_risk_recall=args.min_high_risk_recall,
        min_low_quality_recall=args.min_low_quality_recall,
    )
    result["metrics_path"] = str(Path(args.metrics))

    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if args.strict and not result["passed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
