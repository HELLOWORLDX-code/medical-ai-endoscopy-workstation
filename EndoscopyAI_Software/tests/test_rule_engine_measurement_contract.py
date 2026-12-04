from __future__ import annotations

import unittest

from core.rule_engine import parse_report_text


class RuleEngineMeasurementContractTests(unittest.TestCase):
    def test_scope_and_anatomical_distance_are_not_lesion_sizes(self) -> None:
        result = parse_report_text(
            "检查所见：食管胃结合部距门齿40cm，镜身直径9.8mm，未见息肉及占位。"
            "诊断意见：未见明显异常。"
        )

        self.assertEqual(result["case_evidence"]["sizes"], [])
        negative_facts = [
            fact for fact in result["clinical_facts"] if fact["polarity"] == "negative"
        ]
        self.assertTrue(negative_facts)
        self.assertTrue(all(fact["max_size_mm"] is None for fact in negative_facts))
        self.assertFalse(
            any("病灶尺寸达到或超过 10 mm" in item for item in result["report_suggestion"])
        )

    def test_lesion_size_remains_available_for_case_specific_advice(self) -> None:
        result = parse_report_text(
            "检查所见：食管胃结合部距门齿40cm，镜身直径9.8mm；"
            "胃体见息肉一枚，大小约1.5cm。诊断意见：胃息肉。"
        )

        self.assertEqual(result["case_evidence"]["sizes"], [{"text": "1.5cm", "millimeters": 15.0}])
        polyp = next(fact for fact in result["clinical_facts"] if fact["scene"] == "polyp")
        self.assertEqual(polyp["max_size_mm"], 15.0)
        self.assertTrue(
            any("病灶尺寸达到或超过 10 mm" in item for item in result["report_suggestion"])
        )


if __name__ == "__main__":
    unittest.main()
