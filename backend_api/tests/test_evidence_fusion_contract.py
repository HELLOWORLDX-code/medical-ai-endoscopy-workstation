from __future__ import annotations

import unittest

from backend_api.evidence_fusion import NOTICE, fuse_verified_evidence


def image(*labels: str, status: str = "completed") -> dict[str, object]:
    return {
        "status": status,
        "findings": [
            {"label": label, "risk_level": "review", "confidence": 0.73}
            for label in labels
        ],
    }


def ocr(
    findings: str,
    diagnosis: str = "",
    *,
    risk: str = "review",
    rules: list[str] | None = None,
    confidence: float = 0.91,
) -> dict[str, object]:
    return {
        "structured": {
            "findings_text": findings,
            "diagnosis_text": diagnosis,
            "original_recommendation": "",
        },
        "matched_rule_ids": rules or [],
        "risk_level": risk,
        "text_confidence": confidence,
    }


class EvidenceFusionContractTests(unittest.TestCase):
    def test_polyp_agreement_is_traceable_and_not_a_diagnosis(self) -> None:
        result = fuse_verified_evidence(
            image("疑似息肉区域"),
            ocr("乙状结肠见多发息肉。", rules=["large_or_multiple_polyps"]),
        )
        self.assertEqual(result["state"], "aligned")
        self.assertIn("图像AI与OCR结构化文字均提供息肉相关证据。", result["agreements"])
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["notice"], NOTICE)
        self.assertNotIn("确诊", str(result))

    def test_explicit_ocr_negation_conflicts_with_image_candidate(self) -> None:
        result = fuse_verified_evidence(
            image("疑似息肉区域"),
            ocr("全结肠未见息肉。", risk="low"),
        )
        self.assertEqual(result["state"], "conflict")
        self.assertEqual(result["risk_level"], "review")
        self.assertTrue(any("否定或相互矛盾" in item for item in result["conflicts"]))

    def test_modified_chinese_negations_remain_negative(self) -> None:
        for report_text in (
            "全结肠未见明显息肉。",
            "未发现明确息肉。",
            "检查所见不考虑息肉。",
            "未见息肉样隆起。",
        ):
            with self.subTest(report_text=report_text):
                result = fuse_verified_evidence(image("疑似息肉区域"), ocr(report_text, risk="low"))
                self.assertEqual(result["state"], "conflict")
                self.assertNotIn("图像AI与OCR结构化文字均提供息肉相关证据。", result["agreements"])

    def test_negation_does_not_cross_a_new_positive_assertion(self) -> None:
        for report_text in (
            "未见溃疡但见息肉。",
            "未见溃疡。乙状结肠见息肉。",
            "无痛胃镜检查提示息肉。",
            "目前不能排除息肉。",
        ):
            with self.subTest(report_text=report_text):
                result = fuse_verified_evidence(image("疑似息肉区域"), ocr(report_text))
                self.assertEqual(result["state"], "aligned")
                self.assertTrue(result["agreements"])

    def test_ocr_only_polyp_does_not_turn_no_detection_into_a_negative_diagnosis(self) -> None:
        result = fuse_verified_evidence(
            image(status="no_clear_finding"),
            ocr("乙状结肠见息肉。"),
        )
        self.assertEqual(result["state"], "mixed")
        self.assertTrue(any("单图结果不能否定报告文字" in item for item in result["review_focus"]))

    def test_bleeding_report_stays_outside_image_model_scope(self) -> None:
        result = fuse_verified_evidence(
            image(status="no_clear_finding"),
            ocr(
                "胃角见深溃疡及活动性出血。",
                risk="high",
                rules=["active_bleeding_ulcer"],
            ),
        )
        self.assertEqual(result["risk_level"], "high")
        self.assertIn("bleeding_or_ulcer", result["ocr_concepts"])
        self.assertTrue(any("图像模型不支持" in item for item in result["review_focus"]))

    def test_quality_failure_prevents_false_alignment(self) -> None:
        result = fuse_verified_evidence(
            image("疑似息肉区域", status="quality_insufficient"),
            ocr("结肠见息肉。"),
        )
        self.assertEqual(result["state"], "insufficient")
        self.assertEqual(result["agreements"], [])
        self.assertTrue(any("图像质量不足" in item for item in result["missing_information"]))

    def test_low_confidence_ocr_requests_manual_correction(self) -> None:
        result = fuse_verified_evidence(
            image("残渣、泡沫或遮挡区域"),
            ocr("肠腔内见较多残渣。", confidence=0.41),
        )
        self.assertTrue(any("人工校对" in item for item in result["missing_information"]))

    def test_different_evidence_produces_different_fusion_results(self) -> None:
        polyp = fuse_verified_evidence(image("疑似息肉区域"), ocr("见多发息肉。"))
        obstruction = fuse_verified_evidence(
            image("残渣、泡沫或遮挡区域"),
            ocr("肠腔残渣较多，清洁度差。"),
        )
        self.assertNotEqual(polyp["agreements"], obstruction["agreements"])
        self.assertNotEqual(polyp["image_concepts"], obstruction["image_concepts"])


if __name__ == "__main__":
    unittest.main()
