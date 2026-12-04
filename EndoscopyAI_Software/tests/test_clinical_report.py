from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from core.clinical_report import DISCLAIMER, generate_clinical_report


def _exam() -> dict[str, str]:
    return {
        "patient_id": "XJ202600019876",
        "exam_number": "WJ-2026-0019",
        "exam_type": "电子胃镜",
        "exam_date": "2026-07-10",
    }


def _media() -> list[dict[str, object]]:
    return [
        {
            "media_id": "media-1",
            "source_path": r"C:\case\frame_001.jpg",
            "source_sha256": "a" * 64,
            "quality": {"level": "可判读", "issues": []},
        }
    ]


def _ai(status: str = "POLYP_REVIEW") -> dict[str, object]:
    return {
        "status": status,
        "primary_class": "polyp",
        "model_trigger_score": 0.61,
        "model_trigger_score_available": True,
        "score_scope": "polyp",
        "score_verified": True,
        "findings": [
            {
                "class_name": "polyp",
                "model_trigger_score": 0.61,
                "box": [12, 20, 88, 105],
                "evidence_models": ["main", "polyp_specialist"],
            }
        ],
        "runtime_fingerprint": {
            "models": {"main": {"sha256": "b" * 64}},
            "runtime_script": {"sha256": "c" * 64},
        },
        "thresholds": {"conf": 0.35, "iou": 0.7, "imgsz": 640},
    }


def _ocr() -> dict[str, str]:
    return {
        "patient_name": "张三",
        "age": "58岁",
        "examination_item": "电子胃镜",
        "findings": "胃窦见一处隆起，表面光滑。",
        "diagnostic_opinion": "胃窦隆起性质待定。",
        "original_advice": "建议结合活检病理。",
    }


def _doctor_review() -> dict[str, object]:
    return {
        "final_conclusion": "胃窦局灶隆起，性质待病理复核。",
        "doctor_result": "uncertain",
        "lesions": [
            {
                "location": "胃窦",
                "count": 1,
                "max_diameter": "约6 mm",
                "morphology_description": "局灶隆起",
                "description": "局灶隆起",
                "size": "约6 mm",
                "doctor_assessment": "需结合病理",
                "handling": "已取活检",
            }
        ],
        "image_quality": "清晰，可供复核",
        "recommendations": ["等待病理结果后由消化科医生制定后续方案。"],
    }


class ClinicalReportTests(unittest.TestCase):
    def test_unverified_legacy_max_conf_is_omitted_from_technical_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ai = _ai()
            ai.update(
                {
                    "max_conf": 0.99,
                    "display_confidence": 0.99,
                    "score_verified": False,
                    "score_scope": "",
                }
            )
            result = generate_clinical_report(
                temp,
                _exam(),
                _media(),
                ai,
                _ocr(),
                _doctor_review(),
                {"signed": False, "doctor_name": "李医生"},
            )
            json_data = json.loads(Path(result["json_path"]).read_text(encoding="utf-8"))
            appendix = json_data["technical_appendix"]["ai_evidence"]
            self.assertEqual(appendix["model_trigger_score"], "")

    def test_unsigned_report_is_visibly_a_draft(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ai = _ai()
            ai.update(
                {
                    "diagnosis": "AI直接确诊恶性肿瘤",
                    "prescription": "立即服用某药",
                    "surgery_advice": "必须手术",
                }
            )
            result = generate_clinical_report(
                temp,
                _exam(),
                _media(),
                ai,
                _ocr(),
                _doctor_review(),
                {"signed": False, "doctor_name": "李医生"},
            )
            html_text = Path(result["html_path"]).read_text(encoding="utf-8")
            json_data = json.loads(Path(result["json_path"]).read_text(encoding="utf-8"))
            txt_text = Path(result["txt_path"]).read_text(encoding="utf-8")

            self.assertEqual(result["report_status"], "复核草稿")
            self.assertFalse(result["signed"])
            self.assertIn("class='watermark'>复核草稿", html_text)
            self.assertIn("不得作为归档复核记录使用", html_text)
            self.assertTrue(Path(result["html_path"]).is_file())
            self.assertTrue(Path(result["json_path"]).is_file())
            self.assertTrue(Path(result["txt_path"]).is_file())
            self.assertEqual(json_data["report_status"], "复核草稿")
            self.assertEqual(len(json_data["content_hash"]), 64)
            self.assertEqual(json_data["revision"], 1)
            appendix_position = html_text.index("<details")
            for clinical_label in (
                "患者脱敏ID",
                "检查号",
                "检查类型",
                "检查日期",
                "医生最终复核结论",
                "病灶列表（医生复核）",
                "图像质量",
                "医生建议",
                "复核确认状态",
            ):
                self.assertLess(html_text.index(clinical_label), appendix_position)
            self.assertGreater(html_text.index("POLYP_REVIEW"), appendix_position)
            for forbidden in ("AI直接确诊恶性肿瘤", "立即服用某药", "必须手术"):
                self.assertNotIn(forbidden, html_text)
                self.assertNotIn(forbidden, txt_text)
                self.assertNotIn(forbidden, json.dumps(json_data, ensure_ascii=False))
            self.assertEqual(
                json_data["technical_appendix"]["ai_evidence"][
                    "omitted_ai_clinical_fields"
                ],
                ["diagnosis", "prescription", "surgery_advice"],
            )

            incomplete_signature = generate_clinical_report(
                Path(temp) / "incomplete_signature",
                _exam(),
                _media(),
                _ai(),
                _ocr(),
                _doctor_review(),
                {"signed": True, "doctor_name": "李医生", "signed_at": ""},
            )
            self.assertFalse(incomplete_signature["signed"])
            self.assertEqual(incomplete_signature["report_status"], "复核草稿")

    def test_complete_signature_creates_signed_doctor_report(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            result = generate_clinical_report(
                temp,
                _exam(),
                _media(),
                _ai(),
                _ocr(),
                _doctor_review(),
                {
                    "signed": True,
                    "doctor_name": "阿依古丽",
                    "doctor_id": "D-1008",
                    "department": "消化内科",
                    "signed_at": "2026-07-10 15:30:00",
                    "identity_verified": True,
                },
                revision=3,
            )
            html_text = Path(result["html_path"]).read_text(encoding="utf-8")
            json_data = json.loads(Path(result["json_path"]).read_text(encoding="utf-8"))

            self.assertTrue(result["signed"])
            self.assertEqual(result["report_status"], "本地医生复核确认")
            self.assertEqual(result["revision"], 3)
            self.assertIn("消化内镜医生复核记录", html_text)
            self.assertNotIn("class='watermark'>复核草稿", html_text)
            self.assertIn("阿依古丽", html_text)
            self.assertIn("OCR 结构化来源信息", html_text)
            self.assertIn("胃窦见一处隆起", html_text)
            self.assertEqual(
                json_data["ocr_structured_fields"]["findings"],
                _ocr()["findings"],
            )
            self.assertFalse(json_data["signature"]["identity_service_verified"])
            self.assertEqual(json_data["signature"]["signature_status"], "本地医生复核确认")
            self.assertTrue(result["html_file_hash"])
            self.assertTrue(result["json_file_hash"])
            self.assertTrue(result["txt_file_hash"])
            self.assertEqual(json_data["signature"]["doctor_id"], "D-1008")
            confirmed_ai = json_data["technical_appendix"]["ai_evidence"]
            self.assertEqual(
                set(confirmed_ai), {"status_code", "source_evidence_hash", "reconstruction_provenance"}
            )
            self.assertEqual(confirmed_ai["reconstruction_provenance"], {})
            self.assertNotIn("model_fingerprint", confirmed_ai)
            self.assertNotIn("thresholds", confirmed_ai)

    def test_report_renders_hash_bound_visual_evidence_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            media = _media()
            original_content = b"original-visual-evidence"
            annotated_content = b"annotated-visual-evidence"
            media[0]["report_visual_assets"] = [
                {
                    "label": "原始内镜图",
                    "file_name": "原始内镜图.jpg",
                    "sha256": hashlib.sha256(original_content).hexdigest(),
                    "data_uri": "data:image/jpeg;base64," + base64.b64encode(original_content).decode("ascii"),
                },
                {
                    "label": "AI标注内镜图",
                    "file_name": "AI标注内镜图.jpg",
                    "sha256": hashlib.sha256(annotated_content).hexdigest(),
                    "data_uri": "data:image/jpeg;base64," + base64.b64encode(annotated_content).decode("ascii"),
                },
                {
                    "label": "不应展示的未验证文件",
                    "file_name": "unknown.jpg",
                    "sha256": "",
                    "data_uri": "file:///C:/unknown.jpg",
                },
            ]
            result = generate_clinical_report(
                temp,
                _exam(),
                media,
                _ai(),
                _ocr(),
                _doctor_review(),
                {
                    "signed": True,
                    "doctor_name": "阿依古丽",
                    "signed_at": "2026-07-10 15:30:00",
                },
            )
            html_text = Path(result["html_path"]).read_text(encoding="utf-8")
            txt_text = Path(result["txt_path"]).read_text(encoding="utf-8")
            payload = json.loads(Path(result["json_path"]).read_text(encoding="utf-8"))

            self.assertIn("影像证据（原图与AI标注）", html_text)
            self.assertIn("原始内镜图", html_text)
            self.assertIn("AI标注内镜图", html_text)
            self.assertIn(base64.b64encode(original_content).decode("ascii"), html_text)
            self.assertIn("【影像证据（原图与AI标注）】", txt_text)
            self.assertIn("原始内镜图.jpg", txt_text)
            self.assertNotIn("不应展示的未验证文件", html_text)
            visual_assets = payload["technical_appendix"]["media_evidence"][0]["visual_assets"]
            self.assertEqual([item["label"] for item in visual_assets], ["原始内镜图", "AI标注内镜图"])

    def test_confirmed_positive_record_needs_structured_lesion_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            review = _doctor_review()
            review["doctor_result"] = "true_polyp"
            review["lesions"] = []
            with self.assertRaisesRegex(ValueError, "病灶记录"):
                generate_clinical_report(
                    temp,
                    _exam(),
                    _media(),
                    _ai(),
                    _ocr(),
                    review,
                    {
                        "signed": True,
                        "doctor_name": "阿依古丽",
                        "signed_at": "2026-07-10 15:30:00",
                    },
                )

    def test_all_user_text_is_html_escaped_and_identifiers_are_masked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            exam = _exam()
            exam["patient_id"] = "PATIENT-SECRET"
            exam["exam_type"] = '<script>alert("exam")</script>'
            review = _doctor_review()
            review["final_conclusion"] = '<img src=x onerror="alert(1)">'
            ocr = _ocr()
            ocr["findings"] = "胃窦<svg onload=alert(2)>"
            ai = _ai()
            ai["status"] = "<b>POLYP_REVIEW</b>"
            ai["findings"][0]["class_name"] = "AI确诊胃癌"
            result = generate_clinical_report(
                temp, exam, _media(), ai, ocr, review, {}, revision=1
            )
            html_text = Path(result["html_path"]).read_text(encoding="utf-8")
            json_data = json.loads(Path(result["json_path"]).read_text(encoding="utf-8"))

            self.assertNotIn('<script>alert("exam")</script>', html_text)
            self.assertNotIn('<img src=x onerror="alert(1)">', html_text)
            self.assertNotIn("<svg onload=alert(2)>", html_text)
            self.assertNotIn("<b>POLYP_REVIEW</b>", html_text)
            self.assertNotIn("AI确诊胃癌", html_text)
            self.assertIn("[已排除非技术性AI临床文本]", html_text)
            self.assertIn("&lt;script&gt;", html_text)
            self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", html_text)
            self.assertNotIn("PATIENT-SECRET", html_text)
            self.assertNotEqual(json_data["exam"]["patient_masked_id"], "PATIENT-SECRET")
            self.assertTrue("*" in json_data["exam"]["patient_masked_id"])

    def test_disclaimer_is_present_in_every_format(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            result = generate_clinical_report(
                temp, _exam(), _media(), _ai(), _ocr(), _doctor_review(), {}
            )
            html_text = Path(result["html_path"]).read_text(encoding="utf-8")
            txt_text = Path(result["txt_path"]).read_text(encoding="utf-8")
            json_data = json.loads(Path(result["json_path"]).read_text(encoding="utf-8"))
            self.assertIn(DISCLAIMER, html_text)
            self.assertIn(DISCLAIMER, txt_text)
            self.assertEqual(json_data["disclaimer"], DISCLAIMER)

    def test_draft_displays_local_fusion_while_signed_report_keeps_only_trace(self) -> None:
        fusion = {
            "state": "conflict",
            "risk_level": "review",
            "agreements": [],
            "conflicts": [
                "图像 AI 提示疑似息肉区域，而 OCR 明确写有未见息肉，需核对原图与报告。"
            ],
            "review_focus": ["核对疑似区域与报告描述是否对应同一部位。"],
            "missing_information": ["当前图像模型不能判断病理性质。"],
        }
        with tempfile.TemporaryDirectory() as temp:
            ai = _ai()
            ai["local_fusion_summary"] = fusion
            draft = generate_clinical_report(
                Path(temp) / "draft",
                _exam(),
                _media(),
                ai,
                _ocr(),
                _doctor_review(),
                {"signed": False, "doctor_name": "阿依古丽"},
            )
            draft_html = Path(draft["html_path"]).read_text(encoding="utf-8")
            draft_txt = Path(draft["txt_path"]).read_text(encoding="utf-8")
            draft_json = json.loads(Path(draft["json_path"]).read_text(encoding="utf-8"))
            self.assertIn("本地多源证据核对", draft_html)
            self.assertIn("存在来源冲突", draft_html)
            self.assertIn(fusion["conflicts"][0], draft_html)
            self.assertIn("【本地多源证据核对】", draft_txt)
            self.assertEqual(
                draft_json["technical_appendix"]["ai_evidence"]["fusion_summary"]["state"],
                "conflict",
            )

            signed = generate_clinical_report(
                Path(temp) / "signed",
                _exam(),
                _media(),
                ai,
                _ocr(),
                _doctor_review(),
                {
                    "signed": True,
                    "doctor_name": "阿依古丽",
                    "signed_at": "2026-07-10 15:30:00",
                },
            )
            signed_html = Path(signed["html_path"]).read_text(encoding="utf-8")
            signed_json = json.loads(Path(signed["json_path"]).read_text(encoding="utf-8"))
            self.assertNotIn("本地多源证据核对", signed_html)
            self.assertNotIn(fusion["conflicts"][0], signed_html)
            self.assertEqual(
                set(signed_json["technical_appendix"]["ai_evidence"]),
                {"status_code", "source_evidence_hash", "reconstruction_provenance"},
            )
            self.assertEqual(signed_json["technical_appendix"]["ai_evidence"]["reconstruction_provenance"], {})

    def test_different_evidence_produces_different_reports_and_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            first_dir = Path(temp) / "first"
            second_dir = Path(temp) / "second"
            first = generate_clinical_report(
                first_dir,
                _exam(),
                _media(),
                _ai("POLYP_REVIEW"),
                _ocr(),
                _doctor_review(),
                {},
                revision=1,
            )
            second_ai = _ai("NO_CLEAR_FINDING")
            second_ai["findings"] = []
            second = generate_clinical_report(
                second_dir,
                _exam(),
                _media(),
                second_ai,
                _ocr(),
                _doctor_review(),
                {},
                revision=1,
            )
            first_html = Path(first["html_path"]).read_text(encoding="utf-8")
            second_html = Path(second["html_path"]).read_text(encoding="utf-8")
            self.assertNotEqual(first["content_hash"], second["content_hash"])
            self.assertNotEqual(first_html, second_html)
            self.assertIn("POLYP_REVIEW", first_html)
            self.assertIn("NO_CLEAR_FINDING", second_html)


if __name__ == "__main__":
    unittest.main()
