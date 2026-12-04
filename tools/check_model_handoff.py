"""Generate model handoff checks for newly trained model artifacts."""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
import sys
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.model_handoff import assess_default_handoffs, assess_model_handoff, build_handoff_markdown


def _write_single(out_dir: Path, result: dict[str, Any]) -> dict[str, str]:
    kind = str(result.get("kind", "model"))
    json_path = out_dir / f"{kind}_handoff_check.json"
    md_path = out_dir / f"{kind}_handoff_check.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(build_handoff_markdown(result), encoding="utf-8")
    return {"json": str(json_path), "report": str(md_path)}


def main() -> int:
    parser = argparse.ArgumentParser(description="检查新训练模型是否可交接到新疆消化内镜AI工作站")
    parser.add_argument("--kind", choices=["yolo", "multiclass", "quality", "all"], default="all", help="模型类型")
    parser.add_argument("--checkpoint", help="候选 .pt 模型路径；不填则检查默认 models 路径")
    parser.add_argument("--metrics", help="候选 metrics JSON 路径；YOLO不需要")
    parser.add_argument("--out", default=str(ROOT / "outputs" / "model_handoff_check"), help="输出目录")
    args = parser.parse_args()

    out_dir = Path(args.out) / datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.kind == "all":
        results = assess_default_handoffs(ROOT)
    else:
        results = [
            assess_model_handoff(
                args.kind,
                root=ROOT,
                checkpoint=args.checkpoint,
                metrics=args.metrics,
            )
        ]

    artifacts = [_write_single(out_dir, result) for result in results]
    summary = {
        "passed": all(result.get("passed", False) for result in results),
        "output_dir": str(out_dir),
        "results": [
            {
                "kind": result.get("kind"),
                "status": result.get("status"),
                "passed": result.get("passed"),
                "target_relative_path": result.get("target_relative_path"),
                "findings": result.get("findings", []),
            }
            for result in results
        ],
        "artifacts": artifacts,
    }
    summary_path = out_dir / "model_handoff_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
