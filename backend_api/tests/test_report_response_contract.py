"""Service-level binding and integrity contract for downloadable reports."""

from __future__ import annotations

import base64
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend_api.case_service import CaseService, CaseServiceError, _prepare_report_visual_assets
from backend_api.document_export import DocumentExportError
from backend_api.schemas import DoctorReviewSignRequest, FusionConfirmationRequest, FusionConfirmationResponse, ReportRequest, ReportResponse


DISCLAIMER = "AI结果仅供医生复核参考，不作为独立诊断结论。"


def _payload_hash(value: object) -> str:
    return sha256(json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")).hexdigest()


class _ReportStoreFixture:
    def __init__(self) -> None:
        self._source_directory = TemporaryDirectory()
        self.source_path = Path(self._source_directory.name) / "fixture-source.png"
        from PIL import Image

        Image.new("RGB", (160, 100), (82, 96, 108)).save(self.source_path, "PNG")
        self.source_hash = sha256(self.source_path.read_bytes()).hexdigest()
        self.review_decision = "confirmed"
        self.review_sign_status = "draft"
        self.latest_ocr_document_id = "ocr-current"

    def close(self) -> None:
        self._source_directory.cleanup()

    @staticmethod
    def _doctor_clinical() -> dict:
        return {
            "doctor_result": "true_polyp",
            "recommendations": ["6个月后复查内镜", "如有便血及时就诊"],
            "disposition_advice": "结合病理结果制定后续处置。",
            "structured_lesions": [{
                "location": "乙状结肠",
                "count": 1,
                "max_diameter": "6 mm",
                "morphology_description": "无蒂隆起",
                "doctor_assessment": "医生确认息肉",
                "handling": "已活检",
            }],
        }

    def get_exam(self, exam_id: str):
        return {"exam_id": exam_id, "patient_id": "patient-001", "exam_type": "消化内镜检查", "info_hash": "c" * 64}

    def list_media(self, exam_id: str):
        return [{"media_id": "media-001", "kind": "image", "created_at": "2026-07-15T08:00:00Z"}]

    def list_ai_runs(self, exam_id: str):
        result = {"status": "POLYP_REVIEW", "findings": []}
        return [{
            "ai_run_id": "ai-current",
            "exam_id": exam_id,
            "media_id": "media-001",
            "status": "completed",
            "result_json": json.dumps(result, ensure_ascii=False),
            "result_hash": _payload_hash(result),
        }]

    def get_ai_run(self, ai_run_id: str):
        exam_id = "exam-current" if ai_run_id == "ai-current" else "exam-other"
        result = {"status": "POLYP_REVIEW", "findings": []}
        return {
            "ai_run_id": ai_run_id,
            "exam_id": exam_id,
            "media_id": "media-001",
            "status": "completed",
            "result_json": json.dumps(result, ensure_ascii=False),
            "result_hash": _payload_hash(result),
        }

    def list_reviews(self, exam_id: str, ai_run_id: str | None = None):
        if ai_run_id != "ai-current":
            return []
        evidence = {"decision": self.review_decision, "doctor_evidence": "内镜图像与检查记录", "note": "保留随访"}
        doctor_clinical = self._doctor_clinical()
        review = {
            "review_id": "review-current",
            "exam_id": exam_id,
            "lesion_id": "",
            "ai_run_id": "ai-current",
            "conclusion": "医生确认需结合完整检查复核。",
            "reviewer": "复核医生",
            "revision": 2,
            "evidence_json": json.dumps(evidence, ensure_ascii=False),
            "doctor_clinical_json": json.dumps(doctor_clinical, ensure_ascii=False),
            "sign_status": self.review_sign_status,
            "signed_at": "2026-07-15T11:00:00Z" if self.review_sign_status == "signed" else "",
        }
        review["content_hash"] = _payload_hash({
            "exam_id": exam_id,
            "lesion_id": "",
            "ai_run_id": "ai-current",
            "reviewer": "复核医生",
            "conclusion": "医生确认需结合完整检查复核。",
            "evidence": evidence,
            "sign_status": self.review_sign_status,
            "doctor_clinical": doctor_clinical,
        })
        return [review]

    def get_review(self, review_id: str):
        current = review_id == "review-current"
        exam_id = "exam-current" if current else "exam-other"
        ai_run_id = "ai-current" if current else "ai-other"
        evidence = {"decision": self.review_decision, "doctor_evidence": "内镜图像与检查记录", "note": "保留随访"}
        doctor_clinical = self._doctor_clinical()
        review = {
            "review_id": review_id,
            "exam_id": exam_id,
            "lesion_id": "",
            "ai_run_id": ai_run_id,
            "reviewer": "复核医生",
            "conclusion": "医生确认需结合完整检查复核。",
            "evidence_json": json.dumps(evidence, ensure_ascii=False),
            "doctor_clinical_json": json.dumps(doctor_clinical, ensure_ascii=False),
            "sign_status": self.review_sign_status,
            "signed_at": "2026-07-15T11:00:00Z" if self.review_sign_status == "signed" else "",
        }
        review["content_hash"] = _payload_hash({
            "exam_id": exam_id,
            "lesion_id": "",
            "ai_run_id": ai_run_id,
            "reviewer": "复核医生",
            "conclusion": "医生确认需结合完整检查复核。",
            "evidence": evidence,
            "sign_status": self.review_sign_status,
            "doctor_clinical": doctor_clinical,
        })
        return review

    def create_review_revision(self, previous_review_id: str, reviewer: str, conclusion: str, evidence: dict, *, doctor_clinical: dict | None = None, sign_status: str, actor: str):
        previous = self.get_review(previous_review_id)
        signed = {
            **previous,
            "review_id": "review-signed",
            "previous_review_id": previous_review_id,
            "reviewer": reviewer,
            "conclusion": conclusion,
            "evidence_json": json.dumps(evidence, ensure_ascii=False),
            "doctor_clinical_json": json.dumps(doctor_clinical or {}, ensure_ascii=False),
            "sign_status": sign_status,
            "revision": 3,
            "signed_at": "2026-07-15T11:00:00Z",
            "created_at": "2026-07-15T11:00:00Z",
        }
        signed["content_hash"] = _payload_hash({
            "exam_id": signed["exam_id"],
            "lesion_id": signed["lesion_id"],
            "ai_run_id": signed["ai_run_id"],
            "reviewer": reviewer,
            "conclusion": conclusion,
            "evidence": evidence,
            "sign_status": sign_status,
            "doctor_clinical": doctor_clinical or {},
        })
        return signed

    def list_ocr_documents(self, exam_id: str):
        documents = [self.get_ocr_document("ocr-current")]
        if self.latest_ocr_document_id != "ocr-current":
            documents.append(self.get_ocr_document(self.latest_ocr_document_id))
        return documents

    def get_media(self, media_id: str):
        return {
            "media_id": media_id,
            "exam_id": "exam-current",
            "source_path": str(self.source_path),
            "source_hash": self.source_hash,
            "exam_info_hash": "c" * 64,
        }

    def assert_video_source_bound(self, exam_id: str, source_hash: str):
        if exam_id != "exam-current" or source_hash != "a" * 64:
            raise CaseServiceError("VIDEO_EXAM_MISMATCH", "video source mismatch")
        return True

    def get_reconstruction_record(self, reconstruction_id: str):
        if reconstruction_id != "reconstruction-current":
            raise CaseServiceError("RECONSTRUCTION_NOT_FOUND", "空间重建记录不存在。")
        provenance = {
            "state": "completed",
            "source_video_sha256": "a" * 64,
            "source_window_start_ms": 500,
            "source_window_end_ms": 2200,
            "frame_count_used": 10,
            "accepted_pairs": 4,
            "calibration_used": False,
            "metric_scale_available": False,
            "mesh_generated": False,
            "reconstruction_quality": {
                "state": "relative_map_only",
                "score": 72.0,
                "valid_frames": 8,
                "checked_frames": 10,
            },
        }
        result = {"reconstruction_provenance": provenance}
        return {
            "reconstruction_id": reconstruction_id,
            "exam_id": "exam-current",
            "video_source_hash": "a" * 64,
            "result_json": json.dumps(result, ensure_ascii=False),
            "result_hash": _payload_hash(result),
        }

    def get_ocr_document(self, ocr_document_id: str):
        metadata = {"analysis_result": {"fields": {"diagnosis": ocr_document_id}}}
        return {
            "ocr_document_id": ocr_document_id,
            "exam_id": "exam-current",
            "source_hash": ("b" if ocr_document_id == "ocr-current" else "d") * 64,
            "exam_info_hash": "c" * 64,
            "extracted_text_hash": "e" * 64,
            "status": "analyzed",
            "metadata_json": json.dumps(metadata),
            "result_hash": _payload_hash(metadata),
        }

    def validate_fusion_confirmation(self, exam_id: str, confirmation_id: str, **binding):
        if (
            exam_id != "exam-current"
            or confirmation_id != "fusion-current"
            or binding.get("media_id") != "media-001"
            or binding.get("ocr_document_id") != "ocr-current"
            or binding.get("ai_run_id") != "ai-current"
            or binding.get("exam_info_hash") != "c" * 64
            or binding.get("media_source_hash") != self.source_hash
            or binding.get("document_source_hash") != "b" * 64
        ):
            raise CaseServiceError("FUSION_CONFIRMATION_MISMATCH", "图文关联确认不匹配。")
        return {
            "confirmation_id": confirmation_id,
            "confirmation_json": json.dumps({"ocr_extracted_text_hash": "e" * 64}),
        }

    def confirm_fusion(self, exam_id: str, ai_run_id: str, ocr_document_id: str, **binding):
        self.confirmed_binding = {"exam_id": exam_id, "ai_run_id": ai_run_id, "ocr_document_id": ocr_document_id, **binding}
        return {
            "confirmation_id": "fusion-created",
            "confirmed_at": "2026-07-15T09:00:00Z",
            "confirmed_by": binding["confirmed_by"],
        }

    def create_report(self, exam_id: str, content: dict, *, fusion_confirmation_id=None, status="draft", **_kwargs):
        ocr_keys = {key for key in content if str(key).startswith("ocr_")}
        if ocr_keys:
            required = {"ocr_document_id", "ocr_source_hash", "ocr_extracted_text_hash"}
            if not required.issubset(content):
                raise CaseServiceError("OCR_DOCUMENT_REFERENCE_MISSING", "OCR 审计字段不完整。")
            if fusion_confirmation_id != content.get("fusion_confirmation_id"):
                raise CaseServiceError("FUSION_CONFIRMATION_MISMATCH", "融合确认参数与内容不一致。")
            for key in ("media_id", "ai_run_id", "exam_info_hash", "source_hash"):
                if not content.get(key):
                    raise CaseServiceError("REPORT_BINDING_MISSING", f"报告缺少 {key}。")
            expected = {
                "media_id": "media-001",
                "ai_run_id": "ai-current",
                "exam_info_hash": "c" * 64,
                "source_hash": self.source_hash,
                "ocr_source_hash": "b" * 64,
                "ocr_extracted_text_hash": "e" * 64,
            }
            if any(content.get(key) != value for key, value in expected.items()):
                raise CaseServiceError("REPORT_BINDING_MISMATCH", "报告审计绑定值不正确。")
        elif fusion_confirmation_id or "ocr_document_id" in content or "fusion_confirmation_id" in content:
            raise CaseServiceError("FUSION_CONFIRMATION_UNEXPECTED", "无 OCR 报告不能携带融合字段。")
        self.saved_content = content
        self.stored_report_row = {
            "report_id": "report_001",
            "exam_id": exam_id,
            "review_id": "review-current",
            "fusion_confirmation_id": fusion_confirmation_id or "",
            "status": status,
            "revision": 1,
            "content_json": json.dumps(content, ensure_ascii=False),
            "content_hash": _payload_hash(content),
            "created_at": "2026-07-15T10:00:00Z",
        }
        return dict(self.stored_report_row)

    def get_report(self, report_id: str):
        if report_id != getattr(self, "stored_report_row", {}).get("report_id"):
            raise CaseServiceError("REPORT_NOT_FOUND", "未找到报告。")
        return dict(self.stored_report_row)


def _write_preserved_report(output_dir: Path, *_args):
    output_dir.mkdir(parents=True, exist_ok=True)
    contents = {
        "html": f"<h1>医生复核报告</h1><p>{DISCLAIMER}</p>",
        "json": json.dumps({"notice": DISCLAIMER}, ensure_ascii=False),
        "txt": f"医生复核报告\n{DISCLAIMER}\n【医生最终复核结论】\n医生确认需结合完整检查复核。\n",
    }
    result = {"report_status": "draft", "content_hash": "clinical-content-hash"}
    for suffix, text in contents.items():
        path = output_dir / f"临床复核报告_exam-current_v2.{suffix}"
        path.write_text(text, encoding="utf-8")
        result[f"{suffix}_path"] = str(path)
        result[f"{suffix}_file_hash"] = sha256(path.read_bytes()).hexdigest()
    return result


def _write_pdf(_format: str, _source: Path, output_dir: Path, _visual_assets=None, *, verified_text=None):
    content = b"%PDF-1.7\ncontract-pdf\n" if _format == "pdf" else b"PK\x03\x04contract-docx"
    path = output_dir / f"临床复核报告_exam-current_v2.{_format}"
    path.write_bytes(content)
    return {f"{_format}_path": str(path), f"{_format}_file_hash": sha256(content).hexdigest()}


class ReportResponseContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = _ReportStoreFixture()
        self.service = CaseService()
        self.service._store = lambda: self.store  # type: ignore[method-assign]

    def tearDown(self) -> None:
        self.store.close()

    @unittest.skipUnless(importlib.util.find_spec("PIL") is not None, "Pillow is not installed in this interpreter.")
    def test_report_visual_assets_require_matching_source_hash_and_create_pair(self) -> None:
        from PIL import Image

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "frame.jpg"
            Image.new("RGB", (160, 100), (82, 96, 108)).save(image, "JPEG")
            source_hash = sha256(image.read_bytes()).hexdigest()
            media = {"source_path": str(image), "source_hash": source_hash}
            assets = _prepare_report_visual_assets(root / "report", media, {"status": "NO_CLEAR_FINDING", "findings": []}, "exam-current")
            self.assertEqual([asset["label"] for asset in assets], ["原始内镜图", "AI标注内镜图"])
            self.assertTrue(all(Path(asset["path"]).is_file() for asset in assets))
            self.assertTrue(all(asset["data_uri"].startswith("data:image/jpeg;base64,") for asset in assets))
            self.assertEqual(
                _prepare_report_visual_assets(root / "tampered", {**media, "source_hash": "0" * 64}, {}, "exam-current"),
                [],
            )

    def test_latest_review_draft_can_be_signed_as_new_immutable_revision(self) -> None:
        signed = self.service.sign_doctor_review("exam-current", DoctorReviewSignRequest(
            ai_run_id="ai-current", review_id="review-current", signer="复核医生"
        ))
        self.assertEqual(signed["sign_status"], "signed")
        self.assertEqual(signed["revision"], 3)
        self.assertEqual(signed["review_id"], "review-signed")
        self.assertEqual(signed["recommendations"], ["6个月后复查内镜", "如有便血及时就诊"])
        self.assertEqual(signed["structured_lesions"][0]["location"], "乙状结肠")
        self.assertEqual(signed["exam_id"], "exam-current")

    def test_polyp_review_missing_structured_fields_cannot_be_signed(self) -> None:
        original = self.store._doctor_clinical
        self.store._doctor_clinical = lambda: {  # type: ignore[method-assign]
            "doctor_result": "true_polyp",
            "recommendations": ["6个月后复查"],
            "disposition_advice": "待病理结果。",
            "structured_lesions": [{"location": "乙状结肠", "count": 1}],
        }
        try:
            with self.assertRaises(CaseServiceError) as raised:
                self.service.sign_doctor_review("exam-current", DoctorReviewSignRequest(
                    ai_run_id="ai-current", review_id="review-current", signer="复核医生"
                ))
            self.assertEqual(raised.exception.code, "POLYP_REVIEW_INCOMPLETE")
        finally:
            self.store._doctor_clinical = original  # type: ignore[method-assign]

    def test_unknown_lesion_details_may_remain_empty_when_doctor_assessment_exists(self) -> None:
        original = self.store._doctor_clinical
        self.store._doctor_clinical = lambda: {  # type: ignore[method-assign]
            "doctor_result": "true_polyp",
            "recommendations": ["结合完整内镜检查记录安排随访"],
            "disposition_advice": "",
            "structured_lesions": [{
                "location": "",
                "count": None,
                "max_diameter": "",
                "morphology_description": "",
                "doctor_assessment": "医生确认当前候选需要作为息肉记录。",
                "handling": "",
            }],
        }
        try:
            signed = self.service.sign_doctor_review(
                "exam-current",
                DoctorReviewSignRequest(
                    ai_run_id="ai-current",
                    review_id="review-current",
                    signer="复核医生",
                ),
            )
            lesion = signed["structured_lesions"][0]
            self.assertEqual(lesion["location"], "")
            self.assertIsNone(lesion["count"])
            self.assertEqual(lesion["max_diameter"], "")
            self.assertEqual(lesion["morphology_description"], "")
            self.assertEqual(lesion["handling"], "")
        finally:
            self.store._doctor_clinical = original  # type: ignore[method-assign]

    def test_polyp_review_requires_doctor_assessment_for_each_lesion(self) -> None:
        original = self.store._doctor_clinical
        self.store._doctor_clinical = lambda: {  # type: ignore[method-assign]
            "doctor_result": "true_polyp",
            "recommendations": ["follow-up documented"],
            "disposition_advice": "review after pathology",
            "structured_lesions": [{
                "location": "sigmoid colon",
                "count": 1,
                "max_diameter": "6 mm",
                "morphology_description": "sessile lesion",
                "doctor_assessment": "",
                "handling": "biopsy recorded",
            }],
        }
        try:
            with self.assertRaises(CaseServiceError) as raised:
                self.service.sign_doctor_review("exam-current", DoctorReviewSignRequest(
                    ai_run_id="ai-current", review_id="review-current", signer="review doctor"
                ))
            self.assertEqual(raised.exception.code, "POLYP_REVIEW_INCOMPLETE")
        finally:
            self.store._doctor_clinical = original  # type: ignore[method-assign]

    def test_empty_advice_cannot_be_signed_but_explicit_none_is_allowed(self) -> None:
        self.store.review_decision = "excluded"
        original = self.store._doctor_clinical
        self.store._doctor_clinical = lambda: {  # type: ignore[method-assign]
            "doctor_result": "false_positive",
            "recommendations": ["", "   "],
            "disposition_advice": "   ",
            "structured_lesions": [],
        }
        try:
            with self.assertRaises(CaseServiceError) as raised:
                self.service.sign_doctor_review("exam-current", DoctorReviewSignRequest(
                    ai_run_id="ai-current", review_id="review-current", signer="复核医生"
                ))
            self.assertEqual(raised.exception.code, "RECOMMENDATIONS_REQUIRED")

            self.store._doctor_clinical = lambda: {  # type: ignore[method-assign]
                "doctor_result": "false_positive",
                "recommendations": ["无"],
                "disposition_advice": "",
                "structured_lesions": [],
            }
            signed = self.service.sign_doctor_review("exam-current", DoctorReviewSignRequest(
                ai_run_id="ai-current", review_id="review-current", signer="复核医生"
            ))
            self.assertEqual(signed["recommendations"], ["无"])
        finally:
            self.store._doctor_clinical = original  # type: ignore[method-assign]

    def test_false_positive_lesion_still_requires_doctor_assessment(self) -> None:
        self.store.review_decision = "excluded"
        original = self.store._doctor_clinical
        self.store._doctor_clinical = lambda: {  # type: ignore[method-assign]
            "doctor_result": "false_positive",
            "recommendations": ["documented follow-up"],
            "disposition_advice": "",
            "structured_lesions": [{
                "location": "sigmoid colon",
                "count": 1,
                "max_diameter": "6 mm",
                "morphology_description": "image candidate",
                "doctor_assessment": "",
                "handling": "no intervention",
            }],
        }
        try:
            with self.assertRaises(CaseServiceError) as raised:
                self.service.sign_doctor_review("exam-current", DoctorReviewSignRequest(
                    ai_run_id="ai-current", review_id="review-current", signer="review doctor"
                ))
            self.assertEqual(raised.exception.code, "POLYP_REVIEW_INCOMPLETE")
        finally:
            self.store._doctor_clinical = original  # type: ignore[method-assign]

    def test_confirmed_decision_cannot_be_signed_as_false_positive(self) -> None:
        original = self.store._doctor_clinical
        self.store._doctor_clinical = lambda: {  # type: ignore[method-assign]
            "doctor_result": "false_positive",
            "recommendations": ["documented follow-up"],
            "disposition_advice": "",
            "structured_lesions": [],
        }
        try:
            with self.assertRaises(CaseServiceError) as raised:
                self.service.sign_doctor_review("exam-current", DoctorReviewSignRequest(
                    ai_run_id="ai-current", review_id="review-current", signer="review doctor"
                ))
            self.assertEqual(raised.exception.code, "REVIEW_DECISION_CONFLICT")
        finally:
            self.store._doctor_clinical = original  # type: ignore[method-assign]

    def test_signed_review_with_empty_advice_cannot_generate_formal_report(self) -> None:
        self.store.review_sign_status = "signed"
        self.store.review_decision = "excluded"
        original = self.store._doctor_clinical
        self.store._doctor_clinical = lambda: {  # type: ignore[method-assign]
            "doctor_result": "false_positive",
            "recommendations": [],
            "disposition_advice": "",
            "structured_lesions": [],
        }
        try:
            with self.assertRaises(CaseServiceError) as raised:
                self.service.generate_report(ReportRequest(
                    exam_id="exam-current", ai_run_id="ai-current",
                    review_id="review-current", format="txt",
                ))
            self.assertEqual(raised.exception.code, "RECOMMENDATIONS_REQUIRED")
        finally:
            self.store._doctor_clinical = original  # type: ignore[method-assign]

    def test_legacy_lesion_aliases_are_normalized_for_signature_and_report(self) -> None:
        original = self.store._doctor_clinical
        self.store._doctor_clinical = lambda: {  # type: ignore[method-assign]
            "doctor_result": "true_polyp",
            "recommendations": ["不适用"],
            "disposition_advice": "",
            "lesions": [{
                "doctor_assessment": "documented clinician assessment",
                "location": "乙状结肠", "count": 1, "max_diameter": "6 mm",
                "morphology": "无蒂隆起", "action": "已活检",
            }],
        }
        try:
            signed = self.service.sign_doctor_review("exam-current", DoctorReviewSignRequest(
                ai_run_id="ai-current", review_id="review-current", signer="复核医生"
            ))
            self.assertEqual(signed["structured_lesions"][0]["morphology_description"], "无蒂隆起")
            self.assertEqual(signed["structured_lesions"][0]["handling"], "已活检")

            self.store.review_sign_status = "signed"
            captured: list[dict] = []

            def capture_report(output_dir: Path, exam: dict, media: list, ai_result: dict, ocr: dict, review: dict):
                captured.append(review)
                return _write_preserved_report(output_dir, exam, media, ai_result, ocr, review)

            with TemporaryDirectory() as temporary, patch.dict(
                os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}
            ), patch(
                "backend_api.case_service.legacy_bridge.generate_clinical_report",
                side_effect=capture_report,
            ):
                self.service.generate_report(ReportRequest(
                    exam_id="exam-current", ai_run_id="ai-current",
                    review_id="review-current", format="txt",
                ))
            lesion = captured[0]["structured_lesions"][0]
            self.assertEqual(lesion["morphology_description"], "无蒂隆起")
            self.assertEqual(lesion["handling"], "已活检")
            self.assertNotIn("morphology", lesion)
            self.assertNotIn("action", lesion)
        finally:
            self.store._doctor_clinical = original  # type: ignore[method-assign]

    def test_signed_polyp_review_missing_structured_fields_cannot_generate_formal_report(self) -> None:
        self.store.review_sign_status = "signed"
        self.store.review_decision = "quality_insufficient"
        original = self.store._doctor_clinical
        self.store._doctor_clinical = lambda: {  # type: ignore[method-assign]
            "doctor_result": "uncertain",
            "recommendations": ["建议短期复查"],
            "disposition_advice": "补充评估。",
            "structured_lesions": [],
        }
        try:
            with self.assertRaises(CaseServiceError) as raised:
                self.service.generate_report(ReportRequest(
                    exam_id="exam-current",
                    ai_run_id="ai-current",
                    review_id="review-current",
                    format="txt",
                ))
            self.assertEqual(raised.exception.code, "POLYP_REVIEW_INCOMPLETE")
        finally:
            self.store._doctor_clinical = original  # type: ignore[method-assign]

    def test_pending_doctor_decision_cannot_be_signed_or_exported(self) -> None:
        self.store.review_decision = "pending"
        with self.assertRaises(CaseServiceError) as sign_error:
            self.service.sign_doctor_review("exam-current", DoctorReviewSignRequest(
                ai_run_id="ai-current", review_id="review-current", signer="复核医生"
            ))
        self.assertEqual(sign_error.exception.code, "REVIEW_DECISION_REQUIRED")

        with self.assertRaises(CaseServiceError) as report_error:
            self.service.generate_report(ReportRequest(
                exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="txt"
            ))
        self.assertEqual(report_error.exception.code, "REVIEW_DECISION_REQUIRED")

    def test_unsigned_review_cannot_export_portable_formal_documents(self) -> None:
        for report_format in ("pdf", "docx"):
            with self.subTest(report_format=report_format):
                with self.assertRaises(CaseServiceError) as raised:
                    self.service.generate_report(ReportRequest(
                        exam_id="exam-current",
                        ai_run_id="ai-current",
                        review_id="review-current",
                        format=report_format,
                    ))
                self.assertEqual(raised.exception.code, "REVIEW_NOT_SIGNED")

    def test_explicit_fusion_confirmation_uses_preserved_store_binding(self) -> None:
        result = self.service.confirm_fusion("exam-current", FusionConfirmationRequest(
            ai_run_id="ai-current",
            ocr_document_id="ocr-current",
            confirmed_by="复核医生",
        ))
        validated = FusionConfirmationResponse.model_validate(result)
        self.assertEqual(validated.confirmation_id, "fusion-created")
        self.assertEqual(validated.ai_run_id, "ai-current")
        self.assertEqual(validated.ocr_document_id, "ocr-current")
        self.assertEqual(validated.fusion_summary.state, "insufficient")
        self.assertTrue(validated.fusion_summary.missing_information)
        self.assertEqual(self.store.confirmed_binding["media_source_hash"], self.store.source_hash)
        self.assertEqual(self.store.confirmed_binding["document_source_hash"], "b" * 64)
        self.assertEqual(self.store.confirmed_binding["confirmation"]["ocr_extracted_text_hash"], "e" * 64)
        self.assertEqual(
            self.store.confirmed_binding["confirmation"]["fusion_summary"],
            validated.fusion_summary.model_dump(),
        )
        self.assertEqual(len(self.store.confirmed_binding["confirmation"]["fusion_summary_hash"]), 64)
        self.assertTrue(self.store.confirmed_binding["verify_source_files"])

    def test_report_response_is_bound_to_exact_request_and_byte_snapshot(self) -> None:
        self.store.review_sign_status = "signed"
        cases = {
            "pdf": (b"%PDF-1.7\ncontract-pdf\n", "application/pdf"),
            "docx": (b"PK\x03\x04contract-docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        }
        for report_format, (expected, mime_type) in cases.items():
            with self.subTest(report_format=report_format), TemporaryDirectory() as temporary, patch.dict(os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}), patch(
                "backend_api.case_service.legacy_bridge.generate_clinical_report", side_effect=_write_preserved_report
            ), patch("backend_api.case_service.document_export.export_report_document", side_effect=_write_pdf):
                result = self.service.generate_report(ReportRequest(
                    exam_id="exam-current",
                    ai_run_id="ai-current",
                    review_id="review-current",
                    format=report_format,
                ))
                export_root = Path(temporary) / "exports"
                self.assertTrue(any(export_root.iterdir()), "Successful audited export must remain available.")

            validated = ReportResponse.model_validate(result)
            self.assertEqual(validated.exam_id, "exam-current")
            self.assertEqual(validated.ai_run_id, "ai-current")
            self.assertEqual(validated.review_id, "review-current")
            self.assertEqual(validated.format, report_format)
            self.assertEqual(validated.mime_type, mime_type)
            self.assertTrue(validated.file_name.endswith(f".{report_format}"))
            self.assertEqual(base64.b64decode(validated.content_base64), expected)
            self.assertEqual(validated.content_sha256, sha256(expected).hexdigest())
            self.assertIn("医生复核报告", validated.preview_html)
            self.assertEqual(validated.notice, DISCLAIMER)
            self.assertFalse(any("path" in key.casefold() for key in result))
            self.assertEqual(self.store.saved_content["download_artifact_hash"], validated.content_sha256)

    def test_report_binds_an_integrity_checked_relative_space_record(self) -> None:
        with TemporaryDirectory() as temporary, patch.dict(os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}), patch(
            "backend_api.case_service.legacy_bridge.generate_clinical_report", side_effect=_write_preserved_report
        ):
            result = self.service.generate_report(ReportRequest(
                exam_id="exam-current",
                ai_run_id="ai-current",
                review_id="review-current",
                reconstruction_id="reconstruction-current",
                reconstruction_confirmed=True,
                format="txt",
            ))
        self.assertEqual(result["reconstruction_id"], "reconstruction-current")
        self.assertEqual(self.store.saved_content["reconstruction_id"], "reconstruction-current")
        self.assertEqual(self.store.saved_content["reconstruction_source_hash"], "a" * 64)

    def test_historical_relative_map_requires_the_exact_reauthorized_video(self) -> None:
        restored = self.service.restore_historical_reconstruction(
            "exam-current", "reconstruction-current", "a" * 64
        )
        self.assertEqual(restored["reconstruction_provenance"]["source_video_sha256"], "a" * 64)
        self.assertTrue(restored["persistence"]["stored"])
        self.assertEqual(restored["persistence"]["reconstruction_id"], "reconstruction-current")
        self.assertEqual(restored["persistence"]["video_source_hash"], "a" * 64)
        with self.assertRaises(CaseServiceError) as raised:
            self.service.restore_historical_reconstruction(
                "exam-current", "reconstruction-current", "b" * 64
            )
        self.assertEqual(raised.exception.code, "HISTORICAL_VIDEO_MISMATCH")

    def test_report_rejects_space_record_without_explicit_doctor_confirmation(self) -> None:
        with self.assertRaises(CaseServiceError) as raised:
            self.service.generate_report(ReportRequest(
                exam_id="exam-current",
                ai_run_id="ai-current",
                review_id="review-current",
                reconstruction_id="reconstruction-current",
                format="txt",
            ))
        self.assertEqual(raised.exception.code, "RECONSTRUCTION_CONFIRMATION_REQUIRED")

    def test_signed_report_rejects_changed_original_image(self) -> None:
        self.store.review_sign_status = "signed"
        self.store.source_path.write_bytes(b"changed after doctor review")
        with self.assertRaises(CaseServiceError) as raised:
            self.service.generate_report(ReportRequest(
                exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="txt",
            ))
        self.assertEqual(raised.exception.code, "REPORT_SOURCE_MEDIA_CHANGED")

    def test_signed_report_rejects_missing_original_image(self) -> None:
        self.store.review_sign_status = "signed"
        self.store.source_path.unlink()
        with self.assertRaises(CaseServiceError) as raised:
            self.service.generate_report(ReportRequest(
                exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="txt",
            ))
        self.assertEqual(raised.exception.code, "REPORT_SOURCE_MEDIA_UNAVAILABLE")

    def test_signed_report_uses_verified_source_bytes_after_original_path_changes(self) -> None:
        self.store.review_sign_status = "signed"
        from PIL import Image

        original_open = Image.open

        def replace_source_after_verification(*args, **kwargs):
            self.store.source_path.write_bytes(b"replaced after verified read")
            return original_open(*args, **kwargs)

        with TemporaryDirectory() as temporary, patch.dict(
            os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}
        ), patch("PIL.Image.open", side_effect=replace_source_after_verification), patch(
            "backend_api.case_service.legacy_bridge.generate_clinical_report", side_effect=_write_preserved_report,
        ):
            generated = self.service.generate_report(ReportRequest(
                exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="txt",
            ))
        self.assertEqual(generated["report_status"], "signed")

    def test_pdf_export_rejects_tampered_report_text_before_rendering(self) -> None:
        self.store.review_sign_status = "signed"

        def generate_then_tamper(output_dir: Path, *_args):
            generated = _write_preserved_report(output_dir)
            Path(generated["txt_path"]).write_text("tampered report text", encoding="utf-8")
            return generated

        with TemporaryDirectory() as temporary, patch.dict(
            os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}
        ), patch(
            "backend_api.case_service.legacy_bridge.generate_clinical_report",
            side_effect=generate_then_tamper,
        ), patch("backend_api.case_service.document_export.export_report_document") as exporter:
            with self.assertRaises(CaseServiceError) as raised:
                self.service.generate_report(ReportRequest(
                    exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="pdf",
                ))
        self.assertEqual(raised.exception.code, "REPORT_INTEGRITY_FAILED")
        exporter.assert_not_called()

    def test_pdf_export_uses_verified_text_after_source_file_changes(self) -> None:
        self.store.review_sign_status = "signed"
        captured_text: list[str | None] = []

        def mutate_after_text_snapshot(_format: str, source: Path, output_dir: Path, _assets=None, *, verified_text=None):
            source.write_text("replacement after snapshot", encoding="utf-8")
            captured_text.append(verified_text)
            return _write_pdf(_format, source, output_dir, _assets, verified_text=verified_text)

        with TemporaryDirectory() as temporary, patch.dict(
            os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}
        ), patch(
            "backend_api.case_service.legacy_bridge.generate_clinical_report", side_effect=_write_preserved_report,
        ), patch(
            "backend_api.case_service.document_export.export_report_document",
            side_effect=mutate_after_text_snapshot,
        ):
            generated = self.service.generate_report(ReportRequest(
                exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="pdf",
            ))
        self.assertEqual(generated["report_status"], "signed")
        self.assertEqual(len(captured_text), 1)
        self.assertIsInstance(captured_text[0], str)
        self.assertIn(DISCLAIMER, str(captured_text[0]))
        self.assertNotEqual(captured_text[0], "replacement after snapshot")

    def test_ocr_fields_require_exact_explicit_fusion_confirmation(self) -> None:
        captured_fields: list[dict] = []
        captured_ai: list[dict] = []

        def capture_report(output_dir: Path, exam: dict, media: list, ai_result: dict, ocr_fields: dict, review: dict):
            captured_ai.append(dict(ai_result))
            captured_fields.append(dict(ocr_fields))
            return _write_preserved_report(output_dir, exam, media, ai_result, ocr_fields, review)

        with TemporaryDirectory() as temporary, patch.dict(os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}), patch(
            "backend_api.case_service.legacy_bridge.generate_clinical_report", side_effect=capture_report
        ):
            self.service.generate_report(ReportRequest(
                exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="txt"
            ))
            self.service.generate_report(ReportRequest(
                exam_id="exam-current",
                ai_run_id="ai-current",
                review_id="review-current",
                ocr_document_id="ocr-current",
                fusion_confirmation_id="fusion-current",
                format="txt",
            ))

        self.assertEqual(captured_fields, [{}, {"diagnosis": "ocr-current"}])
        self.assertNotIn("local_fusion_summary", captured_ai[0])
        self.assertEqual(captured_ai[1]["local_fusion_summary"]["state"], "insufficient")
        self.assertTrue(captured_ai[1]["local_fusion_summary"]["missing_information"])

        original_document = self.store.get_ocr_document
        self.store.get_ocr_document = lambda document_id: {  # type: ignore[method-assign]
            **original_document(document_id),
            "metadata_json": json.dumps({"analysis_result": {"fields": {"diagnosis": "tampered"}}}),
        }
        try:
            with self.assertRaises(CaseServiceError) as tampered:
                self.service.generate_report(ReportRequest(
                    exam_id="exam-current",
                    ai_run_id="ai-current",
                    review_id="review-current",
                    ocr_document_id="ocr-current",
                    fusion_confirmation_id="fusion-current",
                    format="txt",
                ))
            self.assertEqual(tampered.exception.code, "OCR_RESULT_INTEGRITY_FAILED")
        finally:
            self.store.get_ocr_document = original_document  # type: ignore[method-assign]

        wrong_pair = ReportRequest(
            exam_id="exam-current",
            ai_run_id="ai-current",
            review_id="review-current",
            ocr_document_id="ocr-other",
            fusion_confirmation_id="fusion-current",
            format="txt",
        )
        self.store.latest_ocr_document_id = "ocr-other"
        try:
            with self.assertRaises(CaseServiceError) as mismatch:
                self.service.generate_report(wrong_pair)
            self.assertEqual(mismatch.exception.code, "FUSION_CONFIRMATION_MISMATCH")
        finally:
            self.store.latest_ocr_document_id = "ocr-current"

        partial = ReportRequest(
            exam_id="exam-current",
            ai_run_id="ai-current",
            review_id="review-current",
            ocr_document_id="ocr-current",
            format="txt",
        )
        with self.assertRaises(CaseServiceError) as missing:
            self.service.generate_report(partial)
        self.assertEqual(missing.exception.code, "FUSION_CONFIRMATION_REQUIRED")

        original_validate = self.store.validate_fusion_confirmation
        self.store.validate_fusion_confirmation = lambda *_args, **_kwargs: {  # type: ignore[method-assign]
            "confirmation_id": "fusion-current",
            "confirmation_json": json.dumps({"ocr_extracted_text_hash": "f" * 64}),
        }
        try:
            changed = ReportRequest(
                exam_id="exam-current",
                ai_run_id="ai-current",
                review_id="review-current",
                ocr_document_id="ocr-current",
                fusion_confirmation_id="fusion-current",
                format="txt",
            )
            with self.assertRaises(CaseServiceError) as changed_error:
                self.service.generate_report(changed)
            self.assertEqual(changed_error.exception.code, "OCR_RESULT_CHANGED")
        finally:
            self.store.validate_fusion_confirmation = original_validate  # type: ignore[method-assign]

    def test_newer_ocr_document_invalidates_old_confirmation_for_new_reports(self) -> None:
        self.store.latest_ocr_document_id = "ocr-new"
        with self.assertRaises(CaseServiceError) as confirm_error:
            self.service.confirm_fusion("exam-current", FusionConfirmationRequest(
                ai_run_id="ai-current",
                ocr_document_id="ocr-current",
                confirmed_by="复核医生",
            ))
        self.assertEqual(confirm_error.exception.code, "OCR_DOCUMENT_OUTDATED")

        with self.assertRaises(CaseServiceError) as report_error:
            self.service.generate_report(ReportRequest(
                exam_id="exam-current",
                ai_run_id="ai-current",
                review_id="review-current",
                ocr_document_id="ocr-current",
                fusion_confirmation_id="fusion-current",
                format="txt",
            ))
        self.assertEqual(report_error.exception.code, "OCR_DOCUMENT_OUTDATED")

    def test_failed_report_pipeline_removes_uncommitted_export_directory(self) -> None:
        self.store.review_sign_status = "signed"
        def wrong_hash(_format: str, _source: Path, output_dir: Path):
            path = output_dir / "临床复核报告_exam-current_v2.pdf"
            path.write_bytes(b"%PDF-1.7\nwrong-hash\n")
            return {"pdf_path": str(path), "pdf_file_hash": "0" * 64}

        failures = [DocumentExportError("simulated render failure"), wrong_hash]
        for failure in failures:
            label = getattr(failure, "code", getattr(failure, "__name__", "unknown"))
            with self.subTest(failure=label), TemporaryDirectory() as temporary, patch.dict(os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}), patch(
                "backend_api.case_service.legacy_bridge.generate_clinical_report", side_effect=_write_preserved_report
            ), patch("backend_api.case_service.document_export.export_report_document", side_effect=failure):
                with self.assertRaises(Exception):
                    self.service.generate_report(ReportRequest(
                        exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="pdf"
                    ))
                exports = Path(temporary) / "exports"
                self.assertEqual(list(exports.iterdir()) if exports.exists() else [], [])

        with TemporaryDirectory() as temporary, patch.dict(os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}), patch(
            "backend_api.case_service.legacy_bridge.generate_clinical_report", side_effect=_write_preserved_report
        ):
            original_create_report = self.store.create_report
            self.store.create_report = lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("audit write failed"))  # type: ignore[method-assign]
            try:
                with self.assertRaises(CaseServiceError):
                    self.service.generate_report(ReportRequest(
                        exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="txt"
                    ))
                exports = Path(temporary) / "exports"
                self.assertEqual(list(exports.iterdir()) if exports.exists() else [], [])
            finally:
                self.store.create_report = original_create_report  # type: ignore[method-assign]

    def test_cleanup_failure_is_reported_after_three_attempts(self) -> None:
        self.store.review_sign_status = "signed"
        with TemporaryDirectory() as temporary, patch.dict(os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}), patch(
            "backend_api.case_service.legacy_bridge.generate_clinical_report", side_effect=_write_preserved_report
        ), patch(
            "backend_api.case_service.document_export.export_report_document",
            side_effect=DocumentExportError("simulated render failure"),
        ), patch("backend_api.case_service.shutil.rmtree", side_effect=OSError("file is locked")) as remove:
            with self.assertRaises(CaseServiceError) as cleanup_error:
                self.service.generate_report(ReportRequest(
                    exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="pdf"
                ))
        self.assertEqual(cleanup_error.exception.code, "REPORT_CLEANUP_FAILED")
        self.assertEqual(remove.call_count, 3)

    def test_report_rejects_outdated_ai_run_and_review(self) -> None:
        wrong_ai = ReportRequest(exam_id="exam-current", ai_run_id="ai-old", review_id="review-current", format="pdf")
        with self.assertRaises(CaseServiceError) as ai_error:
            self.service.generate_report(wrong_ai)
        self.assertEqual(ai_error.exception.code, "AI_RUN_MISMATCH")

        wrong_review = ReportRequest(exam_id="exam-current", ai_run_id="ai-current", review_id="review-old", format="pdf")
        with self.assertRaises(CaseServiceError) as review_error:
            self.service.generate_report(wrong_review)
        self.assertEqual(review_error.exception.code, "REVIEW_TARGET_MISMATCH")

    def test_historical_report_reopens_verified_bytes_and_rejects_tampering(self) -> None:
        self.store.review_sign_status = "signed"
        with TemporaryDirectory() as temporary, patch.dict(os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}), patch(
            "backend_api.case_service.legacy_bridge.generate_clinical_report", side_effect=_write_preserved_report
        ), patch("backend_api.case_service.document_export.export_report_document", side_effect=_write_pdf):
            generated = self.service.generate_report(ReportRequest(
                exam_id="exam-current", ai_run_id="ai-current", review_id="review-current", format="pdf"
            ))
            reopened = self.service.get_report_artifact(generated["report_id"])
            self.assertEqual(reopened["exam_id"], "exam-current")
            self.assertEqual(reopened["report_id"], generated["report_id"])
            self.assertEqual(reopened["content_sha256"], generated["content_sha256"])
            self.assertEqual(reopened["content_base64"], generated["content_base64"])
            self.assertFalse(any("path" in key.casefold() for key in reopened))

            report_file = next((Path(temporary) / "exports" / generated["export_id"]).glob("*.pdf"))
            report_file.write_bytes(b"tampered")
            with self.assertRaises(CaseServiceError) as tampered:
                self.service.get_report_artifact(generated["report_id"])
            self.assertEqual(tampered.exception.code, "REPORT_INTEGRITY_FAILED")

    def test_historical_report_rejects_invalid_export_identity(self) -> None:
        invalid_content = {
            "export_id": "../outside",
            "format": "pdf",
            "download_artifact_hash": "0" * 64,
            "ai_run_id": "ai-current",
            "review_id": "review-current",
        }
        self.store.stored_report_row = {
            "report_id": "report-001",
            "exam_id": "exam-current",
            "review_id": "review-current",
            "fusion_confirmation_id": "",
            "status": "draft",
            "revision": 1,
            "content_json": json.dumps(invalid_content),
            "content_hash": _payload_hash(invalid_content),
            "created_at": "2026-07-15T10:00:00Z",
        }
        with self.assertRaises(CaseServiceError) as invalid:
            self.service.get_report_artifact("report-001")
        self.assertEqual(invalid.exception.code, "REPORT_ARTIFACT_UNAVAILABLE")

    def test_historical_report_requires_exact_audited_identity(self) -> None:
        base_content = {
            "export_id": "export_0123456789abcdef0123456789abcdef",
            "format": "pdf",
            "download_artifact_hash": "0" * 64,
            "ai_run_id": "ai-current",
            "review_id": "review-current",
        }
        base_row = {
            "report_id": "report-001",
            "exam_id": "exam-current",
            "review_id": "review-current",
            "fusion_confirmation_id": "",
            "status": "draft",
            "revision": 1,
            "content_json": json.dumps(base_content),
            "content_hash": _payload_hash(base_content),
            "created_at": "2026-07-15T10:00:00Z",
        }
        for mutation in (
            {"report_id": "report-other"},
            {"review_id": ""},
            {"content_json": json.dumps({
                "export_id": "export_0123456789abcdef0123456789abcdef",
                "format": "pdf",
                "download_artifact_hash": "0" * 64,
                "ai_run_id": "",
                "review_id": "review-current",
            }), "content_hash": _payload_hash({
                "export_id": "export_0123456789abcdef0123456789abcdef",
                "format": "pdf",
                "download_artifact_hash": "0" * 64,
                "ai_run_id": "",
                "review_id": "review-current",
            })},
        ):
            with self.subTest(mutation=mutation):
                self.store.stored_report_row = {**base_row, **mutation}
                with self.assertRaises(CaseServiceError) as invalid:
                    self.service.get_report_artifact("report-001")
                self.assertEqual(invalid.exception.code, "REPORT_ARTIFACT_UNAVAILABLE")

    def test_historical_report_rejects_cross_case_ai_and_review_binding(self) -> None:
        foreign_content = {
            "export_id": "export_0123456789abcdef0123456789abcdef",
            "format": "pdf",
            "download_artifact_hash": "0" * 64,
            "ai_run_id": "ai-other",
            "review_id": "review-other",
        }
        self.store.stored_report_row = {
            "report_id": "report_001",
            "exam_id": "exam-current",
            "review_id": "review-other",
            "fusion_confirmation_id": "",
            "status": "draft",
            "revision": 1,
            "content_json": json.dumps(foreign_content),
            "content_hash": _payload_hash(foreign_content),
            "created_at": "2026-07-15T10:00:00Z",
        }
        with self.assertRaises(CaseServiceError) as mismatch:
            self.service.get_report_artifact("report_001")
        self.assertEqual(mismatch.exception.code, "REPORT_BINDING_MISMATCH")


if __name__ == "__main__":
    unittest.main()
