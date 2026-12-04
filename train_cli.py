from __future__ import annotations

import argparse
from pathlib import Path
import pandas as pd

from src.data import SyntheticConfig, make_synthetic_patients, validate_patient_table
from src.model import save_bundle, train_model


def main() -> None:
    parser = argparse.ArgumentParser(description="Train GERD auxiliary diagnosis model")
    parser.add_argument("--csv", type=str, default="", help="CSV with feature columns and gerd_label. If omitted, synthetic data are used.")
    parser.add_argument("--n", type=int, default=600, help="Synthetic patient count")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=str, default="models/gerd_model", help="Output path prefix")
    args = parser.parse_args()

    if args.csv:
        df = pd.read_csv(args.csv)
        ok, missing = validate_patient_table(df, require_target=True)
        if not ok:
            raise ValueError(f"Missing columns: {missing}")
    else:
        df = make_synthetic_patients(SyntheticConfig(n_patients=args.n, random_state=args.seed))
        Path("demo_data").mkdir(exist_ok=True)
        df.to_csv("demo_data/synthetic_gerd_patients.csv", index=False)

    bundle = train_model(df, random_state=args.seed)
    save_bundle(bundle, args.out)
    print("Training finished")
    print(bundle.metrics)
    print(bundle.feature_importance.head(10))


if __name__ == "__main__":
    main()
