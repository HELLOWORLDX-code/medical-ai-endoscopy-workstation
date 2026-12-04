from __future__ import annotations

import unittest

from core.rule_engine import load_report_priority_policy, parse_report_text


class RuleEngineClinicalFactsTests(unittest.TestCase):
    @staticmethod
    def _fact(result: dict, scene: str, polarity: str = "positive") -> dict:
        return next(
            fact
            for fact in result["clinical_facts"]
            if fact["scene"] == scene and fact["polarity"] == polarity
        )

    def test_stable_fact_contract_and_traceable_span(self) -> None:
        text = "检查所见：胃窦见单发息肉，最大3mm，未切除。"
        result = parse_report_text(text)
        fact = self._fact(result, "polyp")

        self.assertEqual(result["clinical_facts_schema_version"], "2.0")
        self.assertEqual(fact["entity"], "息肉")
        self.assertEqual(fact["location"], "胃窦")
        self.assertEqual(fact["max_size_mm"], 3.0)
        self.assertEqual(
            fact["count"],
            {"type": "single", "value": 1, "text": "单发", "descriptor": "single"},
        )
        self.assertEqual(fact["disposition"], "未切除")
        self.assertEqual(fact["pathology_status"], "none")
        start, end = fact["evidence"]["span"]
        self.assertEqual(text[start:end], fact["evidence"]["text"])
        entity_start, entity_end = fact["entity_span"]
        self.assertEqual(text[entity_start:entity_end], "息肉")

    def test_exact_arabic_and_chinese_counts(self) -> None:
        eight = parse_report_text("胃体见息肉8枚，最大9mm，未切除。")
        three = parse_report_text("直肠见3个息肉，均已切除。")
        chinese = parse_report_text("乙状结肠见三枚息肉，已切除。")

        self.assertEqual(self._fact(eight, "polyp")["count_value"], 8)
        self.assertEqual(self._fact(eight, "polyp")["count_text"], "8枚")
        self.assertEqual(self._fact(three, "polyp")["count_value"], 3)
        self.assertEqual(self._fact(chinese, "polyp")["count_value"], 3)

    def test_negation_is_limited_to_semantic_clause(self) -> None:
        result = parse_report_text("未见息肉。胃窦占位。")

        self.assertEqual(self._fact(result, "polyp", "negative")["entity"], "息肉")
        self.assertEqual(self._fact(result, "tumor_like")["location"], "胃窦")
        self.assertNotIn("polyp", result["extracted_terms"])
        self.assertIn("polyp", result["negated_terms"])
        self.assertIn("tumor_like", result["extracted_terms"])

    def test_postposed_negation_and_uncertainty(self) -> None:
        negated = parse_report_text("诊断意见：占位未见。")
        uncertain = parse_report_text("诊断意见：不能排除占位。")

        self.assertEqual(self._fact(negated, "tumor_like", "negative")["polarity"], "negative")
        self.assertNotIn("tumor_like", negated["extracted_terms"])
        self.assertEqual(self._fact(uncertain, "tumor_like", "uncertain")["polarity"], "uncertain")
        self.assertIn("tumor_like", uncertain["extracted_terms"])
        self.assertIn("tumor_like", uncertain["uncertain_terms"])

    def test_disposition_negation_does_not_negate_polyp(self) -> None:
        unresected = parse_report_text("胃体息肉未切除。")
        resected = parse_report_text("胃体息肉已切除。")

        self.assertEqual(self._fact(unresected, "polyp")["disposition"], "未切除")
        self.assertIn("polyp", unresected["extracted_terms"])
        self.assertEqual(self._fact(resected, "polyp")["disposition"], "已切除")

    def test_contrast_resets_negation(self) -> None:
        result = parse_report_text("未见出血但见深溃疡。")

        self.assertEqual(self._fact(result, "bleeding", "negative")["polarity"], "negative")
        self.assertEqual(self._fact(result, "ulcer")["polarity"], "positive")
        self.assertNotIn("bleeding", result["extracted_terms"])
        self.assertIn("ulcer", result["extracted_terms"])

    def test_biopsy_and_pathology_are_separate_states(self) -> None:
        result = parse_report_text("胃窦见占位，已活检待病理。")
        fact = self._fact(result, "tumor_like")

        self.assertEqual(fact["disposition"], "活检")
        self.assertEqual(fact["pathology_status"], "pending")

    def test_same_polyp_scene_uses_fact_driven_branches(self) -> None:
        small = parse_report_text("胃窦见单发息肉，最大3mm，未切除。")
        numerous = parse_report_text("胃体见息肉8枚，最大9mm，未切除。")
        resected = parse_report_text("直肠见多发息肉，最大15mm，已切除待病理。")

        small_fact = self._fact(small, "polyp")
        numerous_fact = self._fact(numerous, "polyp")
        resected_fact = self._fact(resected, "polyp")
        self.assertEqual((small_fact["max_size_mm"], small_fact["count_type"]), (3.0, "single"))
        self.assertEqual((numerous_fact["max_size_mm"], numerous_fact["count_value"]), (9.0, 8))
        self.assertEqual(
            (resected_fact["max_size_mm"], resected_fact["count_type"], resected_fact["pathology_status"]),
            (15.0, "multiple", "pending"),
        )
        self.assertEqual((small["scene_id"], small["risk_level"]), ("polyp_unresected", "低风险"))
        self.assertEqual((numerous["scene_id"], numerous["risk_level"]), ("polyp_unresected", "中风险"))
        self.assertEqual((resected["scene_id"], resected["risk_level"]), ("polyp_resected", "中高风险"))
        self.assertEqual(small["risk_profile"]["status"], "followup_or_treatment_review")
        self.assertEqual(numerous["risk_profile"]["status"], "specialist_treatment_review")
        self.assertEqual(resected["risk_profile"]["status"], "pathology_pending_after_resection")
        self.assertTrue(any("3mm" in item for item in small["advice_sections"]["attention"]))
        self.assertTrue(any("随访" in item for item in small["advice_sections"]["procedure"]))
        self.assertTrue(any("8枚" in item and "9mm" in item for item in numerous["advice_sections"]["attention"]))
        self.assertTrue(any("病理" in item and "复查" in item for item in resected["advice_sections"]["followup"]))
        self.assertNotEqual(small["report_suggestion"], numerous["report_suggestion"])
        self.assertNotEqual(numerous["report_suggestion"], resected["report_suggestion"])
        self.assertTrue(any("单发、最大尺寸小于 5 mm" in item for item in small["report_suggestion"]))
        self.assertTrue(any("明确多个息肉且尚未切除" in item for item in numerous["report_suggestion"]))
        self.assertTrue(any("已切除且病理待回报" in item for item in resected["report_suggestion"]))

    def test_pathology_pending_can_follow_the_finding_sentence(self) -> None:
        result = parse_report_text(
            "检查所见：胃体见多发息肉，最大直径约15mm，已完整切除并送检。"
            "诊断意见：多发胃息肉已切除，病理待回报。"
        )
        fact = self._fact(result, "polyp")

        self.assertEqual(fact["max_size_mm"], 15.0)
        self.assertEqual(fact["count_descriptor"], "multiple")
        self.assertEqual(fact["disposition"], "已切除")
        self.assertEqual(fact["pathology_status"], "pending")

    def test_pathology_status_taxonomy_and_negated_malignancy(self) -> None:
        reports = {
            "benign": "病理结果：胃息肉为胃底腺息肉，未见异型增生及恶性。",
            "low_grade": "病理结果：胃息肉低级别上皮内瘤变。",
            "high_grade": "病理结果：胃息肉高级别上皮内瘤变。",
            "malignant": "病理结果：胃息肉为腺癌。",
            "pending": "胃体息肉已取活检，病理待回报。",
            "indeterminate": "病理结果：胃息肉活检未见恶性。诊断意见：胃息肉。",
            "none": "胃体息肉未切除、未取活检。",
        }

        results = {status: parse_report_text(text) for status, text in reports.items()}
        for status, result in results.items():
            self.assertEqual(self._fact(result, "polyp")["pathology_status"], status)

        benign = results["benign"]
        self.assertEqual(benign["scene_id"], "polyp_pathology_benign")
        self.assertEqual(benign["risk_level"], "低风险")
        self.assertTrue(
            all(
                fact["polarity"] == "negative"
                for fact in benign["clinical_facts"]
                if fact["scene"] == "tumor_like"
            )
        )
        self.assertEqual(results["high_grade"]["scene_id"], "precancerous_pathology")
        self.assertEqual(results["malignant"]["scene_id"], "malignant_pathology")
        self.assertEqual(results["indeterminate"]["scene_id"], "pathology_indeterminate")
        self.assertEqual(results["indeterminate"]["risk_profile"]["status"], "pathology_not_definitive")
        self.assertNotEqual(results["indeterminate"]["scene_id"], "polyp_pathology_benign")

    def test_mild_congestion_is_not_promoted_to_erosion(self) -> None:
        congestion = parse_report_text("检查所见：胃窦黏膜轻度充血、散在红斑。诊断意见：慢性胃炎。")
        erosion = parse_report_text("检查所见：胃窦散在糜烂，未见活动性出血。诊断意见：糜烂性胃炎。")

        self.assertEqual(congestion["scene_id"], "mucosal_inflammation")
        self.assertEqual(congestion["risk_profile"]["status"], "mucosal_inflammation_review")
        self.assertTrue(any(fact["scene"] == "inflammation" for fact in congestion["clinical_facts"]))
        self.assertFalse(any(fact["scene"] == "erosion" for fact in congestion["clinical_facts"]))
        self.assertTrue(any("不等同于糜烂诊断" in item for item in congestion["advice_sections"]["followup"]))
        self.assertEqual(erosion["scene_id"], "erosive_gastritis")

    def test_non_polyp_scenes_do_not_fall_back_to_routine(self) -> None:
        reports = {
            "ulcer_review": "检查所见：胃角见8mm溃疡，基底洁净，未见活动性出血。",
            "varices_review": "检查所见：食管下段见静脉曲张，未见活动性出血。",
            "esophageal_reflux_or_barrett": "诊断意见：反流性食管炎 LA-B 级，考虑 Barrett 食管，建议结合活检。",
            "hp_positive_review": "检查结果：幽门螺杆菌阳性。",
            "quality_limited": "检查所见：肠腔残渣及泡沫较多，部分黏膜遮挡，清洁度差。",
        }

        results = {scene: parse_report_text(text) for scene, text in reports.items()}
        for scene, result in results.items():
            self.assertEqual(result["scene_id"], scene)
            self.assertNotEqual(result["risk_profile"]["status"], "routine_report_review")

        self.assertTrue(any("不等同于未见病变" in item for item in results["quality_limited"]["advice_sections"]["followup"]))

    def test_resected_benign_polyp_does_not_read_as_untreated(self) -> None:
        result = parse_report_text("检查所见：结肠单发12mm息肉已完整切除。病理结果：增生性息肉。")

        self.assertEqual(result["scene_id"], "polyp_pathology_benign")
        self.assertEqual(self._fact(result, "polyp")["disposition"], "已切除")
        self.assertTrue(any("不应重复表述为尚未处理" in item for item in result["advice_sections"]["procedure"]))

    def test_hp_name_does_not_create_false_pylorus_location(self) -> None:
        result = parse_report_text("检查结果：幽门螺杆菌阳性。")
        fact = self._fact(result, "hp_positive")

        self.assertIsNone(fact["location"])
        self.assertTrue(any("病理状态：无病理结果" in item for item in result["advice_sections"]["attention"]))

    def test_uncertain_fact_does_not_enter_confirmed_risk_branch(self) -> None:
        result = parse_report_text("检查所见：胃体疑似单发4mm息肉，本次未切除。诊断意见：疑似胃息肉。")

        self.assertEqual(result["scene_id"], "polyp_uncertain")
        self.assertEqual(result["risk_profile"]["status"], "uncertain_polyp_review")
        self.assertTrue(all(fact["polarity"] == "uncertain" for fact in result["clinical_facts"] if fact["scene"] == "polyp"))
        self.assertTrue(any("不按已确认病灶处理" in item for item in result["advice_sections"]["procedure"]))

    def test_non_active_bleeding_does_not_enter_urgent_branch(self) -> None:
        result = parse_report_text("检查所见：胃窦见陈旧性出血点，无活动性出血。")

        self.assertEqual(result["scene_id"], "non_active_bleeding")
        self.assertEqual(result["risk_profile"]["status"], "non_active_bleeding_review")
        self.assertNotEqual(result["scene_id"], "active_bleeding_ulcer")
        self.assertTrue(any("不进入急诊止血分支" in item for item in result["advice_sections"]["procedure"]))

    def test_blood_clot_with_no_active_oozing_does_not_enter_urgent_branch(self) -> None:
        result = parse_report_text("检查所见：胃体见血痂，无活动性渗血。")

        self.assertEqual(result["scene_id"], "non_active_bleeding")
        self.assertEqual(result["risk_profile"]["status"], "non_active_bleeding_review")
        self.assertNotEqual(result["scene_id"], "active_bleeding_ulcer")
        self.assertTrue(any("不进入急诊止血分支" in item for item in result["advice_sections"]["procedure"]))

    def test_active_bleeding_in_a_later_clause_is_not_suppressed_by_old_blood(self) -> None:
        result = parse_report_text("检查所见：胃窦见陈旧性出血点，但胃角另见活动性渗血。")

        self.assertEqual(result["scene_id"], "active_bleeding_review")
        self.assertEqual(result["risk_profile"]["status"], "urgent_bleeding_review")

    def test_active_variceal_bleeding_is_not_labelled_as_an_ulcer(self) -> None:
        result = parse_report_text("检查所见：食管静脉曲张破裂伴活动性出血。")

        self.assertEqual(result["scene_id"], "active_variceal_bleeding")
        self.assertEqual(result["risk_profile"]["status"], "urgent_variceal_bleeding_review")
        self.assertTrue(any("静脉曲张相关活动性出血" in item for item in result["advice_sections"]["procedure"]))
        self.assertFalse(any("溃疡" in item for item in result["advice_sections"]["procedure"]))

    def test_review_priority_policy_is_versioned_and_marked_unvalidated(self) -> None:
        policy = load_report_priority_policy()
        result = parse_report_text("胃体见单发3mm息肉，本次未切除。")

        self.assertEqual(policy["validation_status"], "internal_validation_only")
        self.assertIn("不构成", policy["scope"])
        self.assertEqual(result["risk_profile"]["policy"]["version"], policy["version"])
        self.assertIn(policy["version"], result["rules_version"])


if __name__ == "__main__":
    unittest.main()
