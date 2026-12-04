from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.validate_ocr_release import validate_sources


class OCRReleaseValidatorTests(unittest.TestCase):
    def test_empty_ocr_or_identical_results_blocks_release(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            first = Path(temp) / "first.png"
            second = Path(temp) / "second.png"
            first.write_bytes(b"one")
            second.write_bytes(b"two")
            results = [
                {
                    "ocr_success": True,
                    "raw_text": "胃息肉",
                    "disease_scene": "息肉",
                    "risk_level": "需复核",
                    "matched_rules": ["polyp"],
                    "report_suggestion": ["医生复核"],
                },
                {
                    "ocr_success": True,
                    "raw_text": "胃息肉",
                    "disease_scene": "息肉",
                    "risk_level": "需复核",
                    "matched_rules": ["polyp"],
                    "report_suggestion": ["医生复核"],
                },
            ]
            with patch("scripts.validate_ocr_release.analyze_report", side_effect=results):
                summary = validate_sources(
                    [str(first), str(second)],
                    minimum_text_length=2,
                    minimum_distinct_results=2,
                    minimum_report_images=1,
                    minimum_pdfs=1,
                )
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["passed_count"], 2)
        self.assertEqual(summary["distinct_result_count"], 1)

    def test_different_nonempty_reports_pass(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            first = Path(temp) / "first.png"
            second = Path(temp) / "second.pdf"
            first.write_bytes(b"one")
            second.write_bytes(b"two")
            results = [
                {
                    "ocr_success": True,
                    "raw_text": "反流性食管炎 Grade D",
                    "disease_scene": "反流性食管炎",
                    "risk_level": "较高优先",
                    "matched_rules": ["reflux"],
                    "report_suggestion": ["消化科复核"],
                },
                {
                    "ocr_success": True,
                    "raw_text": "胃息肉，择期切除",
                    "disease_scene": "息肉",
                    "risk_level": "需复核",
                    "matched_rules": ["polyp"],
                    "report_suggestion": ["内镜医生复核"],
                },
            ]
            with patch("scripts.validate_ocr_release.analyze_report", side_effect=results):
                summary = validate_sources(
                    [str(first), str(second)],
                    minimum_distinct_results=2,
                    minimum_report_images=1,
                    minimum_pdfs=1,
                )
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["distinct_result_count"], 2)

    def test_release_gate_requires_four_chinese_images_and_one_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            sources = [directory / f"report_{index}.png" for index in range(1, 5)]
            sources.append(directory / "report.pdf")
            for source in sources:
                source.write_bytes(b"fixture")
            results = [
                {
                    "ocr_success": True,
                    "raw_text": f"胃镜报告第{index}份，建议复核",
                    "disease_scene": f"场景{index}",
                    "risk_level": "需复核",
                    "matched_rules": [f"rule-{index}"],
                    "report_suggestion": [f"建议{index}"],
                }
                for index in range(1, 6)
            ]
            with patch("scripts.validate_ocr_release.analyze_report", side_effect=results):
                summary = validate_sources([str(source) for source in sources])
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["report_image_count"], 4)
        self.assertEqual(summary["pdf_count"], 1)
        self.assertTrue(summary["all_samples_passed"])

    def test_release_gate_rejects_non_chinese_or_missing_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            sources = [Path(temp) / f"report_{index}.png" for index in range(1, 5)]
            for source in sources:
                source.write_bytes(b"fixture")
            results = [
                {
                    "ocr_success": True,
                    "raw_text": f"report {index}",
                    "disease_scene": f"scene {index}",
                    "risk_level": "review",
                    "matched_rules": [f"rule-{index}"],
                    "report_suggestion": [f"advice-{index}"],
                }
                for index in range(1, 5)
            ]
            with patch("scripts.validate_ocr_release.analyze_report", side_effect=results):
                summary = validate_sources([str(source) for source in sources])
        self.assertFalse(summary["ok"])
        self.assertFalse(summary["all_samples_passed"])
        self.assertFalse(summary["pdf_count_ok"])


if __name__ == "__main__":
    unittest.main()
