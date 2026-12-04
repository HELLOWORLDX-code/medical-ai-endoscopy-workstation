"""Render the preserved clinical report text into local PDF and DOCX files.

This module never creates clinical content. It only formats the TXT artifact
already produced by ``core.clinical_report`` so every export shares one source
of truth and one doctor-review binding.
"""

from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
import re
from typing import Any, Literal, Sequence
from uuid import uuid4


DocumentFormat = Literal["pdf", "docx"]
_SECTION = re.compile(r"^【.+】$")
_DISCLAIMER = "AI结果仅供医生复核参考，不作为独立诊断结论。"


class DocumentExportError(RuntimeError):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.code = "REPORT_EXPORT_UNAVAILABLE"
        self.message = message
        self.retryable = False


def export_report_document(
    report_format: DocumentFormat,
    source_txt: str | Path,
    output_dir: str | Path,
    visual_assets: Sequence[dict[str, Any]] | None = None,
    *,
    verified_text: str | None = None,
) -> dict[str, str]:
    """Create a binary report from the audited text snapshot, not a second disk read."""

    source = Path(source_txt).expanduser().resolve()
    destination = Path(output_dir).expanduser().resolve()
    if not source.is_file() or source.suffix.casefold() != ".txt":
        raise DocumentExportError("本地复核确认报告文本来源不存在，无法生成 PDF 或 Word。")
    destination.mkdir(parents=True, exist_ok=True)
    text = verified_text if isinstance(verified_text, str) else source.read_text(encoding="utf-8")
    if _DISCLAIMER not in text:
        raise DocumentExportError("本地复核确认报告缺少固定免责声明，已阻止导出。")
    output = destination / f"{source.stem}.{report_format}"
    temporary = destination / f".{source.stem}.{uuid4().hex}.tmp.{report_format}"
    try:
        if report_format == "pdf":
            _render_pdf(text, temporary, visual_assets or [])
        elif report_format == "docx":
            _render_docx(text, temporary, visual_assets or [])
        else:
            raise DocumentExportError("不支持的本地复核确认报告文档格式。")
        if not temporary.is_file() or temporary.stat().st_size <= 0:
            raise DocumentExportError("本地复核确认报告未生成有效内容。")
        os.replace(temporary, output)
        return {
            f"{report_format}_path": str(output),
            f"{report_format}_file_hash": _file_hash(output),
        }
    except DocumentExportError:
        raise
    except (ImportError, ModuleNotFoundError) as exc:
        raise DocumentExportError("本地复核确认报告导出组件未安装完整，请重新安装工作站。") from exc
    except Exception as exc:
        raise DocumentExportError("本地复核确认报告生成失败，请查看本机日志后重试。") from exc
    finally:
        temporary.unlink(missing_ok=True)


def _valid_visual_assets(assets: Sequence[dict[str, Any]]) -> list[tuple[str, Path]]:
    normalized: list[tuple[str, Path]] = []
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        path = asset.get("path")
        try:
            candidate = Path(path).resolve()
        except (TypeError, OSError, RuntimeError):
            continue
        if candidate.is_file() and candidate.suffix.casefold() in {".jpeg", ".jpg", ".png", ".webp"}:
            normalized.append((str(asset.get("label") or "影像证据"), candidate))
    return normalized


def _render_docx(text: str, output: Path, visual_assets: Sequence[dict[str, Any]]) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    document = Document()
    section = document.sections[0]
    section.top_margin = Cm(1.8)
    section.bottom_margin = Cm(1.8)
    section.left_margin = Cm(2.0)
    section.right_margin = Cm(2.0)
    normal = document.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal.font.size = Pt(10.5)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")

    lines = text.splitlines()
    for index, line in enumerate(lines):
        value = line.strip()
        if not value or set(value) == {"="}:
            if value == "":
                document.add_paragraph()
            continue
        if index == 0:
            paragraph = document.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = paragraph.add_run(value)
            run.bold = True
            run.font.size = Pt(16)
            run.font.name = "Microsoft YaHei"
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        elif _SECTION.match(value):
            paragraph = document.add_paragraph()
            run = paragraph.add_run(value)
            run.bold = True
            run.font.size = Pt(11.5)
        elif value.startswith("- "):
            document.add_paragraph(value[2:], style="List Bullet")
        else:
            document.add_paragraph(value)

    assets = _valid_visual_assets(visual_assets)
    if assets:
        document.add_page_break()
        document.add_heading("影像证据（原图与AI标注）", level=1)
        for label, path in assets:
            document.add_paragraph(label).runs[0].bold = True
            document.add_picture(str(path), width=Cm(15.5))

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer_run = footer.add_run(_DISCLAIMER)
    footer_run.font.size = Pt(8)
    document.core_properties.title = lines[0].strip() if lines else "消化内镜医生复核报告"
    document.core_properties.subject = "本地医学 AI 工作站医生复核记录"
    document.save(str(output))


def _render_pdf(text: str, output: Path, visual_assets: Sequence[dict[str, Any]]) -> None:
    import pymupdf

    document = pymupdf.open()
    lines = _pdf_lines(text)
    page_width, page_height = 595.0, 842.0
    left, right, top, bottom = 48.0, 48.0, 48.0, 48.0
    font_file = _windows_cjk_font()
    font_name = "report-cjk" if font_file else "china-s"
    page = None
    y = top
    page_number = 0

    def new_page():
        nonlocal page, y, page_number
        page = document.new_page(width=page_width, height=page_height)
        if font_file:
            page.insert_font(fontname=font_name, fontfile=str(font_file))
        else:
            page.insert_font(fontname=font_name)
        page_number += 1
        y = top

    new_page()
    for index, line in enumerate(lines):
        is_title = index == 0
        is_section = bool(_SECTION.match(line))
        is_blank = not line
        font_size = 15.0 if is_title else 10.5 if is_section else 9.25
        line_height = 25.0 if is_title else 16.0 if is_section else 6.5 if is_blank else 12.5
        if y + line_height > page_height - bottom:
            _pdf_footer(page, page_number, page_width, page_height, font_name)
            new_page()
        if is_title:
            page.insert_textbox(
                pymupdf.Rect(left, y - 3.0, page_width - right, y + line_height),
                line,
                fontname=font_name,
                fontsize=font_size,
                color=(0.08, 0.10, 0.13),
                align=pymupdf.TEXT_ALIGN_CENTER,
            )
        elif not is_blank:
            page.insert_text(
                (left, y),
                line,
                fontname=font_name,
                fontsize=font_size,
                color=(0.08, 0.10, 0.13),
            )
        y += line_height
    _pdf_footer(page, page_number, page_width, page_height, font_name)
    for label, path in _valid_visual_assets(visual_assets):
        new_page()
        page.insert_text((left, top), label, fontname=font_name, fontsize=14.0, color=(0.08, 0.10, 0.13))
        image_rect = pymupdf.Rect(left, top + 22.0, page_width - right, page_height - bottom - 24.0)
        page.insert_image(image_rect, filename=str(path), keep_proportion=True)
        _pdf_footer(page, page_number, page_width, page_height, font_name)
    document.set_metadata({"title": lines[0] if lines else "消化内镜医生复核报告", "subject": "本地医学 AI 工作站医生复核记录"})
    document.save(str(output), garbage=3, deflate=True)
    document.close()


def _pdf_lines(text: str, width_units: int = 52) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        value = raw.strip()
        if not value or set(value) == {"="}:
            lines.append("")
            continue
        current = ""
        units = 0
        for character in value:
            character_units = 1 if ord(character) < 128 else 2
            if current and units + character_units > width_units:
                lines.append(current)
                current, units = "", 0
            current += character
            units += character_units
        lines.append(current)
    return lines or ["消化内镜医生复核报告", _DISCLAIMER]


def _windows_cjk_font() -> Path | None:
    windows_root = Path(os.environ.get("WINDIR", r"C:\Windows"))
    fonts = windows_root / "Fonts"
    for name in ("msyh.ttc", "msyh.ttf", "simsun.ttc", "simhei.ttf"):
        candidate = fonts / name
        if candidate.is_file():
            return candidate
    return None


def _pdf_footer(page, page_number: int, page_width: float, page_height: float, font_name: str) -> None:
    import pymupdf

    page.insert_textbox(
        pymupdf.Rect(48.0, page_height - 34.0, page_width - 48.0, page_height - 18.0),
        f"{_DISCLAIMER}  第 {page_number} 页",
        fontname=font_name,
        fontsize=7.25,
        color=(0.35, 0.40, 0.47),
        align=pymupdf.TEXT_ALIGN_CENTER,
    )


def _file_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


__all__ = ["DocumentExportError", "DocumentFormat", "export_report_document"]
