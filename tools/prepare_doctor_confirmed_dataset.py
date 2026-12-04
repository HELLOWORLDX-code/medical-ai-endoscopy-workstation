"""Prepare train/val/test folders from doctor-confirmed review samples."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.training_dataset_builder import SplitConfig, default_doctor_dataset_root, prepare_doctor_confirmed_dataset


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare doctor-confirmed multi-class training dataset.")
    parser.add_argument("--root", default=str(ROOT), help="Project root.")
    parser.add_argument("--output", default="", help="Output dataset root. Defaults to runtime/doctor_confirmed_datasets/endoscopy_multiclass.")
    parser.add_argument("--train-ratio", type=float, default=0.7)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    parser.add_argument("--test-ratio", type=float, default=0.15)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--keep-existing", action="store_true", help="Do not clear the generated output folder first.")
    parser.add_argument("--json", default="", help="Optional path for summary JSON.")
    args = parser.parse_args()

    project_root = Path(args.root)
    output = Path(args.output) if args.output else default_doctor_dataset_root(project_root)
    summary = prepare_doctor_confirmed_dataset(
        root=project_root,
        output_root=output,
        split_config=SplitConfig(
            train_ratio=args.train_ratio,
            val_ratio=args.val_ratio,
            test_ratio=args.test_ratio,
            seed=args.seed,
        ),
        reset=not args.keep_existing,
    )
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    if args.json:
        json_path = Path(args.json)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
