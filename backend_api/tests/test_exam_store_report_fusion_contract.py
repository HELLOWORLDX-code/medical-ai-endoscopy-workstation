"""Direct regression tests for the real ExamStore report-fusion boundary."""

from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[2]
LEGACY_ROOT = ROOT / "EndoscopyAI_Software"
if str(LEGACY_ROOT) not in sys.path:
    sys.path.insert(0, str(LEGACY_ROOT))

from core.exam_store import ExamBindingError, ExamStore  # noqa: E402


class ExamStoreReportFusionContractTests(unittest.TestCase):
    def _bound_store(self, root: Path):
        image = root / "image.jpg"
        report = root / "report.png"
        image.write_bytes(b"image-source")
        report.write_bytes(b"report-source")
        store = ExamStore(root / "exam.sqlite3")
        exam = store.create_exam("exam-001", "patient-001")
        media = store.register_media("exam-001", source_path=image)
        run = store.record_ai_run("exam-001", media["media_id"], {"status": "NO_CLEAR_FINDING"})
        document = store.register_ocr_document_and_record_result(
            "exam-001",
            "检查所见：未见明显异常。",
            source_path=report,
            metadata={"analysis_result": {"fields": {"diagnosis": "未见明显异常"}}},
        )
        confirmation = store.confirm_fusion(
            "exam-001",
            run["ai_run_id"],
            document["ocr_document_id"],
            media_source_hash=media["source_hash"],
            document_source_hash=document["source_hash"],
            exam_info_hash=exam["info_hash"],
            confirmed_by="复核医生",
            confirmation={"ocr_extracted_text_hash": document["extracted_text_hash"]},
        )
        content = {
            "summary": "医生复核报告草稿",
            "media_id": media["media_id"],
            "ai_run_id": run["ai_run_id"],
            "exam_info_hash": exam["info_hash"],
            "source_hash": media["source_hash"],
            "ocr_document_id": document["ocr_document_id"],
            "ocr_source_hash": document["source_hash"],
            "ocr_extracted_text_hash": document["extracted_text_hash"],
            "fusion_confirmation_id": confirmation["confirmation_id"],
        }
        return store, confirmation, content

    def test_real_store_accepts_exact_fusion_and_rejects_content_mismatch(self) -> None:
        with TemporaryDirectory() as temporary:
            store, confirmation, content = self._bound_store(Path(temporary))
            saved = store.create_report(
                "exam-001",
                content,
                fusion_confirmation_id=confirmation["confirmation_id"],
                actor="contract-test",
            )
            self.assertEqual(saved["fusion_confirmation_id"], confirmation["confirmation_id"])

            wrong_confirmation = {**content, "fusion_confirmation_id": "fusion-wrong"}
            with self.assertRaises(ExamBindingError) as confirmation_error:
                store.create_report(
                    "exam-001",
                    wrong_confirmation,
                    fusion_confirmation_id=confirmation["confirmation_id"],
                    actor="contract-test",
                )
            self.assertEqual(confirmation_error.exception.code, "FUSION_CONFIRMATION_MISMATCH")

            stale_ocr = {**content, "ocr_extracted_text_hash": "0" * 64}
            with self.assertRaises(ExamBindingError) as ocr_error:
                store.create_report(
                    "exam-001",
                    stale_ocr,
                    fusion_confirmation_id=confirmation["confirmation_id"],
                    actor="contract-test",
                )
            self.assertEqual(ocr_error.exception.code, "OCR_RESULT_CHANGED")

    def test_real_store_accepts_non_ocr_report_without_fusion_keys(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ExamStore(root / "exam.sqlite3")
            store.create_exam("exam-plain", "patient-plain")
            saved = store.create_report(
                "exam-plain",
                {"summary": "仅包含医生复核文字，不含 OCR 证据。"},
                actor="contract-test",
            )
            self.assertEqual(saved["fusion_confirmation_id"], "")


if __name__ == "__main__":
    unittest.main()
