from __future__ import annotations

import json
import unittest
from pathlib import Path

from backend_api.legacy_bridge import MEDICAL_NOTICE, normalize_image_result, normalize_ocr_result


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "legacy_ocr_success_observed_sanitized.json"


class LegacyOcrFixtureContractTests(unittest.TestCase):
    def test_sanitized_successful_ocr_fixture_preserves_legacy_shape(self) -> None:
        result = json.loads(FIXTURE.read_text(encoding="utf-8"))

        self.assertIs(result["ocr_success"], True)
        self.assertIsInstance(result["fields"], dict)
        self.assertEqual(
            set(result["fields"]),
            {"姓名", "年龄", "检查项目", "检查所见", "诊断意见", "病理结果", "HP结果", "原始建议"},
        )
        self.assertTrue(all(isinstance(value, str) for value in result["fields"].values()))
        self.assertIsInstance(result["extracted_terms"], dict)
        self.assertTrue(
            all(
                isinstance(value, list) and all(isinstance(term, str) for term in value)
                for value in result["extracted_terms"].values()
            )
        )
        self.assertIsInstance(result["negated_terms"], dict)
        self.assertIsInstance(result["case_evidence"], dict)
        self.assertEqual(
            set(result["case_evidence"]),
            {"locations", "sizes", "grades", "actions", "counts"},
        )
        self.assertTrue(all(isinstance(value, list) for value in result["case_evidence"].values()))
        self.assertIsInstance(result["report_suggestion"], list)
        self.assertEqual(
            result["report_suggestion"][-1],
            "AI结果仅供医生复核参考，不作为独立诊断结论。",
        )
        self.assertTrue(result["source"].startswith("C:\\sanitized\\"))
        self.assertTrue(result["json_path"].startswith("C:\\sanitized\\"))
        self.assertIn("does not define clinical guidance", result["fixture_note"])

    def test_ocr_adapter_normalizes_sanitized_success_without_model_loading(self) -> None:
        legacy_result = json.loads(FIXTURE.read_text(encoding="utf-8"))
        normalized = normalize_ocr_result(
            legacy_result,
            "request-fixture",
            r"C:\sanitized\report-image.jpg",
        )

        self.assertEqual(normalized["request_id"], "request-fixture")
        self.assertEqual(normalized["raw_text"], "[已脱敏 OCR 原文]")
        self.assertIsNone(normalized["structured"]["patient_name"])
        self.assertIsNone(normalized["structured"]["age"])
        self.assertEqual(normalized["structured"]["exam_type"], "[已脱敏检查项目]")
        self.assertEqual(normalized["structured"]["findings_text"], "[已脱敏检查所见]")
        self.assertEqual(normalized["structured"]["diagnosis_text"], "[已脱敏诊断意见]")
        self.assertEqual(normalized["structured"]["original_recommendation"], "[已脱敏原始建议]")
        self.assertEqual(normalized["risk_level"], "review")
        self.assertEqual(set(normalized["matched_rules"]), {"ulcer", "erosion", "barrett"})
        self.assertEqual(normalized["suggestions"], legacy_result["report_suggestion"])
        self.assertEqual(normalized["notice"], MEDICAL_NOTICE)
        serialized = json.dumps(normalized, ensure_ascii=False)
        self.assertNotIn("C:\\sanitized\\", serialized)
        self.assertNotIn("error_details", normalized)
        self.assertEqual(normalized["source_mode"], "recognize")
        self.assertIs(normalized["manual_corrected"], False)

    def test_ocr_adapter_preserves_legacy_manual_correction_origin(self) -> None:
        legacy_result = json.loads(FIXTURE.read_text(encoding="utf-8"))
        legacy_result["manual_corrected"] = True

        normalized = normalize_ocr_result(
            legacy_result,
            "request-fixture-manual",
            r"C:\sanitized\report-image.jpg",
        )
        self.assertEqual(normalized["source_mode"], "reanalyze")
        self.assertIs(normalized["manual_corrected"], True)

    def test_ocr_adapter_preserves_safe_line_evidence_and_confidence_gate(self) -> None:
        legacy_result = json.loads(FIXTURE.read_text(encoding="utf-8"))
        legacy_result.update(
            text_confidence=0.54,
            field_confidence={"检查所见": 0.56, "诊断意见": 0.49},
            confidence_gate={"applied": True, "low_confidence_fields": ["检查所见", "诊断意见"]},
            ocr_pages=[{
                "page_number": 1,
                "source": "paddleocr",
                "text": "[已脱敏 OCR 原文]",
                "lines": [{"text": "检查所见：[已脱敏]", "confidence": 0.56, "box": [1, 2, 3, 4]}],
                "preprocessing": {"applied": True, "steps": ["灰度转换"]},
            }],
        )
        normalized = normalize_ocr_result(legacy_result, "request-evidence", r"C:\\sanitized\\report.jpg")
        self.assertEqual(normalized["text_confidence"], 0.54)
        self.assertEqual(normalized["field_confidence"]["检查所见"], 0.56)
        self.assertTrue(normalized["confidence_gate"]["applied"])
        self.assertEqual(normalized["ocr_pages"][0]["source"], "paddleocr")
        self.assertEqual(normalized["ocr_pages"][0]["lines"][0]["box"], [1.0, 2.0, 3.0, 4.0])

    def test_adapters_override_legacy_disclaimer_variants(self) -> None:
        legacy_ocr = json.loads(FIXTURE.read_text(encoding="utf-8"))
        legacy_ocr["disclaimer"] = "旧版提示文本"
        normalized_ocr = normalize_ocr_result(
            legacy_ocr,
            "request-ocr-notice",
            r"C:\sanitized\report.jpg",
        )
        normalized_image = normalize_image_result(
            {
                "status": "NO_CLEAR_FINDING",
                "findings": [],
                "disclaimer": "旧版图像提示文本",
            },
            "request-image-notice",
            r"C:\sanitized\endoscopy.jpg",
            None,
        )

        self.assertEqual(normalized_ocr["notice"], MEDICAL_NOTICE)
        self.assertEqual(normalized_image["notice"], MEDICAL_NOTICE)


if __name__ == "__main__":
    unittest.main()
