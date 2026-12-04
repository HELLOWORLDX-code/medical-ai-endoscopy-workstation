from __future__ import annotations

import unittest

from pydantic import ValidationError

from backend_api.legacy_bridge import MEDICAL_NOTICE, _matched_rule_ids, normalize_image_result, normalize_ocr_result
from backend_api.schemas import ImageAnalysisResponse


class AdapterNoticeContractTests(unittest.TestCase):
    def test_rule_display_names_map_to_stable_rule_ids(self) -> None:
        self.assertEqual(
            _matched_rule_ids(["溃疡/出血/深部黏膜损伤（命中：活动性出血、血痂）"]),
            ["active_bleeding_ulcer"],
        )

    def test_image_adapter_overrides_legacy_disclaimer(self) -> None:
        normalized = normalize_image_result(
            {"status": "NO_CLEAR_FINDING", "findings": [], "disclaimer": "旧版图像提示文本"},
            "request-image-notice",
            r"C:\sanitized\endoscopy.jpg",
            None,
        )
        self.assertEqual(normalized["notice"], MEDICAL_NOTICE)

    def test_quality_gate_remains_explicit_and_has_no_findings(self) -> None:
        normalized = normalize_image_result(
            {"status": "QUALITY_INSUFFICIENT", "findings": [{"class_name": "polyp"}]},
            "request-image-quality",
            r"C:\sanitized\blurred.jpg",
            None,
        )
        self.assertEqual(normalized["status"], "quality_insufficient")
        self.assertEqual(normalized["findings"], [])

    def test_unknown_model_class_fails_closed(self) -> None:
        from backend_api.legacy_bridge import LegacyBridgeError

        with self.assertRaises(LegacyBridgeError) as raised:
            normalize_image_result(
                {"status": "completed", "findings": [{"class_name": "unexpected-disease"}]},
                "request-image-unknown",
                r"C:\sanitized\endoscopy.jpg",
                None,
            )
        self.assertEqual(raised.exception.code, "UNSUPPORTED_MODEL_OUTPUT")

    def test_public_schema_rejects_an_unknown_finding_label(self) -> None:
        with self.assertRaises(ValidationError):
            ImageAnalysisResponse.model_validate(
                {
                    "request_id": "request-schema-unknown",
                    "status": "completed",
                    "findings": [{
                        "finding_id": "finding-1",
                        "label": "其他模型提示",
                        "confidence": 0.8,
                        "risk_level": "review",
                    }],
                }
            )

    def test_ocr_adapter_overrides_legacy_disclaimer(self) -> None:
        normalized = normalize_ocr_result(
            {
                "raw_text": "脱敏报告",
                "fields": {},
                "report_suggestion": [],
                "disclaimer": "旧版 OCR 提示文本",
            },
            "request-ocr-notice",
            r"C:\sanitized\report.jpg",
        )
        self.assertEqual(normalized["notice"], MEDICAL_NOTICE)


if __name__ == "__main__":
    unittest.main()
