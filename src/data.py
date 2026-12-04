"""Data utilities for the Xinjiang GERD auxiliary assessment software.

The built-in demonstration dataset is synthetic and China-centered for workflow
testing. Replace it with institution-approved, de-identified Xinjiang clinical
datasets before formal validation or deployment.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Tuple
import numpy as np
import pandas as pd

FEATURE_COLUMNS = [
    "age",
    "bmi",
    "heartburn_score",
    "regurgitation_score",
    "chest_pain_score",
    "cough_score",
    "ppi_response",
    "de_meester_score",
    "acid_exposure_time",
    "reflux_episodes",
    "les_pressure",
    "hiatal_hernia_cm",
    "esophagitis_grade",
    "mucosal_break_area",
    "motility_index",
    "bolus_clearance_time",
    "mucosal_impedance",
    "proximal_reflux_ratio",
    "sleep_reflux_index",
]

TARGET_COLUMN = "gerd_label"
RISK_LEVEL_COLUMN = "risk_level"


@dataclass(frozen=True)
class SyntheticConfig:
    n_patients: int = 600
    random_state: int = 42


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def make_synthetic_patients(config: SyntheticConfig | None = None) -> pd.DataFrame:
    """Generate clinically inspired tabular patient data for demonstration mode.

    Labels are produced by a latent non-linear risk model for software workflow testing.
    """
    cfg = config or SyntheticConfig()
    rng = np.random.default_rng(cfg.random_state)
    n = cfg.n_patients

    age = rng.integers(18, 82, n)
    bmi = np.clip(rng.normal(25.5, 4.6, n), 16, 42)
    hiatal_hernia_cm = np.clip(rng.gamma(1.2, 0.9, n) - 0.25, 0, 6)
    les_pressure = np.clip(rng.normal(20, 6.5, n) - hiatal_hernia_cm * 1.5, 3, 38)
    motility_index = np.clip(rng.normal(0.72, 0.15, n) - 0.02 * hiatal_hernia_cm, 0.15, 1.0)
    ppi_response = np.clip(rng.beta(4.2, 2.2, n), 0, 1)

    latent = (
        -2.2
        + 0.035 * (age - 45)
        + 0.11 * (bmi - 24)
        + 0.65 * hiatal_hernia_cm
        - 0.085 * les_pressure
        - 1.6 * motility_index
        + rng.normal(0, 1.0, n)
    )
    risk = _sigmoid(latent)

    heartburn_score = np.clip(rng.normal(3.0 + 5.2 * risk, 1.2, n), 0, 10)
    regurgitation_score = np.clip(rng.normal(2.0 + 5.6 * risk, 1.3, n), 0, 10)
    chest_pain_score = np.clip(rng.normal(1.2 + 2.6 * risk, 1.4, n), 0, 10)
    cough_score = np.clip(rng.normal(1.0 + 2.9 * risk, 1.5, n), 0, 10)
    de_meester_score = np.clip(rng.lognormal(2.1 + 1.0 * risk, 0.45, n), 2, 95)
    acid_exposure_time = np.clip(rng.normal(2.0 + 10.5 * risk, 2.0, n), 0, 28)
    reflux_episodes = np.clip(rng.normal(18 + 82 * risk, 14, n), 0, 220)
    esophagitis_grade = np.clip(np.floor(rng.normal(0.2 + 2.6 * risk, 0.8, n)), 0, 4)
    mucosal_break_area = np.clip(rng.gamma(1.0 + 1.8 * risk, 9.0), 0, 80)
    bolus_clearance_time = np.clip(rng.normal(6 + 13 * (1 - motility_index) + 6 * risk, 2.2, n), 2, 40)
    mucosal_impedance = np.clip(rng.normal(2600 - 1100 * risk, 260, n), 600, 3800)
    proximal_reflux_ratio = np.clip(rng.normal(0.12 + 0.45 * risk, 0.12, n), 0, 1)
    sleep_reflux_index = np.clip(rng.normal(0.08 + 0.52 * risk, 0.14, n), 0, 1)

    label_prob = _sigmoid(
        -1.8
        + 0.055 * de_meester_score
        + 0.22 * acid_exposure_time
        + 0.023 * reflux_episodes
        + 0.72 * hiatal_hernia_cm
        - 0.11 * les_pressure
        + 0.27 * heartburn_score
        + 0.32 * regurgitation_score
        + 0.75 * esophagitis_grade
        - 0.0011 * mucosal_impedance
        + rng.normal(0, 0.45, n)
    )
    gerd_label = rng.binomial(1, label_prob)

    df = pd.DataFrame(
        {
            "patient_id": [f"XJ-CASE-{i + 1:04d}" for i in range(n)],
            "age": age,
            "bmi": np.round(bmi, 1),
            "heartburn_score": np.round(heartburn_score, 1),
            "regurgitation_score": np.round(regurgitation_score, 1),
            "chest_pain_score": np.round(chest_pain_score, 1),
            "cough_score": np.round(cough_score, 1),
            "ppi_response": np.round(ppi_response, 2),
            "de_meester_score": np.round(de_meester_score, 1),
            "acid_exposure_time": np.round(acid_exposure_time, 1),
            "reflux_episodes": np.round(reflux_episodes).astype(int),
            "les_pressure": np.round(les_pressure, 1),
            "hiatal_hernia_cm": np.round(hiatal_hernia_cm, 1),
            "esophagitis_grade": esophagitis_grade.astype(int),
            "mucosal_break_area": np.round(mucosal_break_area, 1),
            "motility_index": np.round(motility_index, 2),
            "bolus_clearance_time": np.round(bolus_clearance_time, 1),
            "mucosal_impedance": np.round(mucosal_impedance).astype(int),
            "proximal_reflux_ratio": np.round(proximal_reflux_ratio, 2),
            "sleep_reflux_index": np.round(sleep_reflux_index, 2),
            TARGET_COLUMN: gerd_label,
        }
    )
    df[RISK_LEVEL_COLUMN] = pd.cut(
        label_prob,
        bins=[-np.inf, 0.35, 0.65, np.inf],
        labels=["低风险", "中风险", "高风险"],
    ).astype(str)
    return df


def validate_patient_table(df: pd.DataFrame, require_target: bool = False) -> Tuple[bool, list[str]]:
    missing = [c for c in FEATURE_COLUMNS if c not in df.columns]
    if require_target and TARGET_COLUMN not in df.columns:
        missing.append(TARGET_COLUMN)
    if missing:
        return False, missing
    return True, []


def default_patient_case(df: pd.DataFrame | None = None) -> dict:
    table = df if df is not None and not df.empty else make_synthetic_patients(SyntheticConfig(n_patients=1))
    row = table.iloc[0]
    return {c: float(row[c]) for c in FEATURE_COLUMNS}
