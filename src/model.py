"""Model utilities for GERD auxiliary assessment software."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Dict, Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier, VotingClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.metrics import accuracy_score, f1_score, roc_auc_score, classification_report
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .data import FEATURE_COLUMNS, TARGET_COLUMN


@dataclass
class ModelBundle:
    pipeline: Pipeline
    metrics: Dict[str, Any]
    feature_importance: pd.DataFrame


def build_pipeline(random_state: int = 42) -> Pipeline:
    numeric_transformer = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
        ]
    )
    preprocessor = ColumnTransformer(
        transformers=[("num", numeric_transformer, FEATURE_COLUMNS)],
        remainder="drop",
    )
    rf = RandomForestClassifier(
        n_estimators=220,
        max_depth=8,
        min_samples_leaf=4,
        class_weight="balanced_subsample",
        random_state=random_state,
        n_jobs=-1,
    )
    gb = GradientBoostingClassifier(random_state=random_state)
    voting = VotingClassifier(
        estimators=[("rf", rf), ("gb", gb)],
        voting="soft",
        weights=[0.55, 0.45],
    )
    return Pipeline(steps=[("preprocess", preprocessor), ("model", voting)])


def train_model(df: pd.DataFrame, random_state: int = 42) -> ModelBundle:
    X = df[FEATURE_COLUMNS]
    y = df[TARGET_COLUMN].astype(int)
    X_train, X_test, y_train, y_test = train_test_split(
        X,
        y,
        test_size=0.24,
        stratify=y,
        random_state=random_state,
    )
    pipeline = build_pipeline(random_state=random_state)
    pipeline.fit(X_train, y_train)

    y_pred = pipeline.predict(X_test)
    y_proba = pipeline.predict_proba(X_test)[:, 1]
    metrics: Dict[str, Any] = {
        "accuracy": round(float(accuracy_score(y_test, y_pred)), 3),
        "f1": round(float(f1_score(y_test, y_pred)), 3),
        "roc_auc": round(float(roc_auc_score(y_test, y_proba)), 3),
        "n_train": int(len(X_train)),
        "n_test": int(len(X_test)),
        "positive_rate": round(float(y.mean()), 3),
        "classification_report": classification_report(y_test, y_pred, output_dict=True),
    }
    importance = permutation_importance(
        pipeline,
        X_test,
        y_test,
        n_repeats=8,
        random_state=random_state,
        scoring="roc_auc",
    )
    feature_importance = (
        pd.DataFrame({"feature": FEATURE_COLUMNS, "importance": importance.importances_mean})
        .sort_values("importance", ascending=False)
        .reset_index(drop=True)
    )
    return ModelBundle(pipeline=pipeline, metrics=metrics, feature_importance=feature_importance)


def predict_patient(bundle: ModelBundle | Pipeline, patient_features: dict | pd.DataFrame) -> Dict[str, Any]:
    pipeline = bundle.pipeline if isinstance(bundle, ModelBundle) else bundle
    row = pd.DataFrame([patient_features]) if isinstance(patient_features, dict) else patient_features
    row = row[FEATURE_COLUMNS]
    proba = float(pipeline.predict_proba(row)[:, 1][0])
    label = int(proba >= 0.5)
    risk_level = "低风险" if proba < 0.35 else "中风险" if proba < 0.65 else "高风险"
    confidence = "较低" if 0.42 <= proba <= 0.58 else "中等" if 0.30 <= proba <= 0.75 else "较高"
    return {
        "probability": round(proba, 4),
        "prediction": label,
        "risk_level": risk_level,
        "confidence": confidence,
    }


def clinical_feature_flags(patient: dict) -> list[str]:
    flags: list[str] = []
    if patient.get("de_meester_score", 0) >= 14.7:
        flags.append("DeMeester 评分升高")
    if patient.get("acid_exposure_time", 0) >= 6:
        flags.append("酸暴露时间偏高")
    if patient.get("reflux_episodes", 0) >= 80:
        flags.append("反流次数较多")
    if patient.get("les_pressure", 99) <= 10:
        flags.append("LES 压力偏低")
    if patient.get("hiatal_hernia_cm", 0) >= 2:
        flags.append("疑似/存在食管裂孔疝因素")
    if patient.get("esophagitis_grade", 0) >= 2:
        flags.append("内镜炎症分级较高")
    if patient.get("mucosal_impedance", 9999) <= 1600:
        flags.append("黏膜阻抗降低")
    if patient.get("sleep_reflux_index", 0) >= 0.5:
        flags.append("夜间反流指标偏高")
    return flags or ["暂无明显单项高危信号，需结合病史、检查和医生判断"]


def save_bundle(bundle: ModelBundle, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle.pipeline, path.with_suffix(".joblib"))
    path.with_suffix(".metrics.json").write_text(json.dumps(bundle.metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    bundle.feature_importance.to_csv(path.with_suffix(".importance.csv"), index=False)
