from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from core.data_protection import DataProtectionError, PROTECTED_PREFIX, WindowsUserDataProtector
from core.exam_store import ExamStore


EXPECTED_PROTECTED_COLUMNS = {
    "exams": ("exam_id", ("patient_id", "accession_number", "exam_time", "exam_info_json", "created_by", "updated_by")),
    "media": ("media_id", ("source_path", "metadata_json", "created_by", "updated_by")),
    "ocr_documents": ("ocr_document_id", ("source_path", "metadata_json", "created_by", "updated_by")),
    "ai_runs": ("ai_run_id", ("result_json", "created_by", "updated_by")),
    "fusion_confirmations": ("confirmation_id", ("confirmation_json", "confirmed_by")),
    "lesions": ("lesion_id", ("label", "box_json", "attributes_json", "created_by")),
    "reviews": ("review_id", ("reviewer", "conclusion", "evidence_json", "created_by")),
    "video_keyframe_reviews": ("keyframe_review_id", ("label", "decision", "note", "reviewer", "created_by")),
    "training_candidates": ("candidate_id", ("label", "doctor_decision", "qc_note", "qc_by", "created_by", "updated_by")),
    "training_candidate_exports": ("export_id", ("manifest_json", "created_by")),
    "reports": ("report_id", ("content_json", "signed_by", "created_by")),
    "audit_events": ("audit_id", ("details_json", "created_by")),
    "working_drafts": ("draft_id", ("actor", "draft_json")),
    "external_ai_drafts": ("draft_id", ("output_text", "created_by")),
    "external_ai_adoptions": ("adoption_id", ("created_by",)),
}


@unittest.skipUnless(os.name == "nt", "Windows DPAPI acceptance runs only on Windows.")
class WindowsDataProtectionTests(unittest.TestCase):
    @staticmethod
    def _install_legacy_video_review_table(database: Path) -> None:
        ExamStore(database)
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("DROP TRIGGER protect_video_keyframe_reviews_insert")
            connection.execute("DROP TRIGGER protect_video_keyframe_reviews_update")
            connection.execute("DROP TABLE video_keyframe_reviews")
            connection.execute(
                """CREATE TABLE video_keyframe_reviews (
                    keyframe_review_id TEXT PRIMARY KEY,
                    exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
                    video_source_hash TEXT NOT NULL,
                    keyframe_id TEXT NOT NULL,
                    frame_index INTEGER NOT NULL CHECK(frame_index >= 0),
                    timestamp_ms INTEGER NOT NULL CHECK(timestamp_ms >= 0),
                    thumbnail_hash TEXT NOT NULL,
                    label TEXT NOT NULL CHECK(label IN ('suspected_polyp', 'residue', 'normal', 'other')),
                    decision TEXT NOT NULL CHECK(decision IN ('confirmed', 'excluded', 'needs_review')),
                    note TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    training_candidate INTEGER NOT NULL DEFAULT 0 CHECK(training_candidate IN (0, 1)),
                    content_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    created_by TEXT NOT NULL
                )"""
            )
            connection.execute(
                "CREATE INDEX idx_video_keyframe_reviews_exam "
                "ON video_keyframe_reviews(exam_id, created_at)"
            )

    def test_dpapi_round_trip_is_user_bound_and_randomized(self) -> None:
        protector = WindowsUserDataProtector(required=True)
        first = protector.protect_text("患者敏感资料")
        second = protector.protect_text("患者敏感资料")
        self.assertTrue(first.startswith(PROTECTED_PREFIX))
        self.assertNotEqual(first, second)
        self.assertEqual(protector.unprotect_text(first), "患者敏感资料")

    def test_exam_identity_is_encrypted_at_rest_but_transparently_readable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "exam.sqlite3"
            store = ExamStore(database)
            created = store.create_exam(
                "exam-001",
                "patient-secret-001",
                accession_number="accession-secret-001",
                exam_type="电子结肠镜",
                exam_time="2026-07-18 10:30",
                exam_info={"姓名": "脱敏测试患者", "主诉": "腹部不适"},
                actor="测试医生",
            )
            self.assertEqual(created["patient_id"], "patient-secret-001")
            self.assertIn("脱敏测试患者", created["exam_info_json"])

            with closing(sqlite3.connect(database)) as connection:
                raw = connection.execute(
                    "SELECT patient_id, accession_number, exam_time, exam_info_json, created_by FROM exams"
                ).fetchone()
                protection_mode = connection.execute(
                    "SELECT value FROM schema_meta WHERE key = 'data_protection'"
                ).fetchone()[0]
            self.assertEqual(protection_mode, "windows_user_dpapi_v1")
            self.assertTrue(all(str(value).startswith(PROTECTED_PREFIX) for value in raw))
            self.assertNotIn("patient-secret-001", "|".join(map(str, raw)))

    def test_every_protected_table_has_insert_and_update_guards(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "guarded.sqlite3"
            ExamStore(database)
            with closing(sqlite3.connect(database)) as connection:
                triggers = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'protect_%'"
                    )
                }
            self.assertEqual(ExamStore._PROTECTED_COLUMNS, EXPECTED_PROTECTED_COLUMNS)
            expected = {
                f"protect_{table}_{operation}"
                for table in EXPECTED_PROTECTED_COLUMNS
                for operation in ("insert", "update")
            }
            self.assertEqual(triggers, expected)

    def test_plaintext_legacy_row_is_migrated_in_one_store_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "legacy.sqlite3"
            ExamStore(database)
            with closing(sqlite3.connect(database)) as connection, connection:
                connection.execute("DROP TRIGGER protect_exams_insert")
                connection.execute("DROP TRIGGER protect_exams_update")
                connection.execute(
                    """
                    INSERT INTO exams(
                        exam_id, patient_id, accession_number, exam_type, exam_time,
                        exam_info_json, info_hash, status, created_at, updated_at,
                        created_by, updated_by
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
                    """,
                    (
                        "legacy-exam",
                        "legacy-patient",
                        "legacy-accession",
                        "电子胃镜",
                        "2026-01-01",
                        '{"patient_id":"legacy-patient"}',
                        "a" * 64,
                        "2026-01-01T00:00:00+00:00",
                        "2026-01-01T00:00:00+00:00",
                        "legacy-doctor",
                        "legacy-doctor",
                    ),
                )

            reopened = ExamStore(database)
            self.assertEqual(reopened.get_exam("legacy-exam")["patient_id"], "legacy-patient")
            with closing(sqlite3.connect(database)) as connection:
                raw = connection.execute(
                    "SELECT patient_id, accession_number, exam_info_json FROM exams WHERE exam_id = 'legacy-exam'"
                ).fetchone()
            self.assertTrue(all(str(value).startswith(PROTECTED_PREFIX) for value in raw))

    def test_clinical_labels_boxes_video_training_and_draft_actor_are_encrypted(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "clinical-fields.sqlite3"
            store = ExamStore(database)
            timestamp = "2026-07-18T00:00:00+00:00"
            with closing(store._connect()) as connection, connection:
                connection.execute(
                    "INSERT INTO exams VALUES(?, ?, '', '', '', '{}', ?, 'active', ?, ?, ?, ?)",
                    ("exam-1", "patient-secret", "a" * 64, timestamp, timestamp, "doctor-secret", "doctor-secret"),
                )
                connection.execute(
                    "INSERT INTO media VALUES(?, ?, 'image', ?, ?, ?, '{}', ?, ?, ?, ?)",
                    ("media-1", "exam-1", "C:/secret/image.jpg", "b" * 64, "a" * 64, timestamp, timestamp, "doctor-secret", "doctor-secret"),
                )
                connection.execute(
                    "INSERT INTO ai_runs VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?, ?, ?)",
                    ("run-1", "exam-1", "media-1", "b" * 64, "a" * 64, "c" * 64, "d" * 64, '{"finding":"secret"}', timestamp, timestamp, "doctor-secret", "doctor-secret"),
                )
                connection.execute(
                    "INSERT INTO lesions VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("lesion-1", "exam-1", "media-1", "run-1", "suspected-polyp", 0.8, '{"x":1}', '{"note":"secret"}', "a" * 64, "b" * 64, "d" * 64, timestamp, "doctor-secret"),
                )
                connection.execute(
                    "INSERT INTO video_keyframe_reviews VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("video-review-1", "exam-1", "e" * 64, "frame-secret", 8, 1200, "f" * 64, "suspected_polyp", "confirmed", "video-note-secret", "doctor-secret", 1, "1" * 64, timestamp, "doctor-secret"),
                )
                connection.execute(
                    "INSERT INTO training_candidates VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("candidate-1", "exam-1", "video_keyframe", "video-review-1", "e" * 64, "f" * 64, "suspected_polyp", "confirmed", "pending", "", "", "", "", "2" * 64, timestamp, "doctor-secret", timestamp, "doctor-secret"),
                )
                connection.execute(
                    """INSERT INTO working_drafts(
                        draft_id, exam_id, media_id, ai_run_id, actor, actor_hash,
                        draft_json, draft_hash, created_at, updated_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    ("draft-1", "exam-1", "media-1", "run-1", "doctor-secret", store._actor_lookup_hash("doctor-secret"), '{"draft":"secret"}', "3" * 64, timestamp, timestamp),
                )

            protected = {
                "lesions": ("label", "box_json", "attributes_json", "created_by"),
                "video_keyframe_reviews": ("label", "decision", "note", "reviewer", "created_by"),
                "training_candidates": ("label", "doctor_decision", "created_by", "updated_by"),
                "working_drafts": ("actor", "draft_json"),
            }
            with closing(sqlite3.connect(database)) as raw_connection:
                for table, columns in protected.items():
                    selected = ", ".join(columns)
                    row = raw_connection.execute(f"SELECT {selected} FROM {table}").fetchone()
                    self.assertTrue(all(str(value).startswith(PROTECTED_PREFIX) for value in row), table)

    def test_legacy_video_review_constraints_are_upgraded_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "legacy-video.sqlite3"
            self._install_legacy_video_review_table(database)

            ExamStore(database)

            with closing(sqlite3.connect(database)) as connection:
                table_sql = connection.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'table' "
                    "AND name = 'video_keyframe_reviews'"
                ).fetchone()[0]
                leftover = connection.execute(
                    "SELECT COUNT(*) FROM sqlite_master "
                    "WHERE name = 'video_keyframe_reviews_before_dpapi'"
                ).fetchone()[0]
            self.assertNotIn("CHECK(label IN", table_sql)
            self.assertNotIn("CHECK(decision IN", table_sql)
            self.assertEqual(leftover, 0)

    def test_failed_legacy_video_review_upgrade_rolls_back_all_ddl(self) -> None:
        class FailingExamStore(ExamStore):
            def _execute_schema_migration_statement(
                self,
                connection: sqlite3.Connection,
                statement: str,
            ) -> None:
                if statement.lstrip().startswith("INSERT INTO video_keyframe_reviews"):
                    raise sqlite3.OperationalError("injected migration failure")
                super()._execute_schema_migration_statement(connection, statement)

        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "failed-video.sqlite3"
            self._install_legacy_video_review_table(database)

            with self.assertRaisesRegex(sqlite3.OperationalError, "injected migration failure"):
                FailingExamStore(database)

            with closing(sqlite3.connect(database)) as connection:
                tables = {
                    row[0]: row[1]
                    for row in connection.execute(
                        "SELECT name, sql FROM sqlite_master "
                        "WHERE type = 'table' AND name LIKE 'video_keyframe_reviews%'"
                    )
                }
                indexes = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'index'"
                    )
                }
            self.assertEqual(set(tables), {"video_keyframe_reviews"})
            self.assertIn("CHECK(label IN", tables["video_keyframe_reviews"])
            self.assertIn("CHECK(decision IN", tables["video_keyframe_reviews"])
            self.assertIn("idx_video_keyframe_reviews_exam", indexes)

    def test_damaged_ciphertext_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "tampered.sqlite3"
            store = ExamStore(database)
            store.create_exam("exam-001", "patient-secret")
            with closing(sqlite3.connect(database)) as connection, connection:
                connection.execute("DROP TRIGGER protect_exams_update")
                connection.execute(
                    "UPDATE exams SET patient_id = ? WHERE exam_id = ?",
                    (PROTECTED_PREFIX + "not-valid-base64!", "exam-001"),
                )
            with self.assertRaises(DataProtectionError):
                store.get_exam("exam-001")
            with self.assertRaises(DataProtectionError):
                ExamStore(database)


if __name__ == "__main__":
    unittest.main()
