"""Audit a doctor-confirmed ImageFolder dataset before multi-class training."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dataset_quality_audit import audit_doctor_confirmed_dataset, build_dataset_audit_report
from src.training_dataset_builder import default_doctor_dataset_root


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit doctor-confirmed multi-class dataset quality.")
    parser.add_argument("--root", default=str(ROOT), help="Project root used when --data is omitted.")
    parser.add_argument("--data", default="", help="Prepared dataset root. Defaults to runtime/doctor_confirmed_datasets/endoscopy_multiclass.")
    parser.add_argument("--json", default=str(ROOT / "outputs" / "doctor_dataset_quality_audit.json"))
    parser.add_argument("--markdown", default=str(ROOT / "outputs" / "doctor_dataset_quality_audit.md"))
    parser.add_argument("--min-total-per-class", type=int, default=300)
    parser.add_argument("--min-val-per-class", type=int, default=30)
    parser.add_argument("--min-test-per-class", type=int, default=30)
    parser.add_argument("--min-metadata-completeness", type=float, default=0.85)
    parser.add_argument("--strict", action="store_true", help="Return non-zero when the audit does not pass.")
    args = parser.parse_args()

    project_root = Path(args.root)
    data_root = Path(args.data) if args.data else default_doctor_dataset_root(project_root)
    result = audit_doctor_confirmed_dataset(
        data_root,
        min_total_per_class=args.min_total_per_class,
        min_val_per_class=args.min_val_per_class,
        min_test_per_class=args.min_test_per_class,
        min_metadata_completeness=args.min_metadata_completeness,
    )
    text = json.dumps(result, ensure_ascii=False, indent=2)
    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    markdown = Path(args.markdown)
    markdown.parent.mkdir(parents=True, exist_ok=True)
    markdown.write_text(build_dataset_audit_report(result), encoding="utf-8")
    print(text)
    print(f"markdown={markdown}")
    return 1 if args.strict and not result["passed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
