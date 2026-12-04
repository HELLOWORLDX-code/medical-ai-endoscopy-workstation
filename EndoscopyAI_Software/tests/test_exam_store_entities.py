from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from core.exam_store import ExamBindingError, ExamStore


class ExamStoreEntityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.store = ExamStore(self.root / "exam_entities.sqlite3")
        self.image_a = self.root / "exam_a.jpg"
        self.image_b = self.root / "exam_b.jpg"
        self.image_a.write_bytes(b"exam-a-image")
        self.image_b.write_bytes(b"exam-b-image")
        self.exam_a = self.store.create_exam(
            "EXAM-A", "PATIENT-A", accession_number="ACC-A", actor="tester"
        )
        self.exam_b = self.store.create_exam(
            "EXAM-B", "PATIENT-B", accession_number="ACC-B", actor="tester"
        )
        self.media_a = self.store.register_media(
            "EXAM-A", source_path=self.image_a, actor="tester"
        )
        self.run_a = self.store.record_ai_run(
            "EXAM-A",
            self.media_a["media_id"],
            {
                "image": str(self.image_a),
                "status": "POLYP_REVIEW",
                "findings": [{"label": "polyp", "confidence": 0.63}],
                "runtime_fingerprint": {"models": ["main", "specialist"]},
                "error": "",
            },
            actor="tester",
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _lesion(self) -> dict:
        return self.store.create_lesion(
            "EXAM-A",
            self.run_a["ai_run_id"],
            self.media_a["media_id"],
            "polyp_candidate",
            confidence=0.63,
            box=[12, 18, 80, 96],
            attributes={"source": "v24_ensemble"},
            actor="tester",
        )

    def test_schema_contains_complete_entity_contracts(self) -> None:
        required_columns = {
            "lesions": {
                "lesion_id",
                "exam_id",
                "media_id",
                "ai_run_id",
                "exam_info_hash",
                "media_source_hash",
                "ai_result_hash",
            },
            "reviews": {
                "review_id",
                "root_review_id",
                "previous_review_id",
                "revision",
                "reviewer",
                "conclusion",
                "evidence_json",
                "sign_status",
                "content_hash",
            },
            "reports": {
                "report_id",
                "root_report_id",
                "previous_report_id",
                "revision",
                "fusion_confirmation_id",
                "status",
                "content_hash",
                "signed_by",
                "signed_at",
            },
        }
        with closing(sqlite3.connect(self.store.database)) as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertTrue(required_columns.keys() <= tables)
            for table, expected in required_columns.items():
                columns = {
                    row[1]
                    for row in connection.execute(f"PRAGMA table_info({table})")
                }
                self.assertTrue(expected <= columns, (table, expected - columns))
            version = connection.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()[0]
        self.assertIn("working_drafts", tables)
        self.assertEqual(version, "3")

    def test_lesion_is_bound_to_exact_exam_run_media_and_hashes(self) -> None:
        lesion = self._lesion()
        self.assertEqual(lesion["exam_id"], "EXAM-A")
        self.assertEqual(lesion["media_id"], self.media_a["media_id"])
        self.assertEqual(lesion["ai_run_id"], self.run_a["ai_run_id"])
        self.assertEqual(lesion["exam_info_hash"], self.exam_a["info_hash"])
        self.assertEqual(lesion["media_source_hash"], self.media_a["source_hash"])
        self.assertEqual(lesion["ai_result_hash"], self.run_a["result_hash"])
        self.assertEqual(json.loads(lesion["box_json"]), [12, 18, 80, 96])
        self.assertEqual(
            [item["lesion_id"] for item in self.store.list_lesions("EXAM-A")],
            [lesion["lesion_id"]],
        )

        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_lesion(
                "EXAM-B",
                self.run_a["ai_run_id"],
                self.media_a["media_id"],
                "polyp_candidate",
                actor="tester",
            )
        self.assertEqual(raised.exception.code, "EXAM_MISMATCH")

    def test_changed_source_and_missing_medical_inputs_fail_closed(self) -> None:
        self.image_a.write_bytes(b"replaced-image")
        with self.assertRaises(ExamBindingError) as raised:
            self._lesion()
        self.assertEqual(raised.exception.code, "SOURCE_HASH_MISMATCH")

        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_review(
                "EXAM-A", "Dr A", "", {"basis": "image"}, actor="tester"
            )
        self.assertEqual(raised.exception.code, "REVIEW_CONCLUSION_MISSING")

        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_report("EXAM-A", {}, actor="tester")
        self.assertEqual(raised.exception.code, "REPORT_CONTENT_MISSING")

    def test_batch_media_and_ai_run_are_written_or_rolled_back_together(self) -> None:
        result = {
            "image": str(self.image_b),
            "status": "NO_CLEAR_FINDING",
            "runtime_fingerprint": {"models": ["ensemble"]},
            "error": "",
        }
        media, ai_run = self.store.register_media_and_record_ai_run(
            "EXAM-A", result, source_path=self.image_b, actor="tester"
        )
        self.assertEqual(media["exam_id"], "EXAM-A")
        self.assertEqual(ai_run["media_id"], media["media_id"])
        self.assertEqual((self.store.count("media"), self.store.count("ai_runs")), (2, 2))

        with (
            patch.object(self.store, "_audit", side_effect=RuntimeError("audit failure")),
            self.assertRaises(RuntimeError),
        ):
            self.store.register_media_and_record_ai_run(
                "EXAM-A", result, source_path=self.image_b, actor="tester"
            )
        self.assertEqual((self.store.count("media"), self.store.count("ai_runs")), (2, 2))

    def test_reviews_are_append_only_linear_revisions(self) -> None:
        lesion = self._lesion()
        first = self.store.create_review(
            "EXAM-A",
            "Dr A",
            "Needs physician review",
            {"lesion_id": lesion["lesion_id"], "basis": "annotated image"},
            lesion_id=lesion["lesion_id"],
            sign_status="draft",
            actor="tester",
        )
        second = self.store.create_review_revision(
            first["review_id"],
            "Dr B",
            "Reviewed with source image",
            {"basis": ["annotated image", "model result"]},
            sign_status="signed",
            actor="tester",
        )

        original = self.store.get_review(first["review_id"])
        self.assertEqual(original["revision"], 1)
        self.assertEqual(original["sign_status"], "draft")
        self.assertEqual(second["revision"], 2)
        self.assertEqual(second["previous_review_id"], first["review_id"])
        self.assertEqual(second["root_review_id"], first["review_id"])
        self.assertEqual(second["sign_status"], "signed")
        self.assertTrue(second["signed_at"])
        self.assertEqual(
            [row["revision"] for row in self.store.list_reviews("EXAM-A")],
            [1, 2],
        )

        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_review_revision(
                first["review_id"],
                "Dr C",
                "Attempted branch",
                {"basis": "stale revision"},
                actor="tester",
            )
        self.assertEqual(raised.exception.code, "REVIEW_NOT_LATEST")

        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_review(
                "EXAM-B",
                "Dr C",
                "Cross-exam attempt",
                {"basis": "invalid"},
                lesion_id=lesion["lesion_id"],
                actor="tester",
            )
        self.assertEqual(raised.exception.code, "EXAM_MISMATCH")

    def test_working_draft_is_case_bound_recoverable_and_discardable(self) -> None:
        first = self.store.save_working_draft(
            "EXAM-A",
            self.run_a["ai_run_id"],
            self.media_a["media_id"],
            {
                "record_key": "case-a",
                "form": {"final_label": "待补充结论", "doctor_note": "待补充依据"},
            },
            actor="tester",
        )
        self.assertEqual(first["exam_id"], "EXAM-A")
        self.assertEqual(first["ai_run_id"], self.run_a["ai_run_id"])
        self.assertEqual(self.store.count("working_drafts"), 1)

        updated = self.store.save_working_draft(
            "EXAM-A",
            self.run_a["ai_run_id"],
            self.media_a["media_id"],
            {
                "record_key": "case-a",
                "form": {"final_label": "已更新结论", "doctor_note": "已更新依据"},
            },
            actor="tester",
        )
        self.assertEqual(updated["draft_id"], first["draft_id"])
        recovered = self.store.get_working_draft("EXAM-A", self.run_a["ai_run_id"], "tester")
        self.assertIsNotNone(recovered)
        self.assertIn("已更新结论", str(recovered["draft_json"]))

        self.assertTrue(self.store.clear_working_draft("EXAM-A", self.run_a["ai_run_id"], "tester"))
        self.assertIsNone(self.store.get_working_draft("EXAM-A", self.run_a["ai_run_id"], "tester"))
        self.assertFalse(self.store.clear_working_draft("EXAM-A", self.run_a["ai_run_id"], "tester"))

    def test_signed_reports_can_only_be_corrected_with_new_revisions(self) -> None:
        review = self.store.create_review(
            "EXAM-A",
            "Dr A",
            "No independent diagnosis",
            {"basis": "physician review"},
            ai_run_id=self.run_a["ai_run_id"],
            sign_status="signed",
            actor="tester",
        )
        draft = self.store.create_report(
            "EXAM-A",
            {
                "finding": "candidate",
                "notice": "review only",
                "review_id": review["review_id"],
            },
            review_id=review["review_id"],
            actor="tester",
        )
        signed = self.store.sign_report(
            draft["report_id"], "Dr A", review_id=review["review_id"], actor="tester"
        )
        corrected = self.store.correct_report(
            signed["report_id"],
            {
                "finding": "candidate after review",
                "notice": "review only",
                "review_id": review["review_id"],
            },
            "Dr B",
            actor="tester",
        )
        archived = self.store.archive_report(corrected["report_id"], actor="tester")

        unchanged_draft = self.store.get_report(draft["report_id"])
        unchanged_signed = self.store.get_report(signed["report_id"])
        self.assertEqual(unchanged_draft["status"], "draft")
        self.assertEqual(unchanged_draft["revision"], 1)
        self.assertEqual(unchanged_signed["status"], "signed")
        self.assertEqual(unchanged_signed["revision"], 2)
        self.assertEqual(corrected["status"], "corrected")
        self.assertEqual(corrected["revision"], 3)
        self.assertNotEqual(corrected["content_hash"], signed["content_hash"])
        self.assertEqual(archived["status"], "archived")
        self.assertEqual(archived["revision"], 4)
        self.assertEqual(archived["content_hash"], corrected["content_hash"])
        self.assertEqual(archived["signed_by"], corrected["signed_by"])
        self.assertEqual(
            [row["status"] for row in self.store.list_reports("EXAM-A")],
            ["draft", "signed", "corrected", "archived"],
        )

        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_report_revision(
                signed["report_id"],
                {"finding": "stale overwrite"},
                status="corrected",
                signer="Dr C",
                actor="tester",
            )
        self.assertEqual(raised.exception.code, "REPORT_NOT_LATEST")

        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_report_revision(
                archived["report_id"], status="signed", signer="Dr C", actor="tester"
            )
        self.assertEqual(raised.exception.code, "REPORT_TRANSITION_INVALID")

    def test_signed_review_and_report_commit_or_rollback_together(self) -> None:
        draft_review = self.store.create_review(
            "EXAM-A",
            "Dr A",
            "Draft conclusion",
            {"basis": "source image"},
            ai_run_id=self.run_a["ai_run_id"],
            actor="tester",
        )
        draft_report = self.store.create_report(
            "EXAM-A",
            {"review_id": draft_review["review_id"], "text": "draft"},
            review_id=draft_review["review_id"],
            actor="tester",
        )
        counts_before = (self.store.count("reviews"), self.store.count("reports"))
        with (
            patch.object(self.store, "_audit", side_effect=RuntimeError("audit failure")),
            self.assertRaises(RuntimeError),
        ):
            self.store.sign_review_and_report_revision(
                draft_review["review_id"],
                "Dr A",
                "Signed conclusion",
                {"basis": "source image"},
                draft_report["report_id"],
                {"text": "signed"},
                signer="Dr A",
                archive=True,
                actor="tester",
            )
        self.assertEqual(
            (self.store.count("reviews"), self.store.count("reports")), counts_before
        )

    def test_archive_failure_rolls_back_signed_review_and_report_rows(self) -> None:
        draft_review = self.store.create_review(
            "EXAM-A",
            "Dr A",
            "Draft conclusion",
            {"basis": "source image"},
            ai_run_id=self.run_a["ai_run_id"],
            actor="tester",
        )
        draft_report = self.store.create_report(
            "EXAM-A",
            {"review_id": draft_review["review_id"], "text": "draft"},
            review_id=draft_review["review_id"],
            actor="tester",
        )
        counts_before = (self.store.count("reviews"), self.store.count("reports"))
        original_audit = self.store._audit

        def fail_only_archive(*args: object, **kwargs: object) -> None:
            if len(args) > 1 and args[1] == "report.archived":
                raise RuntimeError("archive audit failure")
            original_audit(*args, **kwargs)

        with (
            patch.object(self.store, "_audit", side_effect=fail_only_archive),
            self.assertRaises(RuntimeError),
        ):
            self.store.sign_review_and_report_revision(
                draft_review["review_id"],
                "Dr A",
                "Signed conclusion",
                {"basis": "source image"},
                draft_report["report_id"],
                {"text": "signed"},
                signer="Dr A",
                archive=True,
                actor="tester",
            )
        self.assertEqual(
            (self.store.count("reviews"), self.store.count("reports")), counts_before
        )

    def test_report_status_and_signer_contracts(self) -> None:
        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_report(
                "EXAM-A", "root correction", status="corrected", actor="tester"
            )
        self.assertEqual(raised.exception.code, "REPORT_STATUS_INVALID")

        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_report(
                "EXAM-A", "signed content", status="signed", actor="tester"
            )
        self.assertEqual(raised.exception.code, "REPORT_SIGNER_MISSING")

        signed_review = self.store.create_review(
            "EXAM-A",
            "Dr A",
            "Signed clinical review",
            {"basis": "source image"},
            ai_run_id=self.run_a["ai_run_id"],
            sign_status="signed",
            actor="tester",
        )
        unsigned_draft = self.store.create_report(
            "EXAM-A",
            {"review_id": signed_review["review_id"], "text": "unsigned draft"},
            review_id=signed_review["review_id"],
            actor="tester",
        )
        with self.assertRaises(ExamBindingError) as raised:
            self.store.archive_report(unsigned_draft["report_id"], actor="tester")
        self.assertEqual(raised.exception.code, "REPORT_TRANSITION_INVALID")
        signed = self.store.create_report(
            "EXAM-A",
            {"review_id": signed_review["review_id"], "text": "signed content"},
            status="signed",
            review_id=signed_review["review_id"],
            signer="Dr A",
            actor="tester",
        )
        with self.assertRaises(ExamBindingError) as raised:
            self.store.correct_report(
                signed["report_id"],
                {"review_id": signed_review["review_id"], "text": "signed content"},
                "Dr A",
                actor="tester",
            )
        self.assertEqual(raised.exception.code, "REPORT_CORRECTION_UNCHANGED")

    def test_every_entity_write_creates_an_audit_event(self) -> None:
        before = self.store.count("audit_events")
        lesion = self._lesion()
        review = self.store.create_review(
            "EXAM-A",
            "Dr A",
            "Review conclusion",
            {"basis": "source image"},
            lesion_id=lesion["lesion_id"],
            sign_status="signed",
            actor="tester",
        )
        report = self.store.create_report(
            "EXAM-A",
            {"review_id": review["review_id"]},
            review_id=review["review_id"],
            actor="tester",
        )
        signed = self.store.sign_report(
            report["report_id"], "Dr A", review_id=review["review_id"], actor="tester"
        )
        self.store.correct_report(
            signed["report_id"],
            {"review_id": review["review_id"], "correction": "documented"},
            "Dr B",
            actor="tester",
        )
        self.assertEqual(self.store.count("audit_events") - before, 5)

        with closing(sqlite3.connect(self.store.database)) as connection:
            events = {
                row[0]
                for row in connection.execute(
                    """
                    SELECT event_type FROM audit_events
                    WHERE entity_type IN ('lesion', 'review', 'report')
                    """
                )
            }
        self.assertTrue(
            {
                "lesion.created",
                "review.created",
                "report.created",
                "report.signed",
                "report.corrected",
            }
            <= events
        )


if __name__ == "__main__":
    unittest.main()
