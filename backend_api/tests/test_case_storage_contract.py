"""Regression tests for local case bindings without loading AI or OCR models.

Run on a clean Windows environment with:
    python -m unittest backend_api.tests.test_case_storage_contract
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
LEGACY_ROOT = ROOT / "EndoscopyAI_Software"
if str(LEGACY_ROOT) not in sys.path:
    sys.path.insert(0, str(LEGACY_ROOT))

from core.exam_store import ExamBindingError, ExamStore, hash_payload  # noqa: E402

from backend_api.case_service import CaseService, CaseServiceError  # noqa: E402
from backend_api import legacy_bridge  # noqa: E402
from backend_api.schemas import ApiError, DoctorReviewSaveRequest, DoctorReviewSignRequest, VideoSegmentReviewSaveRequest  # noqa: E402


class _CaseStoreFixture:
    def __init__(self) -> None:
        self.exam = {
            "exam_id": "exam-current",
            "patient_id": "PATIENT-001",
            "exam_type": "内镜检查",
            "exam_time": "2026-07-15",
        }
        self.runs = [
            {
                "ai_run_id": "ai-old",
                "media_id": "media-old",
                "status": "completed",
                "result_json": '{"status":"MEDIUM_PRIORITY_POLYP","risk_level":"中优先","findings":[]}',
            },
            {
                "ai_run_id": "ai-current",
                "media_id": "media-current",
                "status": "completed",
                "result_json": '{"status":"NO_CLEAR_FINDING","risk_level":"低优先","findings":[]}',
            },
            {
                "ai_run_id": "ai-failed-afterward",
                "media_id": "media-failed",
                "status": "failed",
                "result_json": '{"error":"model unavailable"}',
            },
        ]
        for run in self.runs:
            result = json.loads(run["result_json"])
            run["exam_id"] = "exam-current"
            run["result_hash"] = hash_payload(result)

    def list_ai_runs(self, _exam_id: str):
        return list(self.runs)

    def get_exam(self, exam_id: str):
        if exam_id != self.exam["exam_id"]:
            raise CaseServiceError("EXAM_NOT_FOUND", "病例不存在。")
        return dict(self.exam)

    def get_media(self, media_id: str):
        if media_id != "media-current":
            raise CaseServiceError("MEDIA_NOT_FOUND", "影像不存在。")
        return {"media_id": media_id, "exam_id": "exam-current", "source_hash": "a" * 64}

    def list_reports(self, _exam_id: str):
        return []

    def list_video_keyframe_reviews(self, _exam_id: str):
        return []

    def list_training_candidates(self, *, exam_id: str | None = None, qc_status: str | None = None):
        return []

    def list_media(self, _exam_id: str):
        return [
            {"media_id": "media-old", "source_path": "C:/old.jpg"},
            {"media_id": "media-current", "source_path": "C:/current.jpg"},
        ]

    def list_ocr_documents(self, _exam_id: str):
        return []

    def list_reviews(self, _exam_id: str, *, ai_run_id: str | None = None):
        # A review exists for the old run only. Returning it for the current
        # run would reproduce the exact cross-run display bug this test blocks.
        if ai_run_id == "ai-old":
            return [_review_fixture("review-old", "ai-old", "draft")]
        return []


def _review_fixture(review_id: str, ai_run_id: str, sign_status: str) -> dict[str, object]:
    evidence = {"decision": "confirmed", "note": "复核记录"}
    row: dict[str, object] = {
        "review_id": review_id,
        "exam_id": "exam-current",
        "lesion_id": "",
        "ai_run_id": ai_run_id,
        "revision": 1,
        "sign_status": sign_status,
        "reviewer": "医生甲",
        "conclusion": "医生复核结论",
        "created_at": "2026-07-15T00:00:00Z",
        "evidence_json": json.dumps(evidence, ensure_ascii=False),
    }
    row["content_hash"] = hash_payload({
        "exam_id": "exam-current",
        "lesion_id": "",
        "ai_run_id": ai_run_id,
        "reviewer": "医生甲",
        "conclusion": "医生复核结论",
        "evidence": evidence,
        "sign_status": sign_status,
    })
    return row


class LocalCaseStorageContractTests(unittest.TestCase):
    def test_existing_exam_table_is_migrated_with_visible_workspace_default(self) -> None:
        with TemporaryDirectory() as temporary:
            database = Path(temporary) / "legacy.sqlite3"
            connection = sqlite3.connect(database)
            try:
                connection.execute(
                    """
                    CREATE TABLE exams (
                        exam_id TEXT PRIMARY KEY,
                        patient_id TEXT NOT NULL,
                        accession_number TEXT NOT NULL DEFAULT '',
                        exam_type TEXT NOT NULL DEFAULT '',
                        exam_time TEXT NOT NULL DEFAULT '',
                        exam_info_json TEXT NOT NULL,
                        info_hash TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'active',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        created_by TEXT NOT NULL,
                        updated_by TEXT NOT NULL
                    )
                    """
                )
                connection.commit()
            finally:
                connection.close()

            store = ExamStore(database)
            created = store.create_exam("exam-migrated", "patient-migrated")

            self.assertEqual(created["workspace_archived"], 0)
            self.assertEqual(created["workspace_archived_at"], "")

    def test_workspace_archive_hides_without_changing_clinical_case_data(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "exam.sqlite3"
            image = root / "source.jpg"
            image.write_bytes(b"archived-case-source")
            store = ExamStore(database)
            store.create_exam("exam-archive", "patient-archive", exam_type="结肠镜检查")
            store.register_media_and_record_ai_run(
                "exam-archive",
                {"status": "NO_CLEAR_FINDING", "risk_level": "低优先", "findings": []},
                source_path=image,
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]

            before = service.get_case("exam-archive")
            archived = service.set_workspace_archived("exam-archive", True, actor="医生甲")
            duplicate = service.set_workspace_archived("exam-archive", True, actor="医生甲")
            restored = service.set_workspace_archived("exam-archive", False, actor="医生甲")

            self.assertFalse(before["workspace_archived"])
            self.assertTrue(archived["workspace_archived"])
            self.assertTrue(duplicate["workspace_archived"])
            self.assertFalse(restored["workspace_archived"])
            self.assertEqual(archived["status"], before["status"])
            self.assertEqual(archived["imported_media_count"], before["imported_media_count"])
            self.assertEqual(archived["ai_analysis"]["persistence"]["ai_run_id"], before["ai_analysis"]["persistence"]["ai_run_id"])
            connection = sqlite3.connect(database)
            try:
                events = connection.execute(
                    """
                    SELECT event_type FROM audit_events
                    WHERE exam_id = ? AND event_type LIKE 'exam.workspace_%'
                    ORDER BY created_at, rowid
                    """,
                    ("exam-archive",),
                ).fetchall()
            finally:
                connection.close()
            self.assertEqual(
                [row[0] for row in events],
                ["exam.workspace_archived", "exam.workspace_restored"],
            )

    def test_video_import_binds_existing_exam_without_creating_duplicate_case(self) -> None:
        with TemporaryDirectory() as temporary:
            store = ExamStore(Path(temporary) / "exam.sqlite3")
            store.create_exam("exam-current", "patient-current")
            source_hash = "e" * 64

            first = store.bind_video_source("exam-current", source_hash)
            duplicate = store.bind_video_source("exam-current", source_hash)

            self.assertEqual(first["video_source_id"], duplicate["video_source_id"])
            self.assertEqual(first["exam_id"], "exam-current")
            self.assertEqual(len(store.list_exams()), 1)

            store.create_exam("exam-other", "patient-other")
            with self.assertRaises(ExamBindingError) as raised:
                store.bind_video_source("exam-other", source_hash)
            self.assertEqual(raised.exception.code, "VIDEO_SOURCE_ALREADY_BOUND")

    def test_case_detail_keeps_each_image_analysis_for_one_exam(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            first_image = root / "first.jpg"
            second_image = root / "second.jpg"
            first_image.write_bytes(b"first-case-image")
            second_image.write_bytes(b"second-case-image")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-multi-image", "patient-current", exam_type="结肠镜检查")
            for source in (first_image, second_image):
                store.register_media_and_record_ai_run(
                    "exam-multi-image",
                    {"status": "NO_CLEAR_FINDING", "risk_level": "低优先", "findings": []},
                    source_path=source,
                )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]

            detail = service.get_case("exam-multi-image")

            self.assertEqual(detail["imported_media_count"], 2)
            self.assertEqual(len(detail["image_analyses"]), 2)
            self.assertEqual(
                {record["file_name"] for record in detail["image_analyses"]},
                {"first.jpg", "second.jpg"},
            )
            self.assertEqual(
                detail["ai_analysis"]["persistence"]["ai_run_id"],
                detail["image_analyses"][-1]["ai_run_id"],
            )

    def test_case_detail_keeps_latest_run_and_review_per_image(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            first_image = root / "first.jpg"
            second_image = root / "second.jpg"
            first_image.write_bytes(b"first-case-image")
            second_image.write_bytes(b"second-case-image")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-multi-review", "patient-current", exam_type="结肠镜检查")
            _, first_run = store.register_media_and_record_ai_run(
                "exam-multi-review",
                {"status": "NO_CLEAR_FINDING", "risk_level": "低优先", "findings": []},
                source_path=first_image,
            )
            _, old_second_run = store.register_media_and_record_ai_run(
                "exam-multi-review",
                {"status": "MEDIUM_PRIORITY_POLYP", "risk_level": "中优先", "findings": []},
                source_path=second_image,
            )
            _, latest_second_run = store.register_media_and_record_ai_run(
                "exam-multi-review",
                {"status": "NO_CLEAR_FINDING", "risk_level": "低优先", "findings": []},
                source_path=second_image,
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            saved = service.save_doctor_review("exam-multi-review", DoctorReviewSaveRequest(
                decision="confirmed",
                note="第一张图片复核记录",
                reviewed_by="医生甲",
                ai_run_id=str(first_run["ai_run_id"]),
                conclusion="第一张图片未见明确异常。",
                evidence="复核第一张内镜原图。",
                doctor_result="no_abnormality",
            ))

            detail = service.get_case("exam-multi-review")

            self.assertEqual(len(detail["image_analyses"]), 2)
            first_record = next(item for item in detail["image_analyses"] if item["file_name"] == "first.jpg")
            second_record = next(item for item in detail["image_analyses"] if item["file_name"] == "second.jpg")
            self.assertEqual(first_record["review"]["review_id"], saved["review_id"])
            self.assertEqual(first_record["analysis"]["persistence"]["source_hash"], first_run["result_hash"])
            self.assertEqual(second_record["ai_run_id"], latest_second_run["ai_run_id"])
            self.assertNotEqual(second_record["ai_run_id"], old_second_run["ai_run_id"])
            self.assertIsNone(second_record["review"])

    def test_video_ai_result_is_persisted_separately_and_restored_with_case(self) -> None:
        with TemporaryDirectory() as temporary:
            source_hash = "f" * 64
            store = ExamStore(Path(temporary) / "exam.sqlite3")
            store.create_video_exam("exam-video-ai", "patient-video", source_hash)
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            result = {
                "request_id": "request-video-ai",
                "exam_id": "exam-video-ai",
                "video_session_id": "video-session-12345",
                "source_fingerprint": source_hash,
                "analysis_state": "completed",
                "duration_ms": 4000,
                "target_sample_fps": 1.5,
                "total_sample_frames": 6,
                "sampled_frame_count": 6,
                "analyzed_until_ms": 3800,
                "frames": [],
                "segments": [
                    {
                        "segment_id": "segment-stable",
                        "label": "疑似息肉区域",
                        "start_ms": 1000,
                        "end_ms": 1600,
                        "representative_timestamp_ms": 1200,
                        "confidence": 0.74,
                        "risk_level": "high",
                        "box": {"x": 0.2, "y": 0.2, "width": 0.3, "height": 0.3},
                        "source_models": ["current_best", "polyp_specialist_v23"],
                        "frame_count": 2,
                    }
                ],
                "model_versions": [],
                "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
            }

            persistence = service.persist_video_analysis(
                "exam-video-ai",
                source_hash,
                "video-session-12345",
                result,
            )
            detail = service.get_case("exam-video-ai")

            self.assertTrue(persistence["stored"])
            self.assertEqual(detail["video_analysis"]["exam_id"], "exam-video-ai")
            self.assertEqual(detail["video_analysis"]["segments"][0]["segment_id"], "segment-stable")
            self.assertEqual(detail["risk_level"], "high")
            self.assertEqual(detail["status"], "pending_review")
            self.assertEqual(len(store.list_video_ai_runs("exam-video-ai")), 1)

            saved_review = service.save_video_segment_review(
                "exam-video-ai",
                VideoSegmentReviewSaveRequest(
                    video_session_id="video-session-12345",
                    video_ai_run_id=str(persistence["video_ai_run_id"]),
                    segment_id="segment-stable",
                    label="suspected_polyp",
                    decision="confirmed",
                    note="医生复核该片段后确认需进一步评估。",
                    reviewed_by="复核医生",
                    training_candidate=True,
                ),
                video_source_hash=source_hash,
            )
            reviewed_detail = service.get_case("exam-video-ai")
            self.assertEqual(saved_review["timestamp_ms"], 1200)
            self.assertEqual(saved_review["decision"], "confirmed")
            self.assertTrue(saved_review["training_candidate"])
            self.assertEqual(len(reviewed_detail["video_keyframe_reviews"]), 1)
            self.assertEqual(len(reviewed_detail["training_candidates"]), 1)

            mismatched = dict(result, exam_id="exam-other")
            with self.assertRaises(CaseServiceError):
                service.persist_video_analysis(
                    "exam-video-ai",
                    source_hash,
                    "video-session-12345",
                    mismatched,
                )

    def test_relative_reconstruction_is_stored_separately_and_rejects_mesh_claims(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "exam.sqlite3"
            source_hash = "c" * 64
            store = ExamStore(database)
            store.create_video_exam("exam-video", "patient-video", source_hash)
            result = {
                "state": "completed",
                "point_count": 200,
                "accepted_pairs": 5,
                "frame_count_used": 12,
                "source_window_start_ms": 100,
                "source_window_end_ms": 2400,
                "calibration_used": True,
                "metric_scale_available": False,
                "mesh_generated": False,
                "reconstruction_quality": {
                    "state": "relative_map_candidate",
                    "score": 88.0,
                    "valid_frames": 11,
                    "checked_frames": 12,
                },
            }
            record = store.record_reconstruction(
                "exam-video", video_source_hash=source_hash, result=result, actor="医生甲"
            )
            self.assertEqual(record["video_source_hash"], source_hash)
            self.assertEqual(record["quality_state"], "relative_map_candidate")
            stored = json.loads(record["result_json"])
            self.assertEqual(stored["source_video_sha256"], source_hash)
            self.assertEqual(record["result_hash"], hash_payload(stored))
            self.assertEqual(len(store.list_reconstruction_records("exam-video")), 1)
            invalid = dict(result, mesh_generated=True)
            with self.assertRaises(ExamBindingError) as raised:
                store.record_reconstruction("exam-video", video_source_hash=source_hash, result=invalid)
            self.assertEqual(raised.exception.code, "RECONSTRUCTION_SCOPE_INVALID")

    def test_case_service_persists_relative_map_with_report_provenance(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_hash = "d" * 64
            store = ExamStore(root / "exam.sqlite3")
            store.create_video_exam("exam-service-video", "patient-video", source_hash)
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            saved = service.persist_reconstruction(
                "exam-service-video",
                source_hash,
                {
                    "state": "completed",
                    "accepted_pairs": 4,
                    "frame_count_used": 10,
                    "source_window_start_ms": 500,
                    "source_window_end_ms": 2200,
                    "calibration_used": False,
                    "metric_scale_available": False,
                    "reconstruction_quality": {
                        "state": "relative_map_only",
                        "score": 72.0,
                        "valid_frames": 8,
                        "checked_frames": 10,
                    },
                },
            )
            self.assertTrue(saved["stored"])
            self.assertEqual(saved["video_source_hash"], source_hash)
            self.assertEqual(saved["reconstruction_provenance"]["source_video_sha256"], source_hash)
            record = store.get_reconstruction_record(saved["reconstruction_id"])
            raw = json.loads(record["result_json"])
            self.assertEqual(raw["reconstruction_provenance"], saved["reconstruction_provenance"])
            detail = service.get_case("exam-service-video")
            self.assertEqual(len(detail["reconstruction_records"]), 1)
            summary = detail["reconstruction_records"][0]
            self.assertEqual(summary["reconstruction_id"], saved["reconstruction_id"])
            self.assertEqual(summary["video_source_hash"], source_hash)
            self.assertEqual(summary["quality_state"], "relative_map_only")
            self.assertFalse(summary["calibration_used"])

    def test_doctor_clinical_fields_survive_sqlite_reload_and_schema_migration(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "review-source.jpg"
            image.write_bytes(b"doctor-review-source")
            database = root / "exam.sqlite3"
            store = ExamStore(database)
            store.create_exam("exam-review", "patient-review")
            _media, run = store.register_media_and_record_ai_run(
                "exam-review", {"status": "POLYP_REVIEW", "findings": []}, source_path=image
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            saved = service.save_doctor_review("exam-review", DoctorReviewSaveRequest(
                decision="confirmed",
                note="医生复核记录",
                reviewed_by="医生甲",
                ai_run_id=str(run["ai_run_id"]),
                conclusion="乙状结肠息肉，已活检。",
                evidence="内镜原图和检查记录",
                doctor_result="true_polyp",
                follow_up_advice=["6个月后复查内镜", "等待病理结果"],
                disposition_record="根据病理结果决定后续处置。",
                lesions=[{
                    "location": "乙状结肠",
                    "count": 1,
                    "max_diameter": "6 mm",
                    "morphology": "无蒂隆起",
                    "doctor_assessment": "医生确认息肉",
                    "disposition": "已活检",
                }],
            ))

            reloaded_store = ExamStore(database)
            reloaded_service = CaseService()
            reloaded_service._store = lambda: reloaded_store  # type: ignore[method-assign]
            detail = reloaded_service.get_case("exam-review")
            review = detail["review"]
            self.assertEqual(review["review_id"], saved["review_id"])
            self.assertEqual(review["doctor_result"], "true_polyp")
            self.assertEqual(review["recommendations"], ["6个月后复查内镜", "等待病理结果"])
            self.assertEqual(review["disposition_advice"], "根据病理结果决定后续处置。")
            self.assertEqual(review["structured_lesions"][0]["morphology_description"], "无蒂隆起")
            connection = reloaded_store._connect()
            try:
                columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(reviews)")}
                version = connection.execute(
                    "SELECT value FROM schema_meta WHERE key = 'schema_version'"
                ).fetchone()[0]
            finally:
                connection.close()
            self.assertIn("doctor_clinical_json", columns)
            # Schema 14 adds independently protected reconstruction records,
            # while preserving the earlier cloud-draft identity binding.
            self.assertEqual(version, "18")

    def test_schema10_legacy_lesions_migrate_without_changing_review_evidence(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "schema10-source.jpg"
            image.write_bytes(b"schema10-review-source")
            database = root / "exam.sqlite3"
            store = ExamStore(database)
            store.create_exam("exam-schema10", "patient-schema10")
            _media, run = store.register_media_and_record_ai_run(
                "exam-schema10", {"status": "POLYP_REVIEW", "findings": []}, source_path=image
            )
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            saved = service.save_doctor_review("exam-schema10", DoctorReviewSaveRequest(
                decision="confirmed",
                reviewed_by="医生甲",
                ai_run_id=str(run["ai_run_id"]),
                conclusion="发现两处息肉，均已处理。",
                evidence="仅包含医生复核依据，不写入结构化临床字段。",
                doctor_result="true_polyp",
                recommendations=["不适用"],
                structured_lesions=[{
                    "location": "乙状结肠", "count": 1, "max_diameter": "6 mm",
                    "morphology_description": "无蒂隆起", "handling": "已活检",
                }],
            ))
            review = store.get_review(saved["review_id"])
            evidence_json_before = str(review["evidence_json"])
            evidence = json.loads(evidence_json_before)
            legacy_clinical = {
                "doctor_result": "true_polyp",
                "recommendations": ["不适用"],
                "disposition_advice": "",
                "lesions": [
                    {
                        "location": "乙状结肠", "count": 1, "max_diameter": "6 mm",
                        "morphology": "无蒂隆起", "disposition": "已活检",
                    },
                    {
                        "location": "直肠", "count": 1, "max_diameter": "4 mm",
                        "morphology": "扁平隆起", "action": "已完整切除",
                    },
                ],
            }
            for lesion in legacy_clinical["lesions"]:
                lesion["assessment"] = "legacy clinician assessment"
            legacy_hash = hash_payload({
                "exam_id": review["exam_id"],
                "lesion_id": review["lesion_id"] or "",
                "ai_run_id": review["ai_run_id"] or "",
                "reviewer": review["reviewer"],
                "conclusion": review["conclusion"],
                "evidence": evidence,
                "sign_status": review["sign_status"],
                "doctor_clinical": legacy_clinical,
            })
            connection = store._connect()
            try:
                connection.execute(
                    "UPDATE reviews SET doctor_clinical_json = ?, content_hash = ? WHERE review_id = ?",
                    (json.dumps(legacy_clinical, ensure_ascii=False), legacy_hash, saved["review_id"]),
                )
                connection.execute(
                    "UPDATE schema_meta SET value = '10' WHERE key = 'schema_version'"
                )
                connection.commit()
            finally:
                connection.close()

            migrated_store = ExamStore(database)
            migrated_service = CaseService()
            migrated_service._store = lambda: migrated_store  # type: ignore[method-assign]
            detail = migrated_service.get_case("exam-schema10")
            lesions = detail["review"]["structured_lesions"]
            self.assertEqual(
                [(item["morphology_description"], item["handling"]) for item in lesions],
                [("无蒂隆起", "已活检"), ("扁平隆起", "已完整切除")],
            )
            self.assertNotIn("morphology", lesions[0])
            self.assertNotIn("action", lesions[1])
            self.assertEqual(
                [item["doctor_assessment"] for item in lesions],
                ["legacy clinician assessment", "legacy clinician assessment"],
            )
            migrated_review = migrated_store.get_review(saved["review_id"])
            self.assertEqual(migrated_review["evidence_json"], evidence_json_before)
            signed = migrated_service.sign_doctor_review(
                "exam-schema10",
                DoctorReviewSignRequest(
                    ai_run_id=str(run["ai_run_id"]),
                    review_id=saved["review_id"],
                    signer="医生甲",
                ),
            )
            self.assertEqual(len(signed["structured_lesions"]), 2)
            self.assertEqual(signed["structured_lesions"][1]["handling"], "已完整切除")

    def test_historical_image_requires_exact_current_ai_source_hash(self) -> None:
        fixture = _CaseStoreFixture()
        service = CaseService()
        service._store = lambda: fixture  # type: ignore[method-assign]
        verified = service.verify_historical_image("exam-current", "a" * 64, "patient-source.jpg")
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["file_name"], "patient-source.jpg")
        with self.assertRaises(CaseServiceError) as raised:
            service.verify_historical_image("exam-current", "b" * 64, "wrong.jpg")
        self.assertEqual(raised.exception.code, "HISTORICAL_MEDIA_MISMATCH")

    def test_same_source_hash_cannot_be_bound_to_two_exams(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "same-image.jpg"
            image.write_bytes(b"test-image")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-a", "patient-a")
            store.create_exam("exam-b", "patient-b")
            store.register_media("exam-a", source_path=image)
            with self.assertRaises(ExamBindingError) as raised:
                store.register_media("exam-b", source_path=image)
            self.assertEqual(raised.exception.code, "SOURCE_ALREADY_BOUND")

    def test_concurrent_cross_case_bind_has_one_winner_only(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "same-image.jpg"
            image.write_bytes(b"test-image")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-a", "patient-a")
            store.create_exam("exam-b", "patient-b")
            ready = Barrier(2)

            def bind(exam_id: str) -> str:
                ready.wait()
                try:
                    store.register_media(exam_id, source_path=image)
                    return "bound"
                except ExamBindingError as exc:
                    return exc.code

            with ThreadPoolExecutor(max_workers=2) as executor:
                outcomes = list(executor.map(bind, ("exam-a", "exam-b")))
            self.assertEqual(outcomes.count("bound"), 1)
            self.assertEqual(outcomes.count("SOURCE_ALREADY_BOUND"), 1)

    def test_concurrent_media_and_ocr_bind_has_one_winner_only(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "same-source.png"
            source.write_bytes(b"test-source")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-a", "patient-a")
            store.create_exam("exam-b", "patient-b")
            ready = Barrier(2)

            def bind_media() -> str:
                ready.wait()
                try:
                    store.register_media("exam-a", source_path=source)
                    return "bound"
                except ExamBindingError as exc:
                    return exc.code

            def bind_ocr() -> str:
                ready.wait()
                try:
                    store.register_ocr_document_and_record_result(
                        "exam-b", "检查所见", source_path=source
                    )
                    return "bound"
                except ExamBindingError as exc:
                    return exc.code

            with ThreadPoolExecutor(max_workers=2) as executor:
                media_future = executor.submit(bind_media)
                ocr_future = executor.submit(bind_ocr)
                outcomes = [media_future.result(), ocr_future.result()]
            self.assertEqual(outcomes.count("bound"), 1)
            self.assertEqual(outcomes.count("SOURCE_ALREADY_BOUND"), 1)

    def test_concurrent_ocr_bind_has_one_winner_only(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "same-report.png"
            source.write_bytes(b"test-report")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-a", "patient-a")
            store.create_exam("exam-b", "patient-b")
            ready = Barrier(2)

            def bind(exam_id: str) -> str:
                ready.wait()
                try:
                    store.register_ocr_document_and_record_result(
                        exam_id, "检查所见", source_path=source
                    )
                    return "bound"
                except ExamBindingError as exc:
                    return exc.code

            with ThreadPoolExecutor(max_workers=2) as executor:
                outcomes = list(executor.map(bind, ("exam-a", "exam-b")))
            self.assertEqual(outcomes.count("bound"), 1)
            self.assertEqual(outcomes.count("SOURCE_ALREADY_BOUND"), 1)

    def test_concurrent_media_ai_and_ocr_bind_has_one_winner_only(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "same-source.jpg"
            source.write_bytes(b"test-source")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-a", "patient-a")
            store.create_exam("exam-b", "patient-b")
            ready = Barrier(2)

            def bind_media_ai() -> str:
                ready.wait()
                try:
                    store.register_media_and_record_ai_run(
                        "exam-a",
                        {"status": "NO_CLEAR_FINDING", "runtime_fingerprint": {}},
                        source_path=source,
                    )
                    return "bound"
                except ExamBindingError as exc:
                    return exc.code

            def bind_ocr() -> str:
                ready.wait()
                try:
                    store.register_ocr_document_and_record_result(
                        "exam-b", "检查所见", source_path=source
                    )
                    return "bound"
                except ExamBindingError as exc:
                    return exc.code

            with ThreadPoolExecutor(max_workers=2) as executor:
                media_future = executor.submit(bind_media_ai)
                ocr_future = executor.submit(bind_ocr)
                outcomes = [media_future.result(), ocr_future.result()]
            self.assertEqual(outcomes.count("bound"), 1)
            self.assertEqual(outcomes.count("SOURCE_ALREADY_BOUND"), 1)

    def test_ocr_bind_and_result_are_one_transaction(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root / "report.png"
            report.write_bytes(b"test-report")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-a", "patient-a")
            original_audit = store._audit

            def fail_audit(*_args, **_kwargs):
                raise RuntimeError("audit write failed")

            store._audit = fail_audit  # type: ignore[method-assign]
            with self.assertRaises(RuntimeError):
                store.register_ocr_document_and_record_result(
                    "exam-a",
                    "检查所见",
                    source_path=report,
                    metadata={"analysis_result": {"raw_text": "检查所见"}},
                )
            store._audit = original_audit  # type: ignore[method-assign]
            self.assertEqual(store.list_ocr_documents("exam-a"), [])

    def test_newer_analyzed_ocr_invalidates_old_store_confirmation(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "image.jpg"
            first_report = root / "report-1.png"
            second_report = root / "report-2.png"
            image.write_bytes(b"image-evidence")
            first_report.write_bytes(b"first-ocr-evidence")
            second_report.write_bytes(b"second-ocr-evidence")
            store = ExamStore(root / "exam.sqlite3")
            exam = store.create_exam("exam-a", "patient-a")
            media, run = store.register_media_and_record_ai_run(
                "exam-a", {"status": "POLYP_REVIEW", "findings": []}, source_path=image
            )
            first = store.register_ocr_document_and_record_result(
                "exam-a", "检查所见：未见明显息肉", source_path=first_report
            )
            confirmation = store.confirm_fusion(
                "exam-a",
                run["ai_run_id"],
                first["ocr_document_id"],
                media_source_hash=media["source_hash"],
                document_source_hash=first["source_hash"],
                exam_info_hash=exam["info_hash"],
                confirmed_by="复核医生",
            )
            store.register_ocr_document_and_record_result(
                "exam-a", "检查所见：见息肉样隆起", source_path=second_report
            )

            with self.assertRaises(ExamBindingError) as validate_error:
                store.validate_fusion_confirmation(
                    "exam-a",
                    confirmation["confirmation_id"],
                    media_id=media["media_id"],
                    ai_run_id=run["ai_run_id"],
                    ocr_document_id=first["ocr_document_id"],
                    exam_info_hash=exam["info_hash"],
                    media_source_hash=media["source_hash"],
                    document_source_hash=first["source_hash"],
                )
            self.assertEqual(validate_error.exception.code, "OCR_DOCUMENT_OUTDATED")

            with self.assertRaises(ExamBindingError) as confirm_error:
                store.confirm_fusion(
                    "exam-a",
                    run["ai_run_id"],
                    first["ocr_document_id"],
                    media_source_hash=media["source_hash"],
                    document_source_hash=first["source_hash"],
                    exam_info_hash=exam["info_hash"],
                    confirmed_by="复核医生",
                )
            self.assertEqual(confirm_error.exception.code, "OCR_DOCUMENT_OUTDATED")
            self.assertEqual(
                store.get_ocr_document(first["ocr_document_id"])["extracted_text_hash"],
                first["extracted_text_hash"],
            )
            self.assertEqual(
                store.get_fusion_confirmation(confirmation["confirmation_id"])["ocr_document_id"],
                first["ocr_document_id"],
            )

    def test_concurrent_first_review_creation_has_one_root_only(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "image.jpg"
            image.write_bytes(b"review-root-race")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-a", "patient-a")
            _media, run = store.register_media_and_record_ai_run(
                "exam-a",
                {"status": "NO_CLEAR_FINDING", "findings": []},
                source_path=image,
            )
            barrier = Barrier(2)

            def create_root(index: int):
                barrier.wait(timeout=5)
                try:
                    return store.create_review(
                        "exam-a",
                        f"医生{index}",
                        "首版复核草稿",
                        {"decision": "excluded", "note": "并发首版测试"},
                        ai_run_id=run["ai_run_id"],
                    )
                except ExamBindingError as exc:
                    return exc.code

            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(create_root, (1, 2)))

            created = [item for item in results if isinstance(item, dict)]
            rejected = [item for item in results if isinstance(item, str)]
            self.assertEqual(len(created), 1)
            self.assertEqual(rejected, ["REVIEW_PRECONDITION_REQUIRED"])
            self.assertEqual(len(store.list_reviews("exam-a", ai_run_id=run["ai_run_id"])), 1)

    def test_case_detail_keeps_old_review_away_from_current_ai_run(self) -> None:
        fixture = _CaseStoreFixture()
        service = CaseService()
        service._store = lambda: fixture  # type: ignore[method-assign]
        detail = service._case_detail(fixture.exam)
        self.assertEqual(detail["ai_analysis"]["request_id"], "stored-ai-current")
        self.assertEqual(detail["ai_analysis"]["status"], "no_clear_finding")
        self.assertIsNone(detail["review"])

    def test_case_summary_marks_current_draft_review_without_claiming_completion(self) -> None:
        fixture = _CaseStoreFixture()

        def current_review(_exam_id: str, *, ai_run_id: str | None = None):
            if ai_run_id == "ai-current":
                return [_review_fixture("review-current", ai_run_id, "draft")]
            return []

        fixture.list_reviews = current_review  # type: ignore[method-assign]
        service = CaseService()
        service._store = lambda: fixture  # type: ignore[method-assign]
        self.assertEqual(service._case_summary(fixture.exam)["status"], "review_draft")

    def test_case_summary_keeps_case_open_when_another_image_is_unsigned(self) -> None:
        fixture = _CaseStoreFixture()

        def current_review(_exam_id: str, *, ai_run_id: str | None = None):
            if ai_run_id == "ai-current":
                return [_review_fixture("review-current", ai_run_id, "signed")]
            return []

        fixture.list_reviews = current_review  # type: ignore[method-assign]
        service = CaseService()
        service._store = lambda: fixture  # type: ignore[method-assign]
        self.assertEqual(service._case_summary(fixture.exam)["status"], "review_draft")

    def test_signed_report_cannot_complete_case_with_an_unsigned_image(self) -> None:
        fixture = _CaseStoreFixture()

        def current_review(_exam_id: str, *, ai_run_id: str | None = None):
            if ai_run_id == "ai-current":
                return [_review_fixture("review-current", ai_run_id, "signed")]
            return []

        fixture.list_reviews = current_review  # type: ignore[method-assign]
        service = CaseService()
        service._store = lambda: fixture  # type: ignore[method-assign]
        verified_report = {
            "report_id": "report-current",
            "review_id": "review-current",
            "status": "signed",
        }
        with patch("backend_api.case_service._verified_bound_reports", return_value=[verified_report]):
            self.assertEqual(service._case_summary(fixture.exam)["status"], "review_draft")

    def test_case_summary_completes_when_every_image_is_signed(self) -> None:
        fixture = _CaseStoreFixture()

        def signed_reviews(_exam_id: str, *, ai_run_id: str | None = None):
            if ai_run_id in {"ai-old", "ai-current"}:
                return [_review_fixture(f"review-{ai_run_id}", ai_run_id, "signed")]
            return []

        fixture.list_reviews = signed_reviews  # type: ignore[method-assign]
        service = CaseService()
        service._store = lambda: fixture  # type: ignore[method-assign]
        self.assertEqual(service._case_summary(fixture.exam)["status"], "completed")

    def test_old_signed_report_does_not_complete_newer_ai_run(self) -> None:
        fixture = _CaseStoreFixture()
        fixture.list_reports = lambda _exam_id: [  # type: ignore[method-assign]
            {"report_id": "report-old", "review_id": "review-old", "status": "signed"}
        ]
        service = CaseService()
        service._store = lambda: fixture  # type: ignore[method-assign]
        self.assertEqual(service._case_summary(fixture.exam)["status"], "pending_review")

    def test_review_cannot_target_an_unknown_ai_run(self) -> None:
        fixture = _CaseStoreFixture()
        service = CaseService()
        service._store = lambda: fixture  # type: ignore[method-assign]
        request = DoctorReviewSaveRequest(
            decision="confirmed",
            note="复核记录",
            reviewed_by="医生甲",
            ai_run_id="ai-missing",
            conclusion="旧运行结论",
            evidence="旧运行证据",
        )
        with self.assertRaises(CaseServiceError) as raised:
            service.save_doctor_review("exam-current", request)
        self.assertEqual(raised.exception.code, "AI_RUN_MISMATCH")

    def test_historical_image_result_redacts_paths_from_visible_strings(self) -> None:
        result = legacy_bridge.normalize_image_result(
            {
                "status": "MEDIUM_PRIORITY_POLYP",
                "findings": [
                    {
                        "class_name": "polyp",
                        "label": r"C:\models\private-label.pt",
                        "reason": r"evidence from C:\cases\patient-a.jpg",
                        "evidence_models": [r"C:\models\specialist.pt"],
                        "normalized_box": {"x": 0.5, "y": 0.5, "w": 0.0, "h": 0.2},
                    },
                    {"class_name": "residue", "label": "zero-height", "normalized_box": {"x": 0.5, "y": 0.5, "w": 0.2, "h": 0.0}},
                    {"class_name": "polyp", "label": "not-finite", "normalized_box": {"x": "nan", "y": 0.5, "w": 0.2, "h": 0.2}},
                ],
                "runtime_fingerprint": {"models": {r"C:\models\main.pt": {}}},
                "disclaimer": r"details at C:\private\notice.txt",
            },
            "stored-ai-current",
            r"C:\cases\patient-a.jpg",
            "exam-current",
        )
        self.assertNotIn("C:\\", repr(result))
        self.assertIn("<local-path>", repr(result))
        self.assertTrue(all(finding["box"] is None for finding in result["findings"]))

    def test_api_error_accepts_preserved_domain_code(self) -> None:
        error = ApiError(code="EXAM_MISMATCH", message="病例不一致")
        self.assertEqual(error.code, "EXAM_MISMATCH")


if __name__ == "__main__":
    unittest.main()
