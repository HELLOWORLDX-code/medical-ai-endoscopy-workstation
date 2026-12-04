"""Convert uploaded report/image analysis into a structured case-library row."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict

import pandas as pd

from .data import FEATURE_COLUMNS, TARGET_COLUMN


def _unit(seed: str, index: int) -> float:
    digest = hashlib.sha256(f"{seed}:{index}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "little") / 0xFFFFFFFF


def _jitter(seed: str, index: int, amount: float) -> float:
    return (_unit(seed, index) - 0.5) * 2 * amount


def _clip(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def parse_age_from_report_text(report_text: str | None, fallback: int = 50) -> int:
    text = report_text or ""
    match = re.search(r"(\d{1,3})\s*岁", text)
    if match:
        return int(_clip(float(match.group(1)), 18, 90))
    match = re.search(r"年龄[:：]?\s*(\d{1,3})", text)
    if match:
        return int(_clip(float(match.group(1)), 18, 90))
    return fallback


def label_severity(label: str | None, descriptors: Dict[str, float]) -> str:
    label = label or ""
    if any(term in label for term in ("肿瘤", "占位", "活检", "静脉曲张", "Barrett")):
        return "specialist"
    if any(term in label for term in ("出血", "溃疡", "糜烂", "重度", "中度")):
        return "high"
    if any(term in label for term in ("正常", "轻度")):
        return "low"
    content_area = float(descriptors.get("color_content_ratio", 0.0))
    content_red = float(descriptors.get("content_redness_ratio", descriptors.get("redness_ratio", 0.0)))
    content_white = float(descriptors.get("content_white_patch_ratio", descriptors.get("white_patch_ratio", 0.0)))
    content_dark = float(descriptors.get("content_dark_lumen_ratio", descriptors.get("dark_lumen_ratio", 0.0)))
    if content_area >= 0.012 and (content_red >= 0.24 or content_white >= 0.16 or content_dark >= 0.18):
        return "medium"
    return "unknown"


def build_case_from_image_analysis(
    *,
    file_name: str,
    report_text: str | None,
    predicted_label: str | None,
    descriptors: Dict[str, float],
    interpretation: Dict[str, Any],
    start_no: int,
) -> pd.DataFrame:
    """Create one de-identified structured case from an uploaded report/image."""
    text = (report_text or "").strip()
    seed = hashlib.sha256(f"{file_name}|{text}|{predicted_label}|{descriptors}".encode("utf-8")).hexdigest()
    severity = label_severity(predicted_label, descriptors)
    age = parse_age_from_report_text(text, fallback=int(42 + _unit(seed, 1) * 30))
    content_red = float(descriptors.get("content_redness_ratio", descriptors.get("redness_ratio", 0.0)))
    content_white = float(descriptors.get("content_white_patch_ratio", descriptors.get("white_patch_ratio", 0.0)))
    content_dark = float(descriptors.get("content_dark_lumen_ratio", descriptors.get("dark_lumen_ratio", 0.0)))
    content_texture = float(descriptors.get("content_texture_score", descriptors.get("texture_score", 0.0)))
    score = float(interpretation.get("combined_score", 25.0))

    if severity == "low":
        base = {
            "heartburn_score": 2.0,
            "regurgitation_score": 1.8,
            "chest_pain_score": 1.2,
            "cough_score": 1.0,
            "ppi_response": 0.72,
            "de_meester_score": 8.5,
            "acid_exposure_time": 2.8,
            "reflux_episodes": 22,
            "les_pressure": 23,
            "hiatal_hernia_cm": 0.4,
            "esophagitis_grade": 0,
            "mucosal_break_area": 2,
            "motility_index": 0.82,
            "bolus_clearance_time": 8,
            "mucosal_impedance": 2900,
            "proximal_reflux_ratio": 0.08,
            "sleep_reflux_index": 0.05,
            TARGET_COLUMN: 0,
        }
    elif severity in {"high", "specialist"}:
        base = {
            "heartburn_score": 6.8,
            "regurgitation_score": 6.3,
            "chest_pain_score": 3.8,
            "cough_score": 3.0,
            "ppi_response": 0.42,
            "de_meester_score": 32 + score * 0.35,
            "acid_exposure_time": 8.0 + score * 0.08,
            "reflux_episodes": 80 + score * 0.9,
            "les_pressure": 8.5,
            "hiatal_hernia_cm": 2.0,
            "esophagitis_grade": 3 if severity == "high" else 2,
            "mucosal_break_area": 25 + content_white * 80,
            "motility_index": 0.46,
            "bolus_clearance_time": 21,
            "mucosal_impedance": 1200,
            "proximal_reflux_ratio": 0.34,
            "sleep_reflux_index": 0.24,
            TARGET_COLUMN: 1,
        }
    elif severity == "medium":
        base = {
            "heartburn_score": 4.4,
            "regurgitation_score": 4.0,
            "chest_pain_score": 2.5,
            "cough_score": 2.0,
            "ppi_response": 0.58,
            "de_meester_score": 18 + score * 0.18,
            "acid_exposure_time": 5.2 + score * 0.04,
            "reflux_episodes": 48 + score * 0.45,
            "les_pressure": 14,
            "hiatal_hernia_cm": 1.2,
            "esophagitis_grade": 2,
            "mucosal_break_area": 12 + content_white * 55,
            "motility_index": 0.62,
            "bolus_clearance_time": 15,
            "mucosal_impedance": 1750,
            "proximal_reflux_ratio": 0.22,
            "sleep_reflux_index": 0.14,
            TARGET_COLUMN: 1,
        }
    else:
        base = {
            "heartburn_score": 3.2,
            "regurgitation_score": 2.8,
            "chest_pain_score": 1.8,
            "cough_score": 1.6,
            "ppi_response": 0.62,
            "de_meester_score": 12.0 + score * 0.10,
            "acid_exposure_time": 3.6 + score * 0.025,
            "reflux_episodes": 32 + score * 0.28,
            "les_pressure": 17,
            "hiatal_hernia_cm": 0.8,
            "esophagitis_grade": 1,
            "mucosal_break_area": 5 + content_white * 35,
            "motility_index": 0.72,
            "bolus_clearance_time": 11,
            "mucosal_impedance": 2350,
            "proximal_reflux_ratio": 0.14,
            "sleep_reflux_index": 0.09,
            TARGET_COLUMN: 0,
        }

    row: Dict[str, Any] = {
        "patient_id": f"XJ-IMG-{start_no:04d}",
        "case_sheet_no": f"BLD-{start_no:05d}",
        "case_source": "病历单图片导入",
        "case_sheet_summary": (
            f"图片病历单：{file_name}｜识别倾向：{predicted_label or '待人工判读'}｜"
            f"关注分：{score:.1f}/100｜"
            f"彩色小图区：红斑{content_red:.1%}、白斑/覆苔{content_white:.1%}、暗腔{content_dark:.1%}、纹理{content_texture:.3f}｜"
            f"报告文字：{text[:80] if text else '未填写'}"
        ),
        "source_file": file_name,
        "image_review_label": predicted_label or "待人工判读",
        "image_attention_score": round(score, 1),
    }
    row["age"] = age
    row["bmi"] = round(23.5 + _jitter(seed, 2, 3.2), 1)
    for idx, feature in enumerate(FEATURE_COLUMNS):
        if feature in row:
            continue
        value = float(base[feature])
        if feature in {"esophagitis_grade", "reflux_episodes"}:
            row[feature] = int(round(_clip(value + _jitter(seed, idx + 10, 3 if feature == "reflux_episodes" else 0.4), 0, 250)))
        elif feature == "mucosal_impedance":
            row[feature] = int(round(_clip(value + _jitter(seed, idx + 10, 220), 300, 4500)))
        elif feature == "motility_index":
            row[feature] = round(_clip(value + _jitter(seed, idx + 10, 0.07), 0, 1), 2)
        elif feature in {"proximal_reflux_ratio", "sleep_reflux_index", "ppi_response"}:
            row[feature] = round(_clip(value + _jitter(seed, idx + 10, 0.08), 0, 1), 2)
        else:
            row[feature] = round(_clip(value + _jitter(seed, idx + 10, max(0.2, value * 0.12)), 0, 200), 1)
    row[TARGET_COLUMN] = int(base[TARGET_COLUMN])
    return pd.DataFrame([row])
