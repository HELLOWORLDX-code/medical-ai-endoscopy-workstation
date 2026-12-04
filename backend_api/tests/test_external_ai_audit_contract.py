"""Contract tests for optional cloud wording assistance and doctor adoption audit."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[2]
LEGACY_ROOT = ROOT / "EndoscopyAI_Software"
if str(LEGACY_ROOT) not in sys.path:
    sys.path.insert(0, str(LEGACY_ROOT))

from core.exam_store import ExamBindingError, ExamStore  # noqa: E402
from core.data_protection import PROTECTED_PREFIX  # noqa: E402

from backend_api.case_service import CaseService, CaseServiceError  # noqa: E402
from backend_api.schemas import (  # noqa: E402
    DoctorReviewSaveRequest,
    DoctorReviewSignRequest,
    ExternalAiAdoptionRequest,
    ExternalAiDraftCacheLookupRequest,
    ExternalAiDraftSaveRequest,
    ExternalAiSourceBinding,
    ReportRequest,
    VideoSegmentReviewSaveRequest,
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _source_marker(draft_id: str) -> str:
    return f"【外部AI建议稿：{draft_id}】"


class ExternalAiAuditContractTests(unittest.TestCase):
    def test_formal_report_rejects_cloud_draft_not_adopted_by_its_signed_review(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_source = root / "report.txt"
            report_source.write_text("检查所见：未见明确异常。", encoding="utf-8")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-unadopted-draft", "patient-deidentified")
            document = store.register_ocr_document_and_record_result(
                "exam-unadopted-draft",
                report_source.read_text(encoding="utf-8"),
                source_path=report_source,
                metadata={"analysis_result": {
                    "raw_text": report_source.read_text(encoding="utf-8"),
                    "structured": {"exam_type": "colonoscopy"},
                    "clinical_facts": [],
                    "matched_rules": [],
                    "matched_rule_ids": [],
                    "suggestions": [],
                    "notice": "doctor review required",
                }},
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            source = ExternalAiSourceBinding(
                source_type="ocr_document",
                source_id=str(document["ocr_document_id"]),
                source_hash=str(document["result_hash"]),
            )
            output_text = "Cloud wording that was not adopted by this review."
            draft = service.record_external_ai_draft(
                "exam-unadopted-draft",
                ExternalAiDraftSaveRequest(
                    source=source,
                    request_id="request-unadopted-1234",
                    provider="DeepSeek",
                    model="deepseek-v4-flash",
                    input_sha256=_sha256("structured facts"),
                    input_text="structured facts",
                    output_text=output_text,
                    output_sha256=_sha256(output_text),
                    actor="doctor-a",
                ),
            )
            review = service.save_doctor_review(
                "exam-unadopted-draft",
                DoctorReviewSaveRequest(
                    decision="excluded",
                    note="Reviewed locally.",
                    reviewed_by="doctor-a",
                    ocr_document_id=str(document["ocr_document_id"]),
                    conclusion="No clear abnormality in the reviewed text.",
                    evidence="Local OCR facts.",
                    doctor_result="no_abnormality",
                    recommendations=["Routine follow-up as clinically indicated."],
                    disposition_advice="Final disposition remains with the reviewing doctor.",
                    external_ai_draft_ids=[],
                ),
            )
            signed = service.sign_doctor_review(
                "exam-unadopted-draft",
                DoctorReviewSignRequest(review_id=str(review["review_id"]), signer="doctor-a"),
            )
            with self.assertRaises(CaseServiceError) as raised:
                service.generate_report(
                    ReportRequest(
                        exam_id="exam-unadopted-draft",
                        review_id=str(signed["review_id"]),
                        ocr_document_id=str(document["ocr_document_id"]),
                        external_ai_draft_id=str(draft["draft_id"]),
                        format="txt",
                    )
                )
            self.assertEqual(raised.exception.code, "EXTERNAL_AI_DRAFT_NOT_ADOPTED")

    def test_video_review_bundle_can_bind_audited_cloud_wording(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_hash = "f" * 64
            store = ExamStore(root / "exam.sqlite3")
            store.create_video_exam("exam-video-source", "patient-deidentified", source_hash)
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            result = {
                "request_id": "request-video-source",
                "exam_id": "exam-video-source",
                "video_session_id": "video-session-source",
                "source_fingerprint": source_hash,
                "analysis_state": "completed",
                "duration_ms": 3000,
                "target_sample_fps": 1.5,
                "total_sample_frames": 4,
                "sampled_frame_count": 4,
                "analyzed_until_ms": 2800,
                "frames": [],
                "segments": [{
                    "segment_id": "segment-source",
                    "label": "suspected polyp",
                    "start_ms": 800,
                    "end_ms": 1400,
                    "representative_timestamp_ms": 1000,
                    "confidence": 0.72,
                    "risk_level": "review",
                    "box": {"x": 0.2, "y": 0.2, "width": 0.3, "height": 0.3},
                    "source_models": ["current_best", "polyp_specialist_v23"],
                    "frame_count": 2,
                }],
                "model_versions": [],
                "notice": "doctor review required",
            }
            persistence = service.persist_video_analysis(
                "exam-video-source",
                source_hash,
                "video-session-source",
                result,
            )
            service.save_video_segment_review(
                "exam-video-source",
                VideoSegmentReviewSaveRequest(
                    video_session_id="video-session-source",
                    video_ai_run_id=str(persistence["video_ai_run_id"]),
                    segment_id="segment-source",
                    label="suspected_polyp",
                    decision="confirmed",
                    note="Confirmed for review.",
                    reviewed_by="doctor-v",
                    training_candidate=False,
                ),
                video_source_hash=source_hash,
            )
            detail = service.get_case("exam-video-source")
            source = ExternalAiSourceBinding(
                source_type="video_review_bundle",
                source_id=str(persistence["video_ai_run_id"]),
                source_hash=str(detail["video_analysis"]["persistence"]["source_hash"]),
            )
            input_text = "[F-VID-001] one reviewed candidate segment"
            output_text = "Review the candidate segment against the complete video."
            draft = service.record_external_ai_draft(
                "exam-video-source",
                ExternalAiDraftSaveRequest(
                    source=source,
                    request_id="request-video-source-1234",
                    provider="DeepSeek",
                    model="deepseek-v4-flash",
                    input_sha256=_sha256(input_text),
                    input_text=input_text,
                    output_text=output_text,
                    output_sha256=_sha256(output_text),
                    actor="doctor-v",
                ),
            )
            adoption = service.record_external_ai_adoption(
                "exam-video-source",
                ExternalAiAdoptionRequest(
                    source=source,
                    draft_id=draft["draft_id"],
                    decision="quoted",
                    adopted_text_sha256=_sha256(output_text),
                    actor="doctor-v",
                ),
            )
            self.assertEqual(draft["source_type"], "video_review_bundle")
            self.assertEqual(adoption["source_hash"], source.source_hash)

    def test_ocr_source_draft_adoption_and_review_share_one_verified_snapshot(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root / "report.png"
            report.write_bytes(b"deidentified-report")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-ocr-source", "patient-deidentified")
            document = store.register_ocr_document_and_record_result(
                "exam-ocr-source",
                "deidentified local OCR text",
                source_path=report,
                status="analyzed",
                metadata={
                    "analysis_result": {
                        "raw_text": "deidentified local OCR text",
                        "structured": {"exam_type": "colonoscopy"},
                        "clinical_facts": [],
                        "matched_rules": [],
                        "matched_rule_ids": [],
                        "suggestions": [],
                        "notice": "doctor review required",
                    }
                },
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            source = ExternalAiSourceBinding(
                source_type="ocr_document",
                source_id=str(document["ocr_document_id"]),
                source_hash=str(document["result_hash"]),
            )
            input_text = "[F-OCR-001] exam type=colonoscopy"
            output_text = "Review the structured OCR facts against the original report."
            draft = service.record_external_ai_draft(
                "exam-ocr-source",
                ExternalAiDraftSaveRequest(
                    source=source,
                    request_id="request-ocr-source-1234",
                    provider="DeepSeek",
                    model="deepseek-v4-flash",
                    input_sha256=_sha256(input_text),
                    input_text=input_text,
                    output_text=output_text,
                    output_sha256=_sha256(output_text),
                    actor="doctor-a",
                ),
            )
            adoption = service.record_external_ai_adoption(
                "exam-ocr-source",
                ExternalAiAdoptionRequest(
                    source=source,
                    draft_id=draft["draft_id"],
                    decision="quoted",
                    adopted_text_sha256=_sha256(output_text),
                    actor="doctor-a",
                ),
            )
            review = service.save_doctor_review(
                "exam-ocr-source",
                DoctorReviewSaveRequest(
                    decision="excluded",
                    note="Checked against the local report.",
                    reviewed_by="doctor-a",
                    ocr_document_id=str(document["ocr_document_id"]),
                    conclusion="OCR facts reviewed.",
                    evidence="Local structured OCR snapshot.",
                    doctor_result="no_abnormality",
                    recommendations=["Continue routine doctor-directed follow-up."],
                    disposition_advice="Final disposition remains with the reviewing doctor.",
                    external_ai_draft_ids=[draft["draft_id"]],
                ),
            )
            signed = service.sign_doctor_review(
                "exam-ocr-source",
                DoctorReviewSignRequest(
                    review_id=str(review["review_id"]),
                    signer="doctor-a",
                ),
            )
            report_result = service.generate_report(
                ReportRequest(
                    exam_id="exam-ocr-source",
                    review_id=str(signed["review_id"]),
                    ocr_document_id=str(document["ocr_document_id"]),
                    external_ai_draft_id=str(draft["draft_id"]),
                    format="pdf",
                ),
            )
            self.assertEqual(draft["source_type"], "ocr_document")
            self.assertEqual(adoption["source_id"], source.source_id)
            self.assertEqual(review["external_ai_draft_ids"], [draft["draft_id"]])
            self.assertEqual(report_result["external_ai_draft_id"], draft["draft_id"])

    def test_all_desktop_cloud_providers_have_a_valid_audit_contract(self) -> None:
        common = {
            "ai_run_id": "ai-run-001",
            "request_id": "request-provider-1234",
            "purpose": "doctor_report_wording",
            "input_sha256": "0" * 64,
            "input_text": "已脱敏检查所见。",
            "output_text": "医生复核建议稿。",
            "actor": "医生甲",
        }
        pairs = (
            ("DeepSeek", "deepseek-v4-flash"),
            ("通义千问", "qwen-plus"),
            ("智谱 GLM", "glm-4.7-flash"),
            ("OpenAI 兼容服务", "approved-model"),
        )
        for provider, model in pairs:
            request = ExternalAiDraftSaveRequest(provider=provider, model=model, **common)
            self.assertEqual((request.provider, request.model), (provider, model))
        with self.assertRaises(ValueError):
            ExternalAiDraftSaveRequest(provider="通义千问", model="deepseek-v4-flash", **common)

    def _service(self, root: Path) -> tuple[CaseService, ExamStore, str]:
        image = root / "source.jpg"
        image.write_bytes(b"local-medical-image")
        store = ExamStore(root / "exam.sqlite3")
        store.create_exam("exam-001", "patient-deidentified")
        media = store.register_media("exam-001", source_path=image)
        run = store.record_ai_run(
            "exam-001",
            media["media_id"],
            {"status": "NO_CLEAR_FINDING", "findings": [], "runtime_fingerprint": {}},
        )
        service = CaseService()
        service._store = lambda: store  # type: ignore[method-assign]
        return service, store, str(run["ai_run_id"])

    def test_cloud_draft_and_doctor_adoption_are_separate_immutable_records(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            service, store, ai_run_id = self._service(root)
            sent_text = "医生复核结论（待整理）：未见明确息肉，建议结合原始影像复核。"
            output_text = "建议保留谨慎表述，并由医生结合原始影像确认。"
            draft = service.record_external_ai_draft(
                "exam-001",
                ExternalAiDraftSaveRequest(
                    ai_run_id=ai_run_id,
                    request_id="request-1234567890",
                    provider="DeepSeek",
                    model="deepseek-v4-flash",
                    input_sha256=_sha256(sent_text),
                    input_text=sent_text,
                    output_text=output_text,
                    output_sha256=_sha256(output_text),
                    actor="医生甲",
                ),
            )
            self.assertEqual(draft["audit_state"], "generated")

            with closing(sqlite3.connect(root / "exam.sqlite3")) as connection:
                columns = {
                    str(row[1]).lower()
                    for row in connection.execute("PRAGMA table_info(external_ai_drafts)")
                }
                stored = connection.execute(
                    "SELECT provider, model, output_text FROM external_ai_drafts WHERE draft_id = ?",
                    (draft["draft_id"],),
                ).fetchone()
            self.assertFalse({"api_key", "token", "credential"} & columns)
            self.assertEqual(stored[:2], ("DeepSeek", "deepseek-v4-flash"))
            self.assertTrue(str(stored[2]).startswith(PROTECTED_PREFIX))
            self.assertNotIn(output_text, str(stored[2]))
            self.assertEqual(store.get_external_ai_draft(draft["draft_id"])["output_text"], output_text)

            adoption = service.record_external_ai_adoption(
                "exam-001",
                ExternalAiAdoptionRequest(
                    ai_run_id=ai_run_id,
                    draft_id=draft["draft_id"],
                    decision="quoted",
                    adopted_text_sha256=_sha256(output_text),
                    actor="医生甲",
                ),
            )
            self.assertEqual(adoption["decision"], "quoted")

            review = service.save_doctor_review(
                "exam-001",
                DoctorReviewSaveRequest(
                    decision="confirmed",
                    note="图像复核依据。",
                    reviewed_by="医生甲",
                    ai_run_id=ai_run_id,
                    conclusion="未见明确息肉，建议结合临床复核。",
                    evidence="图像复核依据。",
                    external_ai_draft_ids=[draft["draft_id"]],
                ),
            )
            raw_review = store.get_review(review["review_id"])
            evidence = json.loads(str(raw_review["evidence_json"]))
            self.assertEqual(evidence["external_ai_drafts"][0]["draft_id"], draft["draft_id"])
            self.assertEqual(evidence["external_ai_drafts"][0]["adoption_id"], adoption["adoption_id"])
            self.assertEqual(evidence["external_ai_drafts"][0]["source_marker"], _source_marker(draft["draft_id"]))
            self.assertNotIn("output_text", evidence["external_ai_drafts"][0])
            self.assertEqual(evidence["doctor_evidence"], "图像复核依据。")

    def test_repeated_adoption_is_idempotent_and_conflicts_are_localized(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            service, store, ai_run_id = self._service(root)
            input_text = "deidentified local evidence"
            output_text = "review suggestion"
            draft = service.record_external_ai_draft(
                "exam-001",
                ExternalAiDraftSaveRequest(
                    ai_run_id=ai_run_id,
                    request_id="request-idempotent-1234",
                    provider="DeepSeek",
                    model="deepseek-v4-flash",
                    input_sha256=_sha256(input_text),
                    input_text=input_text,
                    output_text=output_text,
                    output_sha256=_sha256(output_text),
                    actor="doctor-a",
                ),
            )
            request = ExternalAiAdoptionRequest(
                ai_run_id=ai_run_id,
                draft_id=draft["draft_id"],
                decision="quoted",
                adopted_text_sha256=_sha256(output_text),
                actor="doctor-a",
            )
            first = service.record_external_ai_adoption("exam-001", request)
            repeated = service.record_external_ai_adoption("exam-001", request)

            self.assertEqual(repeated["adoption_id"], first["adoption_id"])
            with closing(sqlite3.connect(root / "exam.sqlite3")) as connection:
                count = connection.execute(
                    "SELECT COUNT(*) FROM external_ai_adoptions WHERE draft_id = ?",
                    (draft["draft_id"],),
                ).fetchone()[0]
            self.assertEqual(count, 1)

            with self.assertRaises(CaseServiceError) as conflict:
                service.record_external_ai_adoption(
                    "exam-001",
                    ExternalAiAdoptionRequest(
                        ai_run_id=ai_run_id,
                        draft_id=draft["draft_id"],
                        decision="rejected",
                        adopted_text_sha256=_sha256(output_text),
                        actor="doctor-a",
                    ),
                )
            self.assertEqual(conflict.exception.code, "EXTERNAL_AI_ADOPTION_CONFLICT")
            self.assertEqual(
                conflict.exception.message,
                "该 AI 建议稿已有不同的复核决定，请刷新病例后查看现有记录。",
            )
            self.assertNotIn("constraint", conflict.exception.message.lower())

    def test_exact_evidence_cache_requires_the_same_prompt_version(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            service, store, ai_run_id = self._service(root)
            input_text = "【本地图像AI证据】\n分析状态：已完成\n1. 疑似息肉区域；可信度 72.0%"
            output_text = "证据概览\n- [图像AI] 疑似息肉区域；可信度 72.0%\n一致与冲突\n- [综合] 未发现输入中明确写出的来源冲突。\n建议复核方向\n- [综合] 不同来源的内容需要医生分别核对。\n信息缺口\n- [综合] 现有来源未提供足够信息。\nAI结果仅供医生复核参考，不作为独立诊断结论。"
            prompt_version = "cloud-evidence-json-v1"
            service_identity = "DeepSeek|https://api.deepseek.com/chat/completions"
            draft = service.record_external_ai_draft(
                "exam-001",
                ExternalAiDraftSaveRequest(
                    ai_run_id=ai_run_id,
                    request_id="request-cache-1234567890",
                    provider="DeepSeek",
                    model="deepseek-v4-flash",
                    prompt_version=prompt_version,
                    service_identity=service_identity,
                    input_sha256=_sha256(input_text),
                    input_text=input_text,
                    output_text=output_text,
                    output_sha256=_sha256(output_text),
                    actor="医生甲",
                ),
            )
            cached = service.find_cached_external_ai_draft(
                "exam-001",
                ExternalAiDraftCacheLookupRequest(
                    ai_run_id=ai_run_id,
                    provider="DeepSeek",
                    model="deepseek-v4-flash",
                    prompt_version=prompt_version,
                    service_identity=service_identity,
                    input_sha256=_sha256(input_text),
                    input_text=input_text,
                ),
            )
            self.assertTrue(cached["cache_hit"])
            self.assertEqual(cached["draft_id"], draft["draft_id"])
            self.assertEqual(cached["content"], output_text)
            self.assertEqual(cached["prompt_version"], prompt_version)
            self.assertEqual(cached["service_identity"], service_identity)

            stale_prompt = service.find_cached_external_ai_draft(
                "exam-001",
                ExternalAiDraftCacheLookupRequest(
                    ai_run_id=ai_run_id,
                    provider="DeepSeek",
                    model="deepseek-v4-flash",
                    prompt_version="cloud-evidence-json-v2",
                    service_identity=service_identity,
                    input_sha256=_sha256(input_text),
                    input_text=input_text,
                ),
            )
            self.assertFalse(stale_prompt["cache_hit"])

            stale_service = service.find_cached_external_ai_draft(
                "exam-001",
                ExternalAiDraftCacheLookupRequest(
                    ai_run_id=ai_run_id,
                    provider="DeepSeek",
                    model="deepseek-v4-flash",
                    prompt_version=prompt_version,
                    service_identity="DeepSeek|https://another-reviewed-service.example.com/chat/completions",
                    input_sha256=_sha256(input_text),
                    input_text=input_text,
                ),
            )
            self.assertFalse(stale_service["cache_hit"])

            with closing(sqlite3.connect(root / "exam.sqlite3")) as connection:
                connection.execute(
                    "UPDATE external_ai_drafts SET prompt_version = ? WHERE draft_id = ?",
                    ("tampered-version", draft["draft_id"]),
                )
                connection.commit()
            with self.assertRaises(ExamBindingError) as tampered:
                store.get_external_ai_draft(draft["draft_id"])
            self.assertEqual(tampered.exception.code, "EXTERNAL_AI_DRAFT_INTEGRITY_FAILED")

    def test_wrong_hash_is_blocked_and_adopted_draft_is_linked_without_polluting_doctor_text(self) -> None:
        with TemporaryDirectory() as temporary:
            service, _store, ai_run_id = self._service(Path(temporary))
            output_text = "仅供医生复核的差异化文字建议。"
            draft = service.record_external_ai_draft(
                "exam-001",
                ExternalAiDraftSaveRequest(
                    ai_run_id=ai_run_id,
                    request_id="request-abcdefghijk",
                    provider="DeepSeek",
                    model="deepseek-v4-pro",
                    input_sha256=_sha256("脱敏输入"),
                    input_text="脱敏输入",
                    output_text=output_text,
                    output_sha256=_sha256(output_text),
                    actor="医生乙",
                ),
            )
            with self.assertRaises(CaseServiceError) as wrong_hash:
                service.record_external_ai_adoption(
                    "exam-001",
                    ExternalAiAdoptionRequest(
                        ai_run_id=ai_run_id,
                        draft_id=draft["draft_id"],
                        decision="quoted",
                        adopted_text_sha256="2" * 64,
                        actor="医生乙",
                    ),
                )
            self.assertEqual(wrong_hash.exception.code, "EXTERNAL_AI_ADOPTION_HASH_MISMATCH")

            service.record_external_ai_adoption(
                "exam-001",
                ExternalAiAdoptionRequest(
                    ai_run_id=ai_run_id,
                    draft_id=draft["draft_id"],
                    decision="quoted",
                    adopted_text_sha256=_sha256(output_text),
                    actor="医生乙",
                ),
            )
            review = service.save_doctor_review(
                "exam-001",
                DoctorReviewSaveRequest(
                    decision="confirmed",
                    note="医生核对当前图像后形成的复核依据。",
                    reviewed_by="医生乙",
                    ai_run_id=ai_run_id,
                    conclusion="医生独立结论。",
                    evidence="医生核对当前图像后形成的复核依据。",
                    external_ai_draft_ids=[draft["draft_id"]],
                ),
            )
            self.assertEqual(review["external_ai_draft_ids"], [draft["draft_id"]])
            self.assertNotIn(output_text, review["evidence"])

    def test_review_revision_restores_cloud_reference_when_quote_remains(self) -> None:
        with TemporaryDirectory() as temporary:
            service, store, ai_run_id = self._service(Path(temporary))
            input_text = "脱敏后的医生复核文字。"
            output_text = "建议保留不确定性，并由医生复核原始影像。"
            draft = service.record_external_ai_draft(
                "exam-001",
                ExternalAiDraftSaveRequest(
                    ai_run_id=ai_run_id,
                    request_id="request-revision-1234",
                    provider="DeepSeek",
                    model="deepseek-v4-flash",
                    input_sha256=_sha256(input_text),
                    input_text=input_text,
                    output_text=output_text,
                    output_sha256=_sha256(output_text),
                    actor="医生丙",
                ),
            )
            service.record_external_ai_adoption(
                "exam-001",
                ExternalAiAdoptionRequest(
                    ai_run_id=ai_run_id,
                    draft_id=draft["draft_id"],
                    decision="quoted",
                    adopted_text_sha256=_sha256(output_text),
                    actor="医生丙",
                ),
            )
            first = service.save_doctor_review(
                "exam-001",
                DoctorReviewSaveRequest(
                    decision="confirmed", note="医生首版复核依据。", reviewed_by="医生丙",
                    ai_run_id=ai_run_id, conclusion="医生独立结论。", evidence="医生首版复核依据。",
                    external_ai_draft_ids=[draft["draft_id"]],
                ),
            )
            self.assertEqual(first["external_ai_draft_ids"], [draft["draft_id"]])
            revised = service.save_doctor_review(
                "exam-001",
                DoctorReviewSaveRequest(
                    decision="confirmed", note="复核补充。", reviewed_by="医生丙",
                    ai_run_id=ai_run_id, previous_review_id=first["review_id"],
                    conclusion="医生修订结论。", evidence="复核补充。",
                    external_ai_draft_ids=[],
                ),
            )
            self.assertEqual(revised["external_ai_draft_ids"], [draft["draft_id"]])
            raw = store.get_review(revised["review_id"])
            evidence = json.loads(str(raw["evidence_json"]))
            self.assertEqual(evidence["external_ai_drafts"][0]["draft_id"], draft["draft_id"])


if __name__ == "__main__":
    unittest.main()
