from __future__ import annotations

import sys
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[2]
LEGACY_ROOT = ROOT / "EndoscopyAI_Software"
if str(LEGACY_ROOT) not in sys.path:
    sys.path.insert(0, str(LEGACY_ROOT))

from core.exam_store import ExamStore  # noqa: E402

from backend_api import media_grants  # noqa: E402
from backend_api.app import create_app  # noqa: E402
from backend_api.case_service import CaseService, CaseServiceError  # noqa: E402
from backend_api.schemas import (  # noqa: E402
    DoctorReviewSaveRequest,
    DoctorReviewSignRequest,
    ReportRequest,
)


class OcrOnlyReviewContractTests(unittest.TestCase):
    def test_ocr_only_case_can_be_signed_reported_and_completed_without_image_ai(self) -> None:
        with TemporaryDirectory() as temporary, patch.dict(
            os.environ,
            {"ENDOSCOPY_AI_DATA_DIR": temporary},
        ):
            root = Path(temporary)
            source = root / "report.txt"
            source.write_text("检查所见：结肠黏膜未见明确异常。诊断意见：未见明确异常。", encoding="utf-8")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-ocr-complete", "patient-ocr-complete")
            analysis_result = {
                "raw_text": source.read_text(encoding="utf-8"),
                "source_mode": "reanalyze",
                "manual_corrected": True,
                "structured": {
                    "findings_text": "结肠黏膜未见明确异常",
                    "diagnosis_text": "未见明确异常",
                },
                "matched_rules": [],
                "matched_rule_ids": [],
                "suggestions": ["由医生结合完整检查记录确认。"],
                "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
            }
            document = store.register_ocr_document_and_record_result(
                "exam-ocr-complete",
                analysis_result["raw_text"],
                source_path=source,
                metadata={"analysis_result": analysis_result},
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]

            draft = service.save_doctor_review(
                "exam-ocr-complete",
                DoctorReviewSaveRequest(
                    decision="excluded",
                    note="已逐项核对 OCR 原文与结构化字段。",
                    reviewed_by="医生甲",
                    ocr_document_id=str(document["ocr_document_id"]),
                    conclusion="本次报告文字未提示明确异常。",
                    evidence="经人工核对的 OCR 原文和结构化检查所见。",
                    doctor_result="no_abnormality",
                    recommendations=["按临床常规随访；出现不适及时就诊。"],
                    disposition_advice="门诊随访。",
                    structured_lesions=[],
                ),
            )
            signed = service.sign_doctor_review(
                "exam-ocr-complete",
                DoctorReviewSignRequest(
                    ai_run_id=None,
                    review_id=str(draft["review_id"]),
                    signer="医生甲",
                ),
            )
            report = service.generate_report(
                ReportRequest(
                    exam_id="exam-ocr-complete",
                    ai_run_id=None,
                    review_id=str(signed["review_id"]),
                    ocr_document_id=str(document["ocr_document_id"]),
                    format="pdf",
                ),
            )

            self.assertIsNone(signed["ai_run_id"])
            self.assertEqual(signed["ocr_document_id"], document["ocr_document_id"])
            self.assertEqual(signed["sign_status"], "signed")
            self.assertIsNone(report["ai_run_id"])
            self.assertEqual(report["ocr_document_id"], document["ocr_document_id"])
            self.assertEqual(report["report_status"], "signed")
            self.assertTrue(report["content_base64"])
            self.assertEqual(service.get_case("exam-ocr-complete")["status"], "completed")
            reopened = service.get_report_artifact(str(report["report_id"]))
            self.assertEqual(reopened["content_sha256"], report["content_sha256"])

    def test_ocr_only_review_draft_round_trips_without_fake_image_run(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "report.txt"
            source.write_text("检查所见：胃窦息肉。诊断意见：胃息肉。", encoding="utf-8")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-ocr-only", "patient-ocr")
            analysis_result = {
                "raw_text": source.read_text(encoding="utf-8"),
                "source_mode": "reanalyze",
                "manual_corrected": True,
                "structured": {"findings_text": "胃窦息肉", "diagnosis_text": "胃息肉"},
                "matched_rules": ["息肉复核"],
                "matched_rule_ids": ["polyp_review"],
                "suggestions": ["建议医生核对原报告。"],
                "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
            }
            document = store.register_ocr_document_and_record_result(
                "exam-ocr-only",
                analysis_result["raw_text"],
                source_path=source,
                metadata={"analysis_result": analysis_result},
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            saved = service.save_doctor_review("exam-ocr-only", DoctorReviewSaveRequest(
                decision="needs_more_data",
                note="已核对 OCR 原文，等待医生补充影像。",
                reviewed_by="医生甲",
                ocr_document_id=str(document["ocr_document_id"]),
                conclusion="报告文字提示胃息肉，待结合原始影像复核。",
                evidence="OCR 原文与结构化字段，尚无图像 AI 运行。",
                doctor_result="not_documented",
                recommendations=["补充原始内镜图像后复核。"],
                disposition_advice="门诊复核。",
                structured_lesions=[],
            ))

            self.assertIsNone(saved["ai_run_id"])
            self.assertEqual(saved["ocr_document_id"], document["ocr_document_id"])
            detail = service.get_case("exam-ocr-only")
            self.assertIsNone(detail["ai_analysis"])
            self.assertEqual(detail["review"]["review_id"], saved["review_id"])
            self.assertEqual(detail["review"]["ocr_document_id"], document["ocr_document_id"])
            self.assertEqual(detail["status"], "review_draft")

            revised = service.save_doctor_review("exam-ocr-only", DoctorReviewSaveRequest(
                decision="needs_more_data",
                note="已再次核对 OCR 原文，继续等待原始影像。",
                reviewed_by="医生甲",
                ocr_document_id=str(document["ocr_document_id"]),
                previous_review_id=str(saved["review_id"]),
                conclusion="报告文字提示胃息肉，第二版仍需结合原始影像复核。",
                evidence="OCR 原文与结构化字段，第二版修订仍无图像 AI 运行。",
                doctor_result="not_documented",
                recommendations=["补充原始内镜图像后复核。"],
                disposition_advice="门诊复核。",
                structured_lesions=[],
            ))
            self.assertIsNone(revised["ai_run_id"])
            self.assertEqual(revised["ocr_document_id"], document["ocr_document_id"])
            self.assertEqual(revised["revision"], 2)

            with self.assertRaises(CaseServiceError) as blocked:
                service.persist_image_analysis("exam-ocr-only", str(source), {})
            self.assertEqual(blocked.exception.code, "CASE_REVIEW_EXISTS")

    def test_image_job_api_enforces_review_lineage_gate_before_starting_task(self) -> None:
        with TemporaryDirectory() as temporary, patch.dict(
            os.environ,
            {"ENDOSCOPY_AI_DATA_DIR": str(Path(temporary) / "app-data")},
        ), patch.object(media_grants, "_preflight_media", lambda _path, _kind: None):
            source = Path(temporary) / "image.png"
            source.write_bytes(b"\x89PNG\r\n\x1a\nreview-lineage-contract")
            app = create_app(api_token="review-lineage-token", instance_nonce="review-lineage")
            self.addCleanup(app.state.tasks._executor.shutdown, wait=True, cancel_futures=True)
            self.addCleanup(app.state.tasks._cpu_executor.shutdown, wait=True, cancel_futures=True)
            client = TestClient(app)
            self.addCleanup(client.close)
            headers = {"X-Workstation-Token": "review-lineage-token"}
            grant = client.post(
                "/api/v1/media/grants",
                headers=headers,
                json={"source_path": str(source.resolve())},
            )
            self.assertEqual(grant.status_code, 200, grant.text)

            with patch.object(
                app.state.case_service,
                "assert_image_analysis_allowed",
                side_effect=CaseServiceError(
                    "CASE_REVIEW_EXISTS",
                    "该病例已有医生复核版本。为保留版本链，请新建检查编号后再分析新图片。",
                ),
            ) as lineage_gate:
                response = client.post(
                    "/api/v1/analysis/image/jobs",
                    headers=headers,
                    json={"source_grant_id": grant.json()["grant_id"], "exam_id": "reviewed-exam"},
                )

            self.assertNotEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["code"], "CASE_REVIEW_EXISTS")
            lineage_gate.assert_called_once_with("reviewed-exam")
            self.assertFalse(app.state.tasks.has_active_case_task("reviewed-exam"))


if __name__ == "__main__":
    unittest.main()
