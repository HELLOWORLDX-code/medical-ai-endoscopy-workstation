from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.ocr_engine import analyze_report  # noqa: E402


REPORT_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
PDF_SUFFIX = ".pdf"
SUPPORTED = REPORT_IMAGE_SUFFIXES | {PDF_SUFFIX}
MINIMUM_RELEASE_REPORT_IMAGES = 4
MINIMUM_RELEASE_PDFS = 1
MINIMUM_RELEASE_DISTINCT_RESULTS = 4


def _sources(values: Iterable[str]) -> list[Path]:
    files: list[Path] = []
    for value in values:
        path = Path(value).expanduser().resolve()
        if path.is_dir():
            files.extend(
                child for child in sorted(path.iterdir())
                if child.is_file() and child.suffix.lower() in SUPPORTED
            )
        elif path.is_file() and path.suffix.lower() in SUPPORTED:
            files.append(path)
    return list(dict.fromkeys(files))


def _chinese_character_count(text: str) -> int:
    return sum("\u4e00" <= character <= "\u9fff" for character in text)


def validate_sources(
    values: Iterable[str],
    *,
    minimum_text_length: int = 5,
    minimum_distinct_results: int = MINIMUM_RELEASE_DISTINCT_RESULTS,
    minimum_report_images: int = MINIMUM_RELEASE_REPORT_IMAGES,
    minimum_pdfs: int = MINIMUM_RELEASE_PDFS,
) -> dict:
    sources = _sources(values)
    records: list[dict] = []
    signatures: set[str] = set()
    for source in sources:
        result = analyze_report(source)
        raw_text = str(result.get("raw_text") or "").strip()
        suggestions = [str(item) for item in result.get("report_suggestion") or []]
        signature_payload = {
            "scene": result.get("disease_scene"),
            "risk": result.get("risk_level"),
            "rules": result.get("matched_rules") or [],
            "suggestions": suggestions,
        }
        signature = hashlib.sha256(
            json.dumps(signature_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        chinese_character_count = _chinese_character_count(raw_text)
        passed = (
            bool(result.get("ocr_success"))
            and len(raw_text) >= minimum_text_length
            and chinese_character_count > 0
        )
        if passed:
            signatures.add(signature)
        records.append(
            {
                "source": str(source),
                "source_type": source.suffix.lower().lstrip("."),
                "passed": passed,
                "recognized_text_length": len(raw_text),
                "chinese_character_count": chinese_character_count,
                "disease_scene": result.get("disease_scene"),
                "risk_level": result.get("risk_level"),
                "matched_rule_count": len(result.get("matched_rules") or []),
                "suggestion_count": len(suggestions),
                "result_signature": signature,
                "error_code": result.get("error_code") or "",
                "error": result.get("error") or "",
            }
        )
    image_count = sum(source.suffix.lower() in REPORT_IMAGE_SUFFIXES for source in sources)
    pdf_count = sum(source.suffix.lower() == PDF_SUFFIX for source in sources)
    minimum_distinct_results = max(1, minimum_distinct_results)
    minimum_report_images = max(1, minimum_report_images)
    minimum_pdfs = max(1, minimum_pdfs)
    all_nonempty = bool(records) and all(record["passed"] for record in records)
    distinct_ok = len(signatures) >= minimum_distinct_results
    image_count_ok = image_count >= minimum_report_images
    pdf_count_ok = pdf_count >= minimum_pdfs
    return {
        "ok": all_nonempty and distinct_ok and image_count_ok and pdf_count_ok,
        "sample_count": len(records),
        "passed_count": sum(1 for record in records if record["passed"]),
        "report_image_count": image_count,
        "pdf_count": pdf_count,
        "distinct_result_count": len(signatures),
        "minimum_distinct_results": minimum_distinct_results,
        "minimum_report_images": minimum_report_images,
        "minimum_pdfs": minimum_pdfs,
        "all_samples_passed": all_nonempty,
        "report_image_count_ok": image_count_ok,
        "pdf_count_ok": pdf_count_ok,
        "distinct_result_count_ok": distinct_ok,
        "records": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="验证 Windows 发布环境中的真实 OCR 资料。")
    parser.add_argument("sources", nargs="+", help="报告图片、PDF或包含这些文件的目录")
    parser.add_argument("--minimum-text-length", type=int, default=5)
    parser.add_argument(
        "--minimum-distinct-results",
        type=int,
        default=MINIMUM_RELEASE_DISTINCT_RESULTS,
    )
    parser.add_argument(
        "--minimum-report-images",
        type=int,
        default=MINIMUM_RELEASE_REPORT_IMAGES,
        help="发布门禁要求的中文报告图片数量（默认：4）。",
    )
    parser.add_argument(
        "--minimum-pdfs",
        type=int,
        default=MINIMUM_RELEASE_PDFS,
        help="发布门禁要求的 PDF 数量（默认：1）。",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    summary = validate_sources(
        args.sources,
        minimum_text_length=max(1, args.minimum_text_length),
        minimum_distinct_results=max(1, args.minimum_distinct_results),
        minimum_report_images=max(1, args.minimum_report_images),
        minimum_pdfs=max(1, args.minimum_pdfs),
    )
    output = args.output or PROJECT_ROOT / "outputs" / "validation" / "ocr_release.json"
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
