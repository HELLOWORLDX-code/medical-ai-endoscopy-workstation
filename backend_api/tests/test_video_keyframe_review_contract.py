from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend_api.video_service import VideoServiceError, VideoSessionStore
from backend_api.schemas import (
    DoctorReviewSaveRequest,
    DoctorReviewSignRequest,
    ReportRequest,
    VideoKeyframeReviewSaveRequest,
)
from backend_api.case_service import CaseService, CaseServiceError
from EndoscopyAI_Software.core.exam_store import ExamBindingError, ExamStore, hash_payload


def _record_video_run(store: ExamStore, exam_id: str, source_hash: str, suffix: str) -> str:
    session_id = f"video-session-{suffix}-0123456789"
    result = {
        "request_id": f"request-{suffix}",
        "exam_id": exam_id,
        "video_session_id": session_id,
        "source_fingerprint": source_hash,
        "analysis_state": "completed",
        "duration_ms": 2000,
        "target_sample_fps": 1.0,
        "total_sample_frames": 2,
        "sampled_frame_count": 2,
        "analyzed_until_ms": 2000,
        "frames": [],
        "segments": [],
        "model_versions": [],
        "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
    }
    return str(store.record_video_ai_run(exam_id, source_hash, session_id, result)["video_ai_run_id"])


class VideoKeyframeReviewContractTests(unittest.TestCase):
    def test_video_only_case_can_be_signed_reported_and_completed_without_image_ai(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"ENDOSCOPY_AI_DATA_DIR": directory},
        ):
            store = ExamStore(Path(directory) / "exam.sqlite3")
            source_hash = "a" * 64
            store.create_video_exam("EXAM-VIDEO-COMPLETE", "PATIENT-VIDEO", source_hash)
            video_ai_run_id = _record_video_run(store, "EXAM-VIDEO-COMPLETE", source_hash, "complete")
            keyframe = store.create_video_keyframe_review(
                "EXAM-VIDEO-COMPLETE",
                video_ai_run_id=video_ai_run_id,
                video_session_id="video-session-complete-0123456789",
                video_source_hash=source_hash,
                keyframe_id="keyframe_complete_0123456789",
                frame_index=42,
                timestamp_ms=1680,
                thumbnail_hash="b" * 64,
                label="suspected_polyp",
                decision="confirmed",
                note="医生确认该关键帧存在需要进一步处理的疑似息肉区域。",
                reviewer="医生乙",
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]

            draft = service.save_doctor_review(
                "EXAM-VIDEO-COMPLETE",
                DoctorReviewSaveRequest(
                    decision="confirmed",
                    note="已复核视频关键帧和时间位置。",
                    reviewed_by="医生乙",
                    conclusion="视频关键帧提示一处息肉样隆起，需结合完整视频和病理结果处理。",
                    evidence="已保存并校验的视频关键帧医生复核记录。",
                    doctor_result="true_polyp",
                    recommendations=["结合完整内镜视频复核病灶边界，并按临床流程决定是否取样或处理。"],
                    disposition_advice="由消化内镜医生结合原视频完成最终处置。",
                    structured_lesions=[{
                        "location": "视频关键帧 42",
                        "count": 1,
                        "max_diameter": "未测量",
                        "morphology_description": "息肉样隆起，尺寸未测量",
                        "doctor_assessment": "医生确认需进一步复核",
                        "handling": "结合原视频和必要的病理结果决定",
                    }],
                ),
            )
            signed = service.sign_doctor_review(
                "EXAM-VIDEO-COMPLETE",
                DoctorReviewSignRequest(
                    ai_run_id=None,
                    review_id=str(draft["review_id"]),
                    signer="医生乙",
                ),
            )
            report = service.generate_report(
                ReportRequest(
                    exam_id="EXAM-VIDEO-COMPLETE",
                    ai_run_id=None,
                    review_id=str(signed["review_id"]),
                    format="pdf",
                ),
            )

            self.assertIsNone(draft["ai_run_id"])
            self.assertIsNone(draft["ocr_document_id"])
            self.assertEqual(signed["sign_status"], "signed")
            self.assertIsNone(report["ai_run_id"])
            self.assertEqual(report["report_status"], "signed")
            self.assertTrue(report["content_base64"])
            detail = service.get_case("EXAM-VIDEO-COMPLETE")
            self.assertEqual(detail["status"], "completed")
            self.assertEqual(detail["review"]["review_id"], signed["review_id"])
            reopened = service.get_report_artifact(str(report["report_id"]))
            self.assertEqual(reopened["content_sha256"], report["content_sha256"])
            self.assertEqual(
                store.get_video_keyframe_review(str(keyframe["keyframe_review_id"]))["content_hash"],
                keyframe["content_hash"],
            )

    def test_video_signature_rejects_pending_or_changed_keyframe_facts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = ExamStore(Path(directory) / "exam.sqlite3")
            source_hash = "c" * 64
            store.create_video_exam("EXAM-VIDEO-LOCK", "PATIENT-LOCK", source_hash)
            video_ai_run_id = _record_video_run(store, "EXAM-VIDEO-LOCK", source_hash, "lock")
            store.create_video_keyframe_review(
                "EXAM-VIDEO-LOCK",
                video_ai_run_id=video_ai_run_id,
                video_session_id="video-session-lock-0123456789",
                video_source_hash=source_hash,
                keyframe_id="keyframe_lock_0123456789",
                frame_index=10,
                timestamp_ms=400,
                thumbnail_hash="d" * 64,
                label="other",
                decision="pending",
                note="等待医生确认。",
                reviewer="医生丙",
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            draft = service.save_doctor_review(
                "EXAM-VIDEO-LOCK",
                DoctorReviewSaveRequest(
                    decision="needs_more_data",
                    note="关键帧尚待确认。",
                    reviewed_by="医生丙",
                    conclusion="资料不足，暂不形成最终结论。",
                    evidence="待确认的视频关键帧。",
                    doctor_result="no_abnormality",
                    recommendations=["补充复核。"],
                    disposition_advice="暂缓签署。",
                ),
            )
            with self.assertRaises(CaseServiceError) as raised:
                service.sign_doctor_review(
                    "EXAM-VIDEO-LOCK",
                    DoctorReviewSignRequest(
                        ai_run_id=None,
                        review_id=str(draft["review_id"]),
                        signer="医生丙",
                    ),
                )
            self.assertEqual(raised.exception.code, "VIDEO_REVIEW_DECISION_REQUIRED")

    def test_client_request_cannot_supply_keyframe_evidence(self) -> None:
        fields = set(VideoKeyframeReviewSaveRequest.model_fields)
        self.assertNotIn("frame_index", fields)
        self.assertNotIn("timestamp_ms", fields)
        self.assertNotIn("thumbnail_sha256", fields)
        self.assertNotIn("video_source_hash", fields)

    def test_session_binds_server_generated_keyframe_evidence(self) -> None:
        thumbnail = b"bounded-keyframe-thumbnail"
        inspection = {
            "video_session_id": "video_0123456789abcdef",
            "reconstruction_quality": {
                "state": "relative_map_only",
                "score": 76.5,
                "checked_frames": 18,
                "valid_frames": 18,
                "sharpness_mean": 96.0,
                "specular_ratio": 0.08,
                "stable_pair_ratio": 0.72,
                "median_motion_px": 8.0,
                "calibrated_camera": False,
                "reasons": [],
                "message": "仅允许生成非计量相对空间地图。",
                "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
            },
            "calibration": {
                "state": "uncalibrated",
                "profile": None,
                "message": "未选择设备标定档案：本次仅可生成非计量相对空间地图。",
                "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
            },
            "keyframes": [{
                "keyframe_id": "keyframe_0123456789abcdef",
                "frame_index": 42,
                "timestamp_ms": 1680,
                "thumbnail_jpeg_base64": __import__("base64").b64encode(thumbnail).decode("ascii"),
            }],
        }
        sessions = VideoSessionStore()
        sessions.register(
            inspection,
            source_grant_id="grant_0123456789abcdef",
            source_fingerprint="a" * 64,
        )

        session, evidence = sessions.resolve(
            "video_0123456789abcdef",
            "keyframe_0123456789abcdef",
        )

        self.assertEqual(session.source_fingerprint, "a" * 64)
        self.assertEqual(evidence.frame_index, 42)
        self.assertEqual(evidence.timestamp_ms, 1680)
        self.assertEqual(evidence.thumbnail_sha256, sha256(thumbnail).hexdigest())
        with self.assertRaises(VideoServiceError):
            sessions.resolve("video_0123456789abcdef", "keyframe_forged")

    def test_store_persists_hash_bound_metadata_without_video_bytes_or_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = ExamStore(Path(directory) / "exam.sqlite3")
            store.create_video_exam("EXAM-VIDEO-001", "PATIENT-001", "b" * 64)
            video_ai_run_id = _record_video_run(store, "EXAM-VIDEO-001", "b" * 64, "store")
            saved = store.create_video_keyframe_review(
                "EXAM-VIDEO-001",
                video_ai_run_id=video_ai_run_id,
                video_session_id="video-session-store-0123456789",
                video_source_hash="b" * 64,
                keyframe_id="keyframe_0123456789abcdef",
                frame_index=84,
                timestamp_ms=3360,
                thumbnail_hash="c" * 64,
                label="suspected_polyp",
                decision="confirmed",
                note="医生确认该帧需要进一步复核。",
                reviewer="复核医生",
                training_candidate=True,
            )
            payload = {
                "exam_id": "EXAM-VIDEO-001",
                "video_ai_run_id": video_ai_run_id,
                "video_source_hash": "b" * 64,
                "keyframe_id": "keyframe_0123456789abcdef",
                "frame_index": 84,
                "timestamp_ms": 3360,
                "thumbnail_hash": "c" * 64,
                "label": "suspected_polyp",
                "decision": "confirmed",
                "note": "医生确认该帧需要进一步复核。",
                "reviewer": "复核医生",
                "training_candidate": True,
            }
            self.assertEqual(saved["content_hash"], hash_payload(payload))
            serialized = json.dumps(saved, ensure_ascii=False)
            self.assertNotIn("source_path", serialized)
            self.assertNotIn("thumbnail_jpeg_base64", serialized)
            self.assertEqual(len(store.list_video_keyframe_reviews("EXAM-VIDEO-001")), 1)

    def test_video_source_cannot_cross_exam_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = ExamStore(Path(directory) / "exam.sqlite3")
            store.create_video_exam("EXAM-VIDEO-A", "PATIENT-A", "d" * 64)
            store.create_video_exam("EXAM-VIDEO-B", "PATIENT-B", "e" * 64)
            video_ai_run_id = _record_video_run(store, "EXAM-VIDEO-A", "d" * 64, "cross")
            with self.assertRaisesRegex(ExamBindingError, "当前视频没有绑定到该病例"):
                store.create_video_keyframe_review(
                    "EXAM-VIDEO-B",
                    video_ai_run_id=video_ai_run_id,
                    video_session_id="video-session-cross-0123456789",
                    video_source_hash="d" * 64,
                    keyframe_id="keyframe_0123456789abcdef",
                    frame_index=1,
                    timestamp_ms=40,
                    thumbnail_hash="f" * 64,
                    label="normal",
                    decision="confirmed",
                    note="跨病例来源应被拒绝。",
                    reviewer="复核医生",
                )

    def test_historical_video_reauthorization_requires_exact_bound_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = ExamStore(Path(directory) / "exam.sqlite3")
            store.create_video_exam("EXAM-VIDEO-HISTORY", "PATIENT-HISTORY", "1" * 64)
            video_ai_run_id = _record_video_run(store, "EXAM-VIDEO-HISTORY", "1" * 64, "history")
            store.create_video_keyframe_review(
                "EXAM-VIDEO-HISTORY",
                video_ai_run_id=video_ai_run_id,
                video_session_id="video-session-history-0123456789",
                video_source_hash="1" * 64,
                keyframe_id="keyframe_0123456789abcdef",
                frame_index=10,
                timestamp_ms=400,
                thumbnail_hash="2" * 64,
                label="normal",
                decision="confirmed",
                note="历史视频复核记录。",
                reviewer="复核医生",
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            verified = service.verify_historical_video("EXAM-VIDEO-HISTORY", "1" * 64)
            self.assertEqual(verified["restored_review_count"], 1)
            with self.assertRaises(CaseServiceError) as raised:
                service.verify_historical_video("EXAM-VIDEO-HISTORY", "3" * 64)
            self.assertEqual(raised.exception.code, "HISTORICAL_VIDEO_MISMATCH")

    def test_keyframe_review_rejects_a_different_video_session(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = ExamStore(Path(directory) / "exam.sqlite3")
            source_hash = "4" * 64
            store.create_video_exam("EXAM-VIDEO-SESSION", "PATIENT-SESSION", source_hash)
            video_ai_run_id = _record_video_run(
                store,
                "EXAM-VIDEO-SESSION",
                source_hash,
                "session-a",
            )
            with self.assertRaises(ExamBindingError) as raised:
                store.create_video_keyframe_review(
                    "EXAM-VIDEO-SESSION",
                    video_ai_run_id=video_ai_run_id,
                    video_session_id="video-session-session-b-0123456789",
                    video_source_hash=source_hash,
                    keyframe_id="keyframe_session_0123456789",
                    frame_index=5,
                    timestamp_ms=200,
                    thumbnail_hash="5" * 64,
                    label="normal",
                    decision="confirmed",
                    note="错误会话不应写入。",
                    reviewer="复核医生",
                )
            self.assertEqual(raised.exception.code, "VIDEO_AI_RUN_MISMATCH")

    def test_new_video_run_invalidates_previous_current_review(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = ExamStore(Path(directory) / "exam.sqlite3")
            source_hash = "6" * 64
            exam_id = "EXAM-VIDEO-RERUN"
            store.create_video_exam(exam_id, "PATIENT-RERUN", source_hash)
            run_a = _record_video_run(store, exam_id, source_hash, "run-a")
            store.create_video_keyframe_review(
                exam_id,
                video_ai_run_id=run_a,
                video_session_id="video-session-run-a-0123456789",
                video_source_hash=source_hash,
                keyframe_id="keyframe_run_a_0123456789",
                frame_index=5,
                timestamp_ms=200,
                thumbnail_hash="7" * 64,
                label="normal",
                decision="confirmed",
                note="第一次运行的复核。",
                reviewer="复核医生",
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            service.save_doctor_review(
                exam_id,
                DoctorReviewSaveRequest(
                    decision="confirmed",
                    note="已复核第一次视频运行。",
                    reviewed_by="复核医生",
                    conclusion="第一次运行未见明确异常。",
                    evidence="第一次视频关键帧复核。",
                    doctor_result="no_abnormality",
                    recommendations=["结合完整视频继续常规复核。"],
                    disposition_advice="按常规流程处理。",
                    structured_lesions=[],
                ),
            )
            before = service.get_case(exam_id)
            self.assertIsNotNone(before["review"])
            self.assertEqual(len(before["video_keyframe_reviews"]), 1)

            run_b = _record_video_run(store, exam_id, source_hash, "run-b")
            after = service.get_case(exam_id)
            self.assertEqual(
                after["video_analysis"]["persistence"]["video_ai_run_id"],
                run_b,
            )
            self.assertIsNone(after["review"])
            self.assertEqual(after["video_keyframe_reviews"], [])
            self.assertEqual(after["status"], "pending_review")


if __name__ == "__main__":
    unittest.main()
