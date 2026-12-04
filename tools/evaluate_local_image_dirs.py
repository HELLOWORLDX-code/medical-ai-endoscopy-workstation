"""Evaluate YOLO detection on local image folders.

This is a lightweight smoke evaluator for user-provided test folders. It does
not require ground-truth labels; it reports detection counts and confidences so
we can quickly spot threshold or packaging problems.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.batch_validation import build_validation_report, evaluate_folder, summarize_rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate local image folders with the YOLO detector.")
    parser.add_argument("folders", nargs="+", help="Image folders to evaluate.")
    parser.add_argument("--limit", type=int, default=5, help="Max images per folder.")
    parser.add_argument("--mode", default="默认模式", choices=["敏感模式", "默认模式", "保守模式"])
    parser.add_argument("--csv", default="outputs/local_image_dir_eval.csv", help="CSV output path.")
    parser.add_argument("--report", default="", help="Markdown report output path. Defaults to CSV path with .md suffix.")
    args = parser.parse_args()

    rows: list[dict[str, object]] = []
    for folder_text in args.folders:
        rows.extend(evaluate_folder(folder_text, args.mode, args.limit))

    out = Path(args.csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["folder", "image", "status", "findings", "max_confidence", "risk_summary", "reason", "result_image", "json"])
        writer.writeheader()
        writer.writerows(rows)
    report_path = Path(args.report) if args.report else out.with_suffix(".md")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(build_validation_report(rows, mode=args.mode, limit=args.limit), encoding="utf-8")

    print(f"saved={out}")
    print(f"report={report_path}")
    for folder in sorted({str(row["folder"]) for row in rows}):
        folder_rows = [row for row in rows if row["folder"] == folder]
        summary = summarize_rows(folder_rows)
        if not summary["image_count"]:
            print(f"{folder}: no ok rows")
            continue
        print(
            f"{folder}: images={summary['image_count']} "
            f"detected_images={summary['detected_image_count']} "
            f"avg_max_conf={summary['avg_max_confidence']:.3f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
