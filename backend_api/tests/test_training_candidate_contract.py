from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend_api.case_service import CaseService
from backend_api.schemas import TrainingCandidateExportRequest, TrainingCandidateQcRequest
from EndoscopyAI_Software.core.exam_store import ExamBindingError, ExamStore


class TrainingCandidateContractTests(unittest.TestCase):
    def _store(self, root: Path) -> ExamStore:
        store = ExamStore(root / "exam.sqlite3")
        store.create_video_exam("EXAM-TRAIN-001", "PATIENT-001", "a" * 64)
        store.record_video_ai_run(
            "EXAM-TRAIN-001",
            "a" * 64,
            "video-session-training-0123456789",
            {
                "request_id": "request-training",
                "exam_id": "EXAM-TRAIN-001",
                "video_session_id": "video-session-training-0123456789",
                "source_fingerprint": "a" * 64,
                "analysis_state": "completed",
                "frames": [],
                "segments": [],
            },
        )
        return store

    def _candidate(self, store: ExamStore, *, decision: str = "confirmed") -> dict[str, object]:
        store.create_video_keyframe_review(
            "EXAM-TRAIN-001",
            video_ai_run_id=str(store.list_video_ai_runs("EXAM-TRAIN-001")[-1]["video_ai_run_id"]),
            video_session_id="video-session-training-0123456789",
            video_source_hash="a" * 64,
            keyframe_id="keyframe_0123456789abcdef",
            frame_index=42,
            timestamp_ms=1680,
            thumbnail_hash="b" * 64,
            label="suspected_polyp",
            decision=decision,
            note="医生复核后加入受控训练候选。",
            reviewer="医生甲",
            training_candidate=True,
        )
        candidates = store.list_training_candidates(exam_id="EXAM-TRAIN-001")
        self.assertEqual(len(candidates), 1)
        return candidates[0]

    def test_training_candidate_is_created_atomically_with_keyframe_review(self) -> None:
        with TemporaryDirectory() as directory:
            store = self._store(Path(directory))
            original_audit = store._audit
            calls = 0

            def fail_second_audit(*args, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise RuntimeError("candidate audit failed")
                return original_audit(*args, **kwargs)

            store._audit = fail_second_audit  # type: ignore[method-assign]
            with self.assertRaises(RuntimeError):
                self._candidate(store)
            self.assertEqual(store.list_video_keyframe_reviews("EXAM-TRAIN-001"), [])
            self.assertEqual(store.list_training_candidates(exam_id="EXAM-TRAIN-001"), [])

    def test_pending_doctor_decision_cannot_pass_qc(self) -> None:
        with TemporaryDirectory() as directory:
            store = self._store(Path(directory))
            candidate = self._candidate(store, decision="pending")
            with self.assertRaises(ExamBindingError) as raised:
                store.review_training_candidate(
                    str(candidate["candidate_id"]),
                    qc_status="approved",
                    qc_note="拟批准",
                    qc_by="质控医生",
                    dataset_version="dataset-v1",
                )
            self.assertEqual(raised.exception.code, "TRAINING_DOCTOR_DECISION_PENDING")

    def test_completed_qc_is_immutable_and_export_is_deidentified_metadata_only(self) -> None:
        with TemporaryDirectory() as directory:
            store = self._store(Path(directory))
            candidate = self._candidate(store)
            approved = store.review_training_candidate(
                str(candidate["candidate_id"]),
                qc_status="approved",
                qc_note="标签、时间点与医生结论一致。",
                qc_by="质控医生",
                dataset_version="dataset-v1",
            )
            self.assertEqual(approved["qc_status"], "approved")
            with self.assertRaises(ExamBindingError) as raised:
                store.review_training_candidate(
                    str(candidate["candidate_id"]),
                    qc_status="rejected",
                    qc_note="尝试覆盖",
                    qc_by="另一医生",
                )
            self.assertEqual(raised.exception.code, "TRAINING_QC_ALREADY_COMPLETED")

            exported = store.create_training_candidate_export("dataset-v1", actor="质控医生")
            manifest = exported["manifest"]
            self.assertEqual(manifest["candidate_count"], 1)
            self.assertFalse(manifest["media_included"])
            serialized = json.dumps(manifest, ensure_ascii=False)
            self.assertNotIn("PATIENT-001", serialized)
            self.assertNotIn("EXAM-TRAIN-001", serialized)
            self.assertNotIn("source_path", serialized)

    def test_case_service_returns_downloadable_manifest_without_model_action(self) -> None:
        with TemporaryDirectory() as directory:
            store = self._store(Path(directory))
            candidate = self._candidate(store)
            service = CaseService()
            service._store = lambda: store  # type: ignore[method-assign]
            reviewed = service.review_training_candidate(
                str(candidate["candidate_id"]),
                TrainingCandidateQcRequest(
                    qc_status="approved",
                    qc_note="独立质控通过。",
                    qc_by="质控医生",
                    dataset_version="dataset-v2",
                ),
            )
            self.assertEqual(reviewed["qc_status"], "approved")
            response = service.export_training_candidates(
                TrainingCandidateExportRequest(dataset_version="dataset-v2", exported_by="质控医生")
            )
            self.assertEqual(response["candidate_count"], 1)
            self.assertEqual(len(response["content_sha256"]), 64)
            self.assertIn("不会自动训练", response["notice"])

    def test_image_review_candidate_requires_doctor_decision_and_is_idempotent(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "image.jpg"
            image.write_bytes(b"deidentified-image-evidence")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("EXAM-IMAGE-001", "PATIENT-IMAGE-001")
            _media, run = store.register_media_and_record_ai_run(
                "EXAM-IMAGE-001",
                {"status": "POLYP_REVIEW", "findings": []},
                source_path=image,
            )
            pending = store.create_review(
                "EXAM-IMAGE-001",
                "医生甲",
                "仍需复核",
                {"decision": "pending", "note": "当前判断尚未完成。"},
                doctor_clinical={"doctor_result": "uncertain"},
                ai_run_id=run["ai_run_id"],
            )
            with self.assertRaises(ExamBindingError) as pending_error:
                store.create_image_review_training_candidate(
                    "EXAM-IMAGE-001",
                    pending["review_id"],
                    actor="医生甲",
                )
            self.assertEqual(pending_error.exception.code, "REVIEW_DECISION_REQUIRED")

            reviewed = store.create_review_revision(
                pending["review_id"],
                "医生甲",
                "医生确认该提示需要纳入后续质控。",
                {"decision": "confirmed", "note": "已核对原始影像。"},
                doctor_clinical={"doctor_result": "true_polyp"},
            )
            first = store.create_image_review_training_candidate(
                "EXAM-IMAGE-001",
                reviewed["review_id"],
                actor="医生甲",
            )
            second = store.create_image_review_training_candidate(
                "EXAM-IMAGE-001",
                reviewed["review_id"],
                actor="医生甲",
            )
            self.assertEqual(first["candidate_id"], second["candidate_id"])
            self.assertEqual(first["source_type"], "image_review")
            self.assertEqual(first["doctor_decision"], "confirmed")
            self.assertEqual(first["label"], "true_polyp")

    def test_image_review_and_candidate_roll_back_together_when_audit_fails(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "image.jpg"
            image.write_bytes(b"deidentified-image-evidence")
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("EXAM-IMAGE-002", "PATIENT-IMAGE-002")
            _media, run = store.register_media_and_record_ai_run(
                "EXAM-IMAGE-002",
                {"status": "POLYP_REVIEW", "findings": []},
                source_path=image,
            )
            original_audit = store._audit
            calls = 0

            def fail_candidate_audit(*args, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise RuntimeError("candidate audit failed")
                return original_audit(*args, **kwargs)

            store._audit = fail_candidate_audit  # type: ignore[method-assign]
            with self.assertRaises(RuntimeError):
                store.create_review(
                    "EXAM-IMAGE-002",
                    "医生甲",
                    "医生确认该提示需要纳入后续质控。",
                    {"decision": "confirmed", "note": "已核对原始影像。"},
                    doctor_clinical={"doctor_result": "true_polyp"},
                    ai_run_id=run["ai_run_id"],
                    training_candidate=True,
                )
            self.assertEqual(store.list_reviews("EXAM-IMAGE-002"), [])
            self.assertEqual(store.list_training_candidates(exam_id="EXAM-IMAGE-002"), [])


if __name__ == "__main__":
    unittest.main()
