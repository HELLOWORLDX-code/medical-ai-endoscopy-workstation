"""Contract tests for formal PDF and DOCX exports.

The binary-rendering test is skipped when optional document dependencies are
not installed. Packaging validation must run it in the clean Windows build VM.
"""

from __future__ import annotations

import importlib.util
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend_api.document_export import DocumentExportError, _pdf_lines, export_report_document
from backend_api.case_service import _report_visible_doctor_text
from backend_api import legacy_bridge
from backend_api.schemas import ReportRequest


DISCLAIMER = "AI结果仅供医生复核参考，不作为独立诊断结论。"


class DocumentExportContractTests(unittest.TestCase):
    @staticmethod
    def _bound_media() -> list[dict]:
        return [{"media_id": "media-001", "kind": "image", "source_hash": "a" * 64}]

    @staticmethod
    def _doctor_review() -> dict:
        return {
            "final_conclusion": "乙状结肠息肉，已活检。",
            "doctor_result": "true_polyp",
            "recommendations": ["6个月后复查内镜", "如有便血及时就诊"],
            "disposition_record": "结合病理结果制定后续处置。",
            "structured_lesions": [{
                "location": "乙状结肠",
                "count": 1,
                "max_diameter": "6 mm",
                "morphology_description": "无蒂隆起",
                "doctor_assessment": "医生确认息肉",
                "handling": "已活检",
            }],
            "reviewer": "医生甲",
            "revision": 1,
            "signature": {
                "signed": True,
                "doctor_name": "医生甲",
                "signed_at": "2026-07-19T10:00:00+00:00",
            },
        }

    @staticmethod
    def _relative_map_provenance() -> dict:
        return {
            "state": "completed",
            "source_video_sha256": "b" * 64,
            "source_window_start_ms": 1200,
            "source_window_end_ms": 5800,
            "frame_count_used": 18,
            "accepted_pairs": 8,
            "calibration_used": True,
            "metric_scale_available": False,
            "mesh_generated": False,
            "reconstruction_quality": {
                "state": "relative_map_candidate",
                "score": 84.5,
                "valid_frames": 16,
                "checked_frames": 18,
            },
        }

    def test_html_json_and_txt_share_doctor_advice_and_structured_lesions(self) -> None:
        with TemporaryDirectory() as temporary:
            generated = legacy_bridge.generate_clinical_report(
                Path(temporary),
                {"exam_id": "exam-contract", "patient_id": "patient-001"},
                self._bound_media(),
                {"status": "POLYP_REVIEW"},
                {},
                self._doctor_review(),
            )
            html = Path(generated["html_path"]).read_text(encoding="utf-8")
            text = Path(generated["txt_path"]).read_text(encoding="utf-8")
            document = json.loads(Path(generated["json_path"]).read_text(encoding="utf-8"))
            json_text = json.dumps(document, ensure_ascii=False)
            content_hash = generated["content_hash"]
            self.assertEqual(document["content_hash"], content_hash)
            for rendered in (html, text, json_text):
                self.assertIn("6个月后复查内镜", rendered)
                self.assertIn("结合病理结果制定后续处置", rendered)
                self.assertIn("乙状结肠", rendered)
                self.assertIn("6 mm", rendered)
                self.assertIn("已活检", rendered)
                self.assertIn(DISCLAIMER, rendered)
                self.assertNotIn("医生尚未填写复核建议", rendered)
                self.assertIn(content_hash, rendered)
            self.assertEqual(
                document["clinical_review"]["recommendations"],
                ["6个月后复查内镜", "如有便血及时就诊"],
            )
            self.assertEqual(document["clinical_review"]["doctor_result"], "true_polyp")
            self.assertEqual(document["clinical_review"]["doctor_result_label"], "确认息肉")
            for rendered in (html, text):
                self.assertIn("医生复核分类", rendered)
                self.assertIn("确认息肉", rendered)
                self.assertEqual(rendered.count(document["clinical_review"]["recommendations"][0]), 1)

    def test_report_visibly_separates_local_models_cloud_ai_and_doctor_result(self) -> None:
        review = self._doctor_review()
        review["external_ai_assistance"] = [{
            "draft_id": "cloud-draft-001",
            "provider": "DeepSeek",
            "model": "deepseek-v4-flash",
            "prompt_version": "cloud-evidence-advice-json-v2",
            "generated_at": "2026-07-22T16:20:00+08:00",
            "content": "\n".join([
                "AI病例专属建议",
                "- [AI结论草稿] 本地图像 AI 提示一处疑似息肉候选区域，需医生结合原图确认。",
                "- [AI复核依据] 候选区域模型触发分数为 82%，当前缺少病理结果。",
                "- [AI建议] 请结合原图核对疑似息肉区域的部位、数量、最大径和表面形态。",
                "- [信息缺口] 尚缺少病理结果。",
                "- [AI随访提示] 后续安排由医生根据复核结果决定。",
                "本地事实引用",
                "- [事实引用] F-IMG-002",
                "字段校验说明",
                "- [字段未采用] reviewEvidenceDraft：包含未确认医学术语",
                "AI结果仅供医生复核参考，不作为独立诊断结论。",
            ]),
            "output_sha256": "c" * 64,
            "review_state": "doctor_quoted",
        }]
        ai_evidence = {
            "status": "HIGH_PRIORITY_POLYP",
            "primary_class": "polyp",
            "score_scope": "polyp",
            "score_verified": True,
            "model_trigger_score_available": True,
            "model_trigger_score": 0.82,
            "findings": [{"label": "polyp", "confidence": 0.82, "box": [20, 30, 90, 110]}],
        }
        with TemporaryDirectory() as temporary:
            generated = legacy_bridge.generate_clinical_report(
                Path(temporary),
                {"exam_id": "exam-ai-visible", "patient_id": "patient-001"},
                self._bound_media(),
                ai_evidence,
                {},
                review,
            )
            html = Path(generated["html_path"]).read_text(encoding="utf-8")
            text = Path(generated["txt_path"]).read_text(encoding="utf-8")
            document = json.loads(Path(generated["json_path"]).read_text(encoding="utf-8"))
            for rendered in (html, text):
                self.assertIn("消化内镜 AI 辅助医生复核报告", rendered)
                self.assertIn("本地三模型 AI 辅助分析", rendered)
                self.assertIn("智能辅助整合意见", rendered)
                self.assertIn("病例专属医生复核清单", rendered)
                self.assertIn("AI 初步结论", rendered)
                self.assertIn("请结合原图核对疑似息肉区域", rendered)
                self.assertIn("影像真实性与病灶核对", rendered)
                self.assertIn("建议补全的检查记录", rendered)
                self.assertIn("后续处置讨论路径", rendered)
                self.assertIn("皱襞切线、残渣、泡沫、镜面反光", rendered)
                self.assertIn("AI 候选框像素范围不能直接换算为毫米", rendered)
                self.assertIn("最终性质及后续复查间隔应以病理结果", rendered)
                self.assertIn("已纳入待医生确认的复核草稿", rendered)
                self.assertNotIn("cloud-draft-001", rendered)
                self.assertNotIn("DeepSeek", rendered)
                self.assertNotIn("deepseek-v4-flash", rendered)
                self.assertNotIn("F-IMG-002", rendered)
                self.assertNotIn("字段校验说明", rendered)
                self.assertNotIn("reviewEvidenceDraft", rendered)
                self.assertNotIn("输出 SHA-256", rendered)
                self.assertIn(DISCLAIMER, rendered)
            self.assertEqual(
                document["clinical_review"]["external_ai_assistance"][0]["review_state"],
                "doctor_quoted",
            )
            self.assertEqual(
                document["clinical_review"]["external_ai_assistance"][0]["draft_id"],
                "cloud-draft-001",
            )
            local_guidance = document["technical_appendix"]["local_review_guidance"]
            self.assertIn("不等同于恶性风险分级或病理诊断", local_guidance["summary"])
            self.assertGreaterEqual(len(local_guidance["verification"]), 3)
            self.assertGreaterEqual(len(local_guidance["next_steps"]), 4)
            self.assertIn("F-IMG-002", document["clinical_review"]["external_ai_assistance"][0]["content"])

    def test_video_report_preserves_source_and_keyframe_timestamps(self) -> None:
        ai_evidence = {
            "source_type": "video_keyframe_reviews",
            "status": "not_applicable",
            "findings": [],
            "video_keyframe_reviews": [{
                "frame_index": 125,
                "timestamp_ms": 4200,
                "label": "疑似息肉",
                "decision": "confirmed",
            }],
        }
        with TemporaryDirectory() as temporary:
            generated = legacy_bridge.generate_clinical_report(
                Path(temporary),
                {"exam_id": "exam-video-visible", "patient_id": "patient-001"},
                self._bound_media(),
                ai_evidence,
                {},
                self._doctor_review(),
            )
            html = Path(generated["html_path"]).read_text(encoding="utf-8")
            text = Path(generated["txt_path"]).read_text(encoding="utf-8")
            document = json.loads(Path(generated["json_path"]).read_text(encoding="utf-8"))
            for rendered in (html, text):
                self.assertIn("视频关键帧医生复核", rendered)
                self.assertIn("4.20 秒", rendered)
                self.assertIn("125", rendered)
                self.assertNotIn("本地三模型 AI 辅助分析", rendered)
            normalized_ai = document["technical_appendix"]["ai_evidence"]
            self.assertEqual(normalized_ai["source_type"], "video_keyframe_reviews")
            self.assertEqual(normalized_ai["video_keyframes"][0]["timestamp_ms"], 4200)

    def test_doctor_facing_report_text_excludes_embedded_ai_audit_payload(self) -> None:
        draft_id = "external_ai_draft_123"
        audit_payload = (
            f"医生补充的独立复核依据。\n【外部AI建议稿：{draft_id}】\n"
            "AI病例专属建议\n- [事实引用] F-IMG-002\n字段校验说明"
        )
        self.assertEqual(
            _report_visible_doctor_text(audit_payload),
            "医生补充的独立复核依据。",
        )
        self.assertEqual(
            _report_visible_doctor_text(
                "【云端 AI 复核草稿，待医生确认】\n本地图像 AI 提示疑似息肉候选区域。"
            ),
            "本地图像 AI 提示疑似息肉候选区域。",
        )

    def test_signed_report_omits_empty_advice_placeholder(self) -> None:
        review = self._doctor_review()
        review["recommendations"] = []
        with TemporaryDirectory() as temporary:
            generated = legacy_bridge.generate_clinical_report(
                Path(temporary),
                {"exam_id": "exam-contract", "patient_id": "patient-001"},
                self._bound_media(),
                {"status": "NO_CLEAR_FINDING"},
                {},
                review,
            )
            html = Path(generated["html_path"]).read_text(encoding="utf-8")
            text = Path(generated["txt_path"]).read_text(encoding="utf-8")
            for rendered in (html, text):
                self.assertNotIn("医生尚未填写复核建议", rendered)
                self.assertNotIn("医生建议", rendered)

    def test_signed_report_preserves_safe_relative_map_provenance(self) -> None:
        with TemporaryDirectory() as temporary:
            generated = legacy_bridge.generate_clinical_report(
                Path(temporary),
                {"exam_id": "exam-contract", "patient_id": "patient-001"},
                self._bound_media(),
                {
                    "status": "POLYP_REVIEW",
                    "reconstruction_provenance": self._relative_map_provenance(),
                },
                {},
                self._doctor_review(),
            )
            html = Path(generated["html_path"]).read_text(encoding="utf-8")
            text = Path(generated["txt_path"]).read_text(encoding="utf-8")
            document = json.loads(Path(generated["json_path"]).read_text(encoding="utf-8"))
            for rendered in (html, text):
                self.assertIn("连续视频空间重建记录", rendered)
                self.assertIn("相对稀疏点云", rendered)
                self.assertIn("无毫米尺度；未生成网格", rendered)
                self.assertIn("b" * 64, rendered)
                self.assertIn("不可用于毫米测量", rendered)
            provenance = document["technical_appendix"]["ai_evidence"]["reconstruction_provenance"]
            self.assertEqual(provenance["representation"], "relative_sparse_point_cloud")
            self.assertFalse(provenance["metric_scale_available"])
            self.assertFalse(provenance["mesh_generated"])
            self.assertEqual(provenance["source_video_sha256"], "b" * 64)

    def test_signed_report_requires_bound_source_hash_in_core_renderer(self) -> None:
        with TemporaryDirectory() as temporary:
            with self.assertRaises(legacy_bridge.LegacyBridgeError):
                legacy_bridge.generate_clinical_report(
                    Path(temporary),
                    {"exam_id": "exam-contract", "patient_id": "patient-001"},
                    [],
                    {"status": "POLYP_REVIEW"},
                    {},
                    self._doctor_review(),
                )
    def test_report_contract_accepts_pdf_and_docx(self) -> None:
        for report_format in ("pdf", "docx"):
            request = ReportRequest(
                exam_id="exam-001",
                ai_run_id="ai-001",
                review_id="review-001",
                format=report_format,
            )
            self.assertEqual(request.format, report_format)

    def test_export_refuses_source_without_mandatory_notice(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "report.txt"
            source.write_text("医生复核报告\n缺少固定安全提示\n", encoding="utf-8")
            with self.assertRaises(DocumentExportError) as raised:
                export_report_document("pdf", source, root / "output")
            self.assertEqual(raised.exception.code, "REPORT_EXPORT_UNAVAILABLE")

    def test_pdf_line_wrapper_preserves_chinese_content(self) -> None:
        source = "【医生最终复核结论】\n" + "胃窦黏膜复核内容" * 20
        lines = _pdf_lines(source, width_units=24)
        self.assertEqual(lines[0], "【医生最终复核结论】")
        self.assertEqual("".join(lines[1:]), "胃窦黏膜复核内容" * 20)

    def test_failed_render_removes_partial_temporary_artifact(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "临床复核报告_exam-001_v1.txt"
            source.write_text(f"复核草稿\n{DISCLAIMER}\n", encoding="utf-8")
            destination = root / "pdf"

            def fail_after_partial_write(_text: str, output: Path, _assets: list[dict]) -> None:
                output.write_bytes(b"partial-pdf")
                raise RuntimeError("simulated render failure")

            with patch("backend_api.document_export._render_pdf", side_effect=fail_after_partial_write):
                with self.assertRaises(DocumentExportError):
                    export_report_document("pdf", source, destination)

            self.assertEqual(list(destination.glob("*")), [])

    @unittest.skipUnless(
        importlib.util.find_spec("docx") is not None and importlib.util.find_spec("pymupdf") is not None,
        "PDF/DOCX dependencies are not installed in this interpreter.",
    )
    def test_binary_exports_have_expected_signatures_and_hashes(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            generated = legacy_bridge.generate_clinical_report(
                root / "source",
                {"exam_id": "exam-001", "patient_id": "patient-001"},
                self._bound_media(),
                {"status": "POLYP_REVIEW"},
                {},
                self._doctor_review(),
            )
            source = Path(generated["txt_path"])
            content_hash = generated["content_hash"]
            pdf = export_report_document("pdf", source, root / "pdf")
            docx = export_report_document("docx", source, root / "docx")
            pdf_path = Path(pdf["pdf_path"])
            docx_path = Path(docx["docx_path"])
            pdf_bytes = pdf_path.read_bytes()
            docx_bytes = docx_path.read_bytes()
            self.assertEqual(pdf_bytes[:4], b"%PDF")
            self.assertEqual(docx_bytes[:2], b"PK")
            self.assertEqual(pdf["pdf_file_hash"], sha256(pdf_bytes).hexdigest())
            self.assertEqual(docx["docx_file_hash"], sha256(docx_bytes).hexdigest())

            import pymupdf
            from docx import Document

            with pymupdf.open(pdf_path) as document:
                pdf_text = "\n".join(page.get_text() for page in document)
            word_document = Document(docx_path)
            docx_text = "\n".join(paragraph.text for paragraph in word_document.paragraphs)
            for exported_text in (pdf_text, docx_text):
                exported_text = exported_text.replace("\N{NO-BREAK SPACE}", " ")
                self.assertIn("医生最终复核结论", exported_text)
                self.assertIn("6个月后复查内镜", exported_text)
                self.assertIn("结合病理结果制定后续处置", exported_text)
                self.assertIn("乙状结肠", exported_text)
                self.assertIn("6 mm", exported_text)
                self.assertIn("已活检", exported_text)
                self.assertIn("医生复核分类", exported_text)
                self.assertIn("确认息肉", exported_text)
                self.assertNotIn("医生尚未填写复核建议", exported_text)
                self.assertIn(DISCLAIMER, exported_text)
                # The PDF renderer may wrap the visible 64-character hash across lines.
                self.assertIn(content_hash, "".join(exported_text.split()))

    @unittest.skipUnless(
        importlib.util.find_spec("PIL") is not None
        and importlib.util.find_spec("docx") is not None
        and importlib.util.find_spec("pymupdf") is not None,
        "Image and document dependencies are not installed in this interpreter.",
    )
    def test_binary_exports_embed_bound_original_and_ai_annotation_images(self) -> None:
        from PIL import Image
        import pymupdf
        from docx import Document

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "临床复核报告_exam-001_v1.txt"
            source.write_text(f"消化内镜医生复核记录\n{DISCLAIMER}\n", encoding="utf-8")
            original = root / "原始内镜图.jpg"
            annotated = root / "AI标注内镜图.jpg"
            Image.new("RGB", (120, 80), (72, 82, 96)).save(original, "JPEG")
            Image.new("RGB", (120, 80), (160, 48, 48)).save(annotated, "JPEG")
            visual_assets = [
                {"label": "原始内镜图", "path": original},
                {"label": "AI标注内镜图", "path": annotated},
            ]

            pdf = export_report_document("pdf", source, root / "pdf", visual_assets)
            docx = export_report_document("docx", source, root / "docx", visual_assets)

            with pymupdf.open(pdf["pdf_path"]) as document:
                self.assertGreaterEqual(document.page_count, 3)
                pdf_text = "\n".join(page.get_text() for page in document)
            word_document = Document(docx["docx_path"])
            self.assertEqual(len(word_document.inline_shapes), 2)
            self.assertIn("原始内镜图", pdf_text)
            self.assertIn("AI标注内镜图", pdf_text)


if __name__ == "__main__":
    unittest.main()
