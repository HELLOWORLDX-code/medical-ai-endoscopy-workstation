from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from core.exam_store import ExamBindingError, ExamStore, sha256_file


class ExamContextTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.store = ExamStore(self.root / "exam_context.sqlite3")
        self.image_a = self.root / "patient_a.jpg"
        self.report_a = self.root / "patient_a_report.pdf"
        self.report_b = self.root / "patient_b_report.pdf"
        self.image_a.write_bytes(b"patient-a-endoscopy-image")
        self.report_a.write_bytes(b"patient-a-ocr-report")
        self.report_b.write_bytes(b"patient-b-ocr-report")
        self.exam_a = self.store.create_exam("EXAM-A", "PATIENT-A", actor="tester")
        self.exam_b = self.store.create_exam("EXAM-B", "PATIENT-B", actor="tester")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _image_run_for_a(self) -> tuple[dict, dict]:
        media = self.store.register_media(
            "EXAM-A", source_path=self.image_a, actor="tester"
        )
        run = self.store.record_ai_run(
            "EXAM-A",
            media["media_id"],
            {"image": str(self.image_a), "status": "NO_FINDING", "error": ""},
            actor="tester",
        )
        return media, run

    def test_schema_has_exam_level_entities_and_audit_fields(self) -> None:
        with closing(sqlite3.connect(self.store.database)) as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertTrue(
                {"exams", "media", "ocr_documents", "ai_runs", "audit_events"}.issubset(
                    tables
                )
            )
            exam_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(exams)")
            }
            self.assertTrue(
                {"info_hash", "created_at", "updated_at", "created_by", "updated_by"}.issubset(
                    exam_columns
                )
            )
        self.assertEqual(self.store.count("exams"), 2)
        self.assertEqual(self.store.count("audit_events"), 2)

    def test_patient_a_image_and_patient_b_report_are_blocked(self) -> None:
        media, run = self._image_run_for_a()
        report_b = self.store.register_ocr_document(
            "EXAM-B", source_path=self.report_b, actor="tester"
        )

        with self.assertRaises(ExamBindingError) as raised:
            self.store.confirm_fusion(
                "EXAM-A",
                run["ai_run_id"],
                report_b["ocr_document_id"],
                media_source_hash=media["source_hash"],
                document_source_hash=report_b["source_hash"],
                exam_info_hash=self.exam_a["info_hash"],
                confirmed_by="tester",
            )

        self.assertEqual(raised.exception.code, "EXAM_MISMATCH")
        self.assertIn("不同患者", str(raised.exception))
        self.assertEqual(self.store.count("fusion_confirmations"), 0)

    def test_only_same_exam_sources_can_create_confirmation(self) -> None:
        media, run = self._image_run_for_a()
        report_a = self.store.register_ocr_document(
            "EXAM-A", source_path=self.report_a, actor="tester"
        )
        report_a = self.store.update_ocr_result(
            report_a["ocr_document_id"],
            "检查所见：未见明显异常。",
            actor="tester",
        )

        confirmation = self.store.confirm_fusion(
            "EXAM-A",
            run["ai_run_id"],
            report_a["ocr_document_id"],
            media_source_hash=media["source_hash"],
            document_source_hash=report_a["source_hash"],
            exam_info_hash=self.exam_a["info_hash"],
            confirmed_by="tester",
            confirmation={"ui_action": "explicit-bind-button"},
        )

        self.assertEqual(confirmation["exam_id"], "EXAM-A")
        self.assertEqual(confirmation["media_source_hash"], sha256_file(self.image_a))
        self.assertEqual(confirmation["document_source_hash"], sha256_file(self.report_a))
        self.assertEqual(
            json.loads(confirmation["confirmation_json"])["ui_action"],
            "explicit-bind-button",
        )
        self.assertEqual(self.store.count("fusion_confirmations"), 1)

    def test_unbound_hash_and_exam_info_mismatches_fail_closed(self) -> None:
        media, run = self._image_run_for_a()
        report = self.store.register_ocr_document(
            "EXAM-A", source_path=self.report_a, actor="tester"
        )

        cases = (
            ("", report["ocr_document_id"], media["source_hash"], report["source_hash"], self.exam_a["info_hash"], "IMAGE_UNBOUND"),
            (run["ai_run_id"], report["ocr_document_id"], "0" * 64, report["source_hash"], self.exam_a["info_hash"], "SOURCE_HASH_MISMATCH"),
            (run["ai_run_id"], report["ocr_document_id"], media["source_hash"], report["source_hash"], "f" * 64, "EXAM_INFO_MISMATCH"),
        )
        for ai_run_id, document_id, media_hash, document_hash, info_hash, code in cases:
            with self.subTest(code=code):
                with self.assertRaises(ExamBindingError) as raised:
                    self.store.confirm_fusion(
                        "EXAM-A",
                        ai_run_id,
                        document_id,
                        media_source_hash=media_hash,
                        document_source_hash=document_hash,
                        exam_info_hash=info_hash,
                        confirmed_by="tester",
                    )
                self.assertEqual(raised.exception.code, code)
        self.assertEqual(self.store.count("fusion_confirmations"), 0)

    def test_changed_report_file_is_blocked_by_source_hash(self) -> None:
        media, run = self._image_run_for_a()
        report = self.store.register_ocr_document(
            "EXAM-A", source_path=self.report_a, actor="tester"
        )
        self.report_a.write_bytes(b"report-was-replaced-after-binding")

        with self.assertRaises(ExamBindingError) as raised:
            self.store.confirm_fusion(
                "EXAM-A",
                run["ai_run_id"],
                report["ocr_document_id"],
                media_source_hash=media["source_hash"],
                document_source_hash=report["source_hash"],
                exam_info_hash=self.exam_a["info_hash"],
                confirmed_by="tester",
            )

        self.assertEqual(raised.exception.code, "SOURCE_HASH_MISMATCH")
        self.assertIn("内容在绑定后发生变化", str(raised.exception))

    def test_formal_report_with_ocr_requires_the_exact_confirmation(self) -> None:
        media, run = self._image_run_for_a()
        report = self.store.register_ocr_document(
            "EXAM-A", source_path=self.report_a, actor="tester"
        )
        report = self.store.update_ocr_result(
            report["ocr_document_id"], "检查所见：胃窦黏膜轻度充血。", actor="tester"
        )
        review = self.store.create_review(
            "EXAM-A",
            "Dr A",
            "已完成医生复核",
            {"basis": "source image"},
            ai_run_id=run["ai_run_id"],
            sign_status="signed",
            actor="tester",
        )
        content = {
            "review_id": review["review_id"],
            "media_id": media["media_id"],
            "ai_run_id": run["ai_run_id"],
            "ocr_document_id": report["ocr_document_id"],
            "exam_info_hash": self.exam_a["info_hash"],
            "source_hash": media["source_hash"],
            "ocr_source_hash": report["source_hash"],
            "text": "含 OCR 字段的医生复核草稿",
        }
        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_report(
                "EXAM-A", content, review_id=review["review_id"], actor="tester"
            )
        self.assertEqual(raised.exception.code, "CONFIRMATION_MISSING")

        missing_document_reference = dict(content)
        missing_document_reference.pop("ocr_document_id")
        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_report(
                "EXAM-A",
                missing_document_reference,
                review_id=review["review_id"],
                actor="tester",
            )
        self.assertEqual(raised.exception.code, "OCR_DOCUMENT_REFERENCE_MISSING")

        nested_ocr_evidence = dict(content)
        nested_ocr_evidence.pop("ocr_document_id")
        nested_ocr_evidence.pop("ocr_source_hash")
        nested_ocr_evidence["evidence"] = {
            "document_hash": report["source_hash"],
            "extracted_text": "不得绕过 OCR 报告资料绑定。",
            "ocr_payload": {"ocr_text": "嵌套 OCR 字段同样必须绑定资料。"},
        }
        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_report(
                "EXAM-A",
                nested_ocr_evidence,
                review_id=review["review_id"],
                actor="tester",
            )
        self.assertEqual(raised.exception.code, "OCR_DOCUMENT_REFERENCE_MISSING")

        confirmation = self.store.confirm_fusion(
            "EXAM-A",
            run["ai_run_id"],
            report["ocr_document_id"],
            media_source_hash=media["source_hash"],
            document_source_hash=report["source_hash"],
            exam_info_hash=self.exam_a["info_hash"],
            confirmed_by="tester",
        )
        created = self.store.create_report(
            "EXAM-A",
            content,
            review_id=review["review_id"],
            fusion_confirmation_id=confirmation["confirmation_id"],
            actor="tester",
        )
        self.assertEqual(
            created["fusion_confirmation_id"], confirmation["confirmation_id"]
        )

        changed_content = {**content, "ocr_source_hash": "0" * 64}
        with self.assertRaises(ExamBindingError) as raised:
            self.store.create_report_revision(
                created["report_id"],
                changed_content,
                status="draft",
                fusion_confirmation_id=confirmation["confirmation_id"],
                actor="tester",
            )
        self.assertEqual(raised.exception.code, "FUSION_CONFIRMATION_HASH_MISMATCH")


if __name__ == "__main__":
    unittest.main()
