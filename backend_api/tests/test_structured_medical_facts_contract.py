from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend_api import legacy_bridge
from backend_api.legacy_bridge import normalize_ocr_result
from backend_api.schemas import AnalysisTaskResponse, OcrAnalysisResponse


def _legacy_result(*, hp_result: str = "HP阴性") -> dict[str, object]:
    return {
        "raw_text": "胃窦未见息肉。不能排除胃体占位。病理待回报。",
        "fields": {
            "检查所见": "胃窦未见息肉，胃体不能排除占位",
            "诊断意见": "待医生复核",
            "病理结果": "病理待回报",
            "HP结果": hp_result,
        },
        "risk_level": "建议重点复核",
        "matched_rules": ["占位复核"],
        "negated_terms": {"polyp": ["息肉"]},
        "uncertain_terms": {"tumor_like": ["占位"]},
        "clinical_facts_schema_version": "2.0",
        "clinical_facts": [
            {
                "scene": "polyp",
                "entity": "息肉",
                "polarity": "negative",
                "location": "胃窦",
                "max_size_mm": None,
                "count": {"type": "unknown", "value": None},
                "count_type": "unknown",
                "count_value": None,
                "count_text": "",
                "count_descriptor": None,
                "disposition": "未提及",
                "pathology_status": "none",
                "pathology_status_label": "无病理结果",
                "entity_span": [3, 5],
                "evidence": {"text": "胃窦未见息肉", "span": [0, 6]},
            },
            {
                "scene": "tumor_like",
                "entity": "占位",
                "polarity": "uncertain",
                "location": "胃体",
                "max_size_mm": None,
                "count": {"type": "unknown", "value": None},
                "count_type": "unknown",
                "count_value": None,
                "count_text": "",
                "count_descriptor": None,
                "disposition": "待病理",
                "pathology_status": "pending",
                "pathology_status_label": "待病理",
                "entity_span": [13, 15],
                "evidence": {"text": "不能排除胃体占位", "span": [7, 15]},
            },
        ],
        "risk_profile": {"pathology_status": "pending"},
        "scene_id": "tumor_uncertain",
        "case_evidence": {"locations": ["胃窦", "胃体"]},
        "advice_sections": {"attention": ["需核对不确定占位线索"], "evidence": ["结构化事实可追溯"]},
        "rules_version": "desktop-core-2.0",
        "report_suggestion": ["请结合病理结果由医生复核。"],
    }


class StructuredMedicalFactsContractTests(unittest.TestCase):
    def test_real_rule_engine_facts_survive_the_api_boundary(self) -> None:
        engine = legacy_bridge._module("rule_engine")
        parsed = engine.parse_report_text(
            "检查所见：胃窦未见息肉。诊断意见：不能排除胃体占位。"
            "病理结果：病理待回报。HP结果：阴性。"
        )
        response = OcrAnalysisResponse.model_validate(
            normalize_ocr_result(parsed, "request-real-engine", "report.jpg")
        ).model_dump(mode="json")

        facts = {(fact["scene"], fact["polarity"]) for fact in response["clinical_facts"]}
        self.assertIn(("polyp", "negative"), facts)
        self.assertIn(("tumor_like", "uncertain"), facts)
        self.assertIn("polyp", response["negated_terms"])
        self.assertIn("tumor_like", response["uncertain_terms"])
        self.assertEqual(response["structured"]["pathology_result"], "病理待回报。HP结果：阴性。")
        self.assertEqual(response["structured"]["hp_result"], "阴性。")
        self.assertEqual(response["pathology_status"], "pending")
        self.assertEqual(response["hp_status"], "negative")
        self.assertTrue(response["scene_id"])
        self.assertTrue(response["risk_profile"])
        self.assertTrue(response["advice_sections"])
        self.assertTrue(response["rules_version"].startswith("desktop-core-2.0+"))
        self.assertEqual(response["risk_profile"]["policy"]["validation_status"], "internal_validation_only")

    def test_adapter_and_response_schema_preserve_traceable_facts(self) -> None:
        normalized = normalize_ocr_result(_legacy_result(), "request-facts", "report.jpg")
        response = OcrAnalysisResponse.model_validate(normalized).model_dump(mode="json")

        self.assertEqual(response["clinical_facts_schema_version"], "2.0")
        self.assertEqual([fact["polarity"] for fact in response["clinical_facts"]], ["negative", "uncertain"])
        self.assertEqual(response["clinical_facts"][1]["evidence"]["text"], "不能排除胃体占位")
        self.assertEqual(response["negated_terms"], {"polyp": ["息肉"]})
        self.assertEqual(response["uncertain_terms"], {"tumor_like": ["占位"]})
        self.assertEqual(response["structured"]["pathology_result"], "病理待回报")
        self.assertEqual(response["structured"]["hp_result"], "HP阴性")
        self.assertEqual(response["pathology_status"], "pending")
        self.assertEqual(response["hp_status"], "negative")
        self.assertEqual(response["scene_id"], "tumor_uncertain")
        self.assertEqual(response["case_evidence"]["locations"], ["胃窦", "胃体"])
        self.assertEqual(response["advice_sections"]["evidence"], ["结构化事实可追溯"])

    def test_task_response_serialization_does_not_drop_medical_facts(self) -> None:
        normalized = normalize_ocr_result(_legacy_result(), "request-task", "report.jpg")
        task = AnalysisTaskResponse.model_validate(
            {
                "task_id": "task-facts",
                "kind": "ocr",
                "state": "completed",
                "progress": 100,
                "message": "分析完成",
                "result": normalized,
                "error": None,
            }
        ).model_dump(mode="json")

        self.assertEqual(task["result"]["clinical_facts"][0]["polarity"], "negative")
        self.assertEqual(task["result"]["clinical_facts"][1]["polarity"], "uncertain")
        self.assertEqual(task["result"]["uncertain_terms"], {"tumor_like": ["占位"]})

    def test_uncertain_hp_and_pathology_facts_are_not_upgraded(self) -> None:
        legacy = _legacy_result(hp_result="HP可疑，结果待定")
        legacy["risk_profile"] = {"pathology_status": "malignant"}
        normalized = normalize_ocr_result(legacy, "request-uncertain", "report.jpg")

        self.assertEqual(normalized["hp_status"], "uncertain")
        self.assertEqual(normalized["pathology_status"], "none")
        uncertain_fact = normalized["clinical_facts"][1]
        self.assertEqual(uncertain_fact["polarity"], "uncertain")
        self.assertNotEqual(normalized["pathology_status"], "malignant")

    def test_hp_not_detected_is_negative_not_positive(self) -> None:
        normalized = normalize_ocr_result(
            _legacy_result(hp_result="幽门螺杆菌未检出"),
            "request-hp-negative",
            "report.jpg",
        )
        self.assertEqual(normalized["hp_status"], "negative")

    def test_available_text_confidence_is_preserved_and_invalid_values_are_rejected(self) -> None:
        legacy = _legacy_result()
        legacy["text_confidence"] = 0.82
        self.assertEqual(normalize_ocr_result(legacy, "request-confidence", "report.jpg")["text_confidence"], 0.82)

        legacy["text_confidence"] = 1.5
        self.assertIsNone(normalize_ocr_result(legacy, "request-invalid-confidence", "report.jpg")["text_confidence"])

    def test_legacy_result_without_new_fields_remains_valid(self) -> None:
        normalized = normalize_ocr_result(
            {"raw_text": "普通报告", "fields": {}, "report_suggestion": []},
            "request-legacy",
            "report.jpg",
        )
        response = OcrAnalysisResponse.model_validate(normalized)

        self.assertEqual(response.clinical_facts, [])
        self.assertEqual(response.negated_terms, {})
        self.assertEqual(response.uncertain_terms, {})
        self.assertIsNone(response.pathology_status)
        self.assertEqual(response.hp_status, "not_reported")

    def test_sqlite_round_trip_preserves_structured_medical_evidence(self) -> None:
        exam_store = legacy_bridge._module("exam_store")
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "report.jpg"
            source.write_bytes(b"sanitized-report")
            store = exam_store.ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-facts", "patient-facts")
            legacy = _legacy_result()
            created = store.register_ocr_document_and_record_result(
                "exam-facts",
                str(legacy["raw_text"]),
                source_path=source,
                metadata={"analysis_result": legacy},
            )

            stored = store.get_ocr_document(created["ocr_document_id"])
            restored = json.loads(stored["metadata_json"])["analysis_result"]
            response = OcrAnalysisResponse.model_validate(
                normalize_ocr_result(restored, "request-restored", str(source))
            ).model_dump(mode="json")

            self.assertEqual(response["clinical_facts"][1]["polarity"], "uncertain")
            self.assertEqual(response["scene_id"], "tumor_uncertain")
            self.assertEqual(response["risk_profile"]["pathology_status"], "pending")
            self.assertEqual(response["advice_sections"]["evidence"], ["结构化事实可追溯"])


if __name__ == "__main__":
    unittest.main()
