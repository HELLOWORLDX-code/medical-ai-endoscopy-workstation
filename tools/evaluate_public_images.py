"""Download public endoscopy samples and generate local analysis reports.

The manifest uses public educational images to exercise the app's image
pipeline. It is a validation aid, not a clinical benchmark.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.clinical_advice import build_image_clinical_advice
from src.image_module import (
    assess_image_quality,
    extract_image_descriptors,
    heuristic_image_assessment,
    infer_label_from_report_text,
    interpret_image_prediction,
    load_and_preprocess_image,
    load_image_model,
    predict_image_class,
    suggest_review_label,
)
from src.image_report import build_image_analysis_report


BASE_DIR = ROOT / "demo_data" / "public_image_tests"
MANIFEST_PATH = BASE_DIR / "sources.csv"
IMAGE_DIR = BASE_DIR / "images"
REPORT_DIR = BASE_DIR / "reports"
SUMMARY_PATH = BASE_DIR / "public_image_eval_summary.csv"
MODEL_PATH = ROOT / "models" / "image_classifier.joblib"


def download_image(url: str, destination: Path) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 GERD-3D-ML-System public validation/1.0",
            "Accept": "image/*,*/*;q=0.8",
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            destination.write_bytes(response.read())
    except (HTTPError, URLError, TimeoutError) as exc:
        return f"{exc.__class__.__name__}: {exc}"
    return ""


def iter_manifest_rows() -> list[dict[str, str]]:
    with MANIFEST_PATH.open("r", encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def analyze_row(row: dict[str, str], model) -> dict[str, str | float]:
    image_path = IMAGE_DIR / row["file_name"]
    download_error = ""
    if not image_path.exists():
        download_error = download_image(row["image_url"], image_path)
    if download_error:
        return {
            "id": row["id"],
            "file_name": row["file_name"],
            "expected_label": row["expected_label"],
            "review_label_used": row["expected_label"],
            "rule_label": "",
            "rule_reason": "",
            "text_label": "",
            "text_reason": "",
            "model_label": "",
            "model_confidence": 0.0,
            "attention_score": "",
            "quality_level": "",
            "review_priority": "download_failed",
            "urgency": "",
            "redness_ratio": "",
            "white_patch_ratio": "",
            "dark_lumen_ratio": "",
            "texture_score": "",
            "download_error": download_error,
            "report_path": "",
            "source_page": row["source_page"],
        }

    image_bytes = image_path.read_bytes()
    descriptors = extract_image_descriptors(image_bytes)
    quality = assess_image_quality(descriptors)
    rule = heuristic_image_assessment(descriptors)

    model_label = ""
    confidence = 0.0
    probabilities: dict[str, float] = {}
    if model is not None:
        image_array = load_and_preprocess_image(image_bytes)
        model_label, probabilities = predict_image_class(model, image_array)
        confidence = max(probabilities.values()) if probabilities else 0.0

    rule_label, rule_reason = suggest_review_label(descriptors, rule["attention_score"])
    text_assessment = infer_label_from_report_text(row.get("report_text", ""))
    review_label = model_label or text_assessment["label"] or row["expected_label"]
    interpretation = interpret_image_prediction(review_label, probabilities or None, descriptors)
    advice = build_image_clinical_advice(review_label, descriptors, interpretation)
    report_markdown = build_image_analysis_report(
        file_name=row["file_name"],
        descriptors=descriptors,
        rule=rule,
        clinical_advice=advice,
        predicted_label=model_label or None,
        probabilities=probabilities,
        interpretation=interpretation,
        quality=quality,
        text_assessment=text_assessment,
    )
    report_markdown += (
        "\n\n## 公开验证来源\n\n"
        f"- 预期复核标签：{row['expected_label']}\n"
        f"- 来源页面：{row['source_page']}\n"
        f"- 图片地址：{row['image_url']}\n"
        f"- 备注：{row.get('notes', '')}\n"
    )

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / f"{row['id']}.md"
    report_path.write_text(report_markdown, encoding="utf-8")

    return {
        "id": row["id"],
        "file_name": row["file_name"],
        "expected_label": row["expected_label"],
        "review_label_used": review_label,
        "rule_label": rule_label or "",
        "rule_reason": rule_reason,
        "text_label": text_assessment["label"] or "",
        "text_reason": text_assessment["reason"],
        "model_label": model_label,
        "model_confidence": round(confidence, 4),
        "attention_score": interpretation["combined_score"],
        "quality_level": quality["quality_level"],
        "review_priority": interpretation["review_priority"],
        "urgency": advice["urgency"],
        "redness_ratio": descriptors["redness_ratio"],
        "white_patch_ratio": descriptors["white_patch_ratio"],
        "dark_lumen_ratio": descriptors["dark_lumen_ratio"],
        "texture_score": descriptors["texture_score"],
        "download_error": "",
        "report_path": str(report_path.relative_to(ROOT)),
        "source_page": row["source_page"],
    }


def main() -> int:
    rows = iter_manifest_rows()
    model, _, _ = load_image_model(MODEL_PATH)
    results = [analyze_row(row, model) for row in rows]

    SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with SUMMARY_PATH.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)

    print(f"Analyzed {len(results)} public images.")
    print(f"Summary: {SUMMARY_PATH}")
    print(f"Reports: {REPORT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
