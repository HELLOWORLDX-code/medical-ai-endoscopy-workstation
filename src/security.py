"""Privacy and governance helpers."""

from __future__ import annotations

import re

import pandas as pd


DIRECT_IDENTIFIER_COLUMNS = {
    "name",
    "姓名",
    "patient_name",
    "phone",
    "手机号",
    "手机号码",
    "telephone",
    "email",
    "邮箱",
    "id_card",
    "身份证",
    "身份证号",
    "address",
    "住址",
    "地址",
    "住院号",
    "门诊号",
    "病案号",
    "medical_record_number",
    "mrn",
}


def detect_identifier_columns(df: pd.DataFrame) -> list[str]:
    lowered = {str(c).strip().lower(): c for c in df.columns}
    found: list[str] = []
    for key in DIRECT_IDENTIFIER_COLUMNS:
        if key.lower() in lowered:
            found.append(str(lowered[key.lower()]))

    pattern = re.compile(
        r"(name|phone|mobile|email|address|id.?card|mrn|姓名|电话|手机|邮箱|身份证|住址|地址|住院|门诊|病案)",
        re.I,
    )
    for column in df.columns:
        column_name = str(column)
        if pattern.search(column_name) and column_name not in found:
            found.append(column_name)
    return found


def deidentify_table(df: pd.DataFrame) -> pd.DataFrame:
    identifiers = detect_identifier_columns(df)
    if identifiers:
        return df.drop(columns=identifiers)
    return df.copy()
