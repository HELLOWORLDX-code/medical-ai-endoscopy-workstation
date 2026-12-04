"""Input/output helpers for user supplied data files."""

from __future__ import annotations

from io import BytesIO
from typing import BinaryIO

import pandas as pd


CSV_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "gbk")


def read_csv_robust(source: bytes | bytearray | BinaryIO, **kwargs) -> pd.DataFrame:
    """Read a CSV file using common UTF and Chinese Windows encodings.

    Streamlit uploads often arrive as bytes-like objects, while CLI and tests may
    pass file handles. This helper retries likely encodings and raises a compact
    ValueError when none work.
    """
    if isinstance(source, (bytes, bytearray)):
        raw = bytes(source)
    else:
        raw = source.read()
        if isinstance(raw, str):
            raw = raw.encode("utf-8")

    errors: list[str] = []
    for encoding in CSV_ENCODINGS:
        try:
            return pd.read_csv(BytesIO(raw), encoding=encoding, **kwargs)
        except UnicodeDecodeError as exc:
            errors.append(f"{encoding}: {exc}")
        except pd.errors.ParserError:
            raise
    raise ValueError("无法识别CSV文件编码，请另存为UTF-8或GBK后重试。")
