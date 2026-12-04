"""Bounded local extraction for user-selected reference documents."""

from __future__ import annotations

from pathlib import Path
from typing import Any


MAX_EXTRACTED_CHARACTERS = 40_000
MAX_SPREADSHEET_ROWS = 500
MAX_SPREADSHEET_COLUMNS = 50
MAX_WORKSHEETS = 10


def extract_document_text(path: Path) -> dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md", ".json", ".csv"}:
        raw_text = _read_text(path)
        kind = "text"
    elif suffix == ".docx":
        raw_text = _read_docx(path)
        kind = "word"
    elif suffix == ".xlsx":
        raw_text = _read_xlsx(path)
        kind = "spreadsheet"
    else:
        raise ValueError("该文件格式不支持本地文字提取。")
    normalized = _normalize(raw_text)
    if len(normalized) < 2:
        raise ValueError("文件中没有读取到可用文字。")
    return {
        "file_name": path.name,
        "document_kind": kind,
        "text": normalized[:MAX_EXTRACTED_CHARACTERS],
        "truncated": len(normalized) > MAX_EXTRACTED_CHARACTERS,
        "character_count": min(len(normalized), MAX_EXTRACTED_CHARACTERS),
    }


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("文本编码无法识别，请另存为 UTF-8 后重试。")


def _read_docx(path: Path) -> str:
    from docx import Document

    document = Document(path)
    blocks = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables[:20]:
        for row in table.rows[:MAX_SPREADSHEET_ROWS]:
            values = [cell.text.strip() for cell in row.cells[:MAX_SPREADSHEET_COLUMNS]]
            if any(values):
                blocks.append(" | ".join(values))
    return "\n".join(blocks)


def _read_xlsx(path: Path) -> str:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    blocks: list[str] = []
    try:
        for sheet in workbook.worksheets[:MAX_WORKSHEETS]:
            blocks.append(f"工作表：{sheet.title}")
            for row in sheet.iter_rows(
                min_row=1,
                max_row=min(sheet.max_row or 1, MAX_SPREADSHEET_ROWS),
                max_col=min(sheet.max_column or 1, MAX_SPREADSHEET_COLUMNS),
                values_only=True,
            ):
                values = [str(value).strip() if value is not None else "" for value in row]
                if any(values):
                    blocks.append(" | ".join(values))
    finally:
        workbook.close()
    return "\n".join(blocks)


def _normalize(text: str) -> str:
    return "\n".join(line.strip() for line in text.replace("\x00", "").splitlines() if line.strip())
