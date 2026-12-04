from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QLabel, QMessageBox  # noqa: E402

from core.exam_store import ExamStore, sha256_file  # noqa: E402
from core.exam_store import hash_payload  # noqa: E402
from core.review_manager import save_review as save_legacy_review  # noqa: E402
from core.safety_guard import DISCLAIMER  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.report_archive_page import ReportArchivePage  # noqa: E402
from ui.review_page import ReviewPage  # noqa: E402


class SignedReportWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = ExamStore(self.root / "exam.sqlite3")
        self.exam_a = self.store.create_exam("EXAM-A", "PATIENT-A", actor="tester")
        self.exam_b = self.store.create_exam("EXAM-B", "PATIENT-B", actor="tester")
        self.image = self.root / "frame-a.jpg"
        self.image.write_bytes(b"trusted-endoscopy-frame-a")
        self.result = {
            "image": str(self.image),
            "annotated_image": "",
            "status": "POLYP_REVIEW",
            "presentation_status": "POLYP_REVIEW",
            "max_conf": 0.43,
            "confidence_available": True,
            "findings": [],
            "ai_suggestion": "AI自动建议不得成为医生结论或处方。",
        }
        source_hash = sha256_file(self.image)
        media = self.store.register_media(
            self.exam_a["exam_id"],
            source_path=self.image,
            source_hash=source_hash,
            exam_info_hash=self.exam_a["info_hash"],
            actor="tester",
        )
        run = self.store.record_ai_run(
            self.exam_a["exam_id"],
            media["media_id"],
            self.result,
            source_hash=source_hash,
            exam_info_hash=self.exam_a["info_hash"],
            actor="tester",
        )
        self.binding = {
            "exam_id": self.exam_a["exam_id"],
            "exam_info_hash": self.exam_a["info_hash"],
            "media_id": media["media_id"],
            "ai_run_id": run["ai_run_id"],
            "source_hash": source_hash,
            "result": dict(self.result),
        }
        self.review_csv = self.root / "doctor_review.csv"
        self.data_root_patch = patch("ui.review_page.data_root", return_value=self.root)
        self.save_patch = patch(
            "ui.review_page.save_review",
            side_effect=lambda record: save_legacy_review(record, self.review_csv),
        )
        self.data_root_patch.start()
        self.save_patch.start()

    def tearDown(self) -> None:
        self.save_patch.stop()
        self.data_root_patch.stop()
        self.temporary.cleanup()

    def _page(self) -> ReviewPage:
        missing = self.root / "missing-v25"
        paths = {
            "root": missing,
            "html": missing / "report.html",
            "csv": missing / "report.csv",
            "summary": missing / "summary.json",
        }
        with patch("ui.review_page.v25_paths", return_value=paths):
            page = ReviewPage(store=self.store)
        return page

    def _prepare_doctor_input(self, page: ReviewPage) -> None:
        self.assertTrue(
            page.set_current_result(
                self.result,
                exam_context=self.exam_a,
                image_binding=self.binding,
            )
        )
        page.result_combo.setCurrentIndex(page.result_combo.findData("true_polyp"))
        page.final_label.setText("医生复核：胃窦隆起性病变，建议结合病理")
        page.quality_issue.setText("图像清晰，可复核")
        page.reviewer.setText("阿依古丽医生")
        page.note.setPlainText("结合相邻帧复核。\n建议按临床流程评估病理取材。")
        page.lesion_site.setText("胃窦")
        page.lesion_count.setText("1")
        page.lesion_max_diameter.setText("6")
        page.lesion_description.setPlainText("局灶隆起，表面形态待病理复核")
        page.management_record.setPlainText("已记录病理取材复核建议")
        page.followup_advice.setPlainText("结合病理结果由消化科医生制定后续方案。")

    def test_cross_exam_binding_blocks_database_and_formal_report(self) -> None:
        page = self._page()
        try:
            page.set_current_result(
                self.result,
                exam_context=self.exam_b,
                image_binding=self.binding,
            )
            page.result_combo.setCurrentIndex(page.result_combo.findData("uncertain"))
            page.reviewer.setText("复核医生")
            page.note.setPlainText("跨检查绑定必须阻止保存")
            with patch.object(QMessageBox, "warning"):
                self.assertFalse(page.save_current())
            self.assertFalse(self.review_csv.is_file())
            self.assertEqual(self.store.count("reviews"), 0)
            self.assertIn("保存失败", page.page_status.text())
            with patch.object(QMessageBox, "warning"):
                self.assertFalse(page.generate_review_draft())
            self.assertEqual(self.store.count("reports"), 0)
        finally:
            page._set_dirty(False)
            page.close()

    def test_draft_is_clearly_unsigned_and_uses_only_doctor_text(self) -> None:
        page = self._page()
        try:
            self._prepare_doctor_input(page)
            self.assertTrue(page.save_current())
            self.assertEqual(self.store.count("reviews"), 1)
            self.assertTrue(page.generate_review_draft())
            self.assertTrue(page.open_report_button.isEnabled())
            reports = self.store.list_reports("EXAM-A")
            self.assertEqual([row["status"] for row in reports], ["draft"])
            self.assertEqual(reports[0]["signed_by"], "")
            content = json.loads(reports[0]["content_json"])
            html_text = Path(content["html_path"]).read_text(encoding="utf-8")
            self.assertIn("复核草稿", html_text)
            self.assertIn("不得作为归档复核记录使用", html_text)
            self.assertIn("医生复核：胃窦隆起性病变", html_text)
            self.assertIn("建议按临床流程评估病理取材", html_text)
            self.assertNotIn("AI自动建议不得成为医生结论或处方", html_text)
            self.assertIn(DISCLAIMER, html_text)
        finally:
            page._set_dirty(False)
            page.close()

    def test_same_exam_ocr_fields_enter_report_and_changed_text_is_blocked(self) -> None:
        page = self._page()
        try:
            ocr_result = {
                "ocr_success": True,
                "raw_text": "检查所见：胃窦隆起。诊断意见：胃息肉。",
                "fields": {
                    "姓名": "张三",
                    "年龄": "58岁",
                    "检查项目": "电子胃镜",
                    "检查所见": "胃窦隆起",
                    "诊断意见": "胃息肉",
                    "原始建议": "结合病理复核",
                    "病理结果": "慢性炎症",
                    "HP结果": "阴性",
                },
            }
            report_source = self.root / "report.png"
            report_source.write_bytes(b"same-exam-report")
            document = self.store.register_ocr_document(
                self.exam_a["exam_id"],
                source_path=report_source,
                source_hash=sha256_file(report_source),
                exam_info_hash=self.exam_a["info_hash"],
                actor="tester",
            )
            document = self.store.update_ocr_result(
                document["ocr_document_id"],
                ocr_result["raw_text"],
                metadata={"result_hash": hash_payload(ocr_result)},
                actor="tester",
            )
            confirmation = self.store.confirm_fusion(
                self.exam_a["exam_id"],
                self.binding["ai_run_id"],
                document["ocr_document_id"],
                media_source_hash=self.binding["source_hash"],
                document_source_hash=document["source_hash"],
                exam_info_hash=self.exam_a["info_hash"],
                confirmed_by="tester",
                confirmation={"ui_action": "test-explicit-confirmation"},
            )
            ocr_context = {
                "exam_id": self.exam_a["exam_id"],
                "exam_info_hash": self.exam_a["info_hash"],
                "ocr_document_id": document["ocr_document_id"],
                "source_hash": document["source_hash"],
                "fusion_confirmation_id": confirmation["confirmation_id"],
                "result": ocr_result,
            }
            self.assertTrue(
                page.set_current_result(
                    self.result,
                    exam_context=self.exam_a,
                    image_binding=self.binding,
                    ocr_context=ocr_context,
                )
            )
            self.assertTrue(page.patient_id.isReadOnly())
            self.assertTrue(page.exam_id.isReadOnly())
            page.result_combo.setCurrentIndex(page.result_combo.findData("true_polyp"))
            page.final_label.setText("医生复核：胃窦隆起性病变，建议结合病理")
            page.quality_issue.setText("图像清晰，可复核")
            page.reviewer.setText("阿依古丽医生")
            page.note.setPlainText("结合相邻帧复核。\n建议按临床流程评估病理取材。")
            self.assertTrue(page.save_current())
            self.assertTrue(page.generate_review_draft())
            content = json.loads(self.store.list_reports("EXAM-A")[-1]["content_json"])
            report_json = json.loads(Path(content["json_path"]).read_text(encoding="utf-8"))
            self.assertEqual(
                report_json["ocr_structured_fields"]["findings"], "胃窦隆起"
            )
            self.assertEqual(
                report_json["ocr_structured_fields"]["original_advice"],
                "结合病理复核",
            )
            self.assertEqual(
                report_json["ocr_structured_fields"]["pathology_result"],
                "慢性炎症",
            )
            self.assertEqual(content["ocr_document_id"], document["ocr_document_id"])

            stale_result = dict(ocr_result)
            stale_result["raw_text"] = "文字已被修改"
            page._trusted_ocr_context["result"] = stale_result
            with patch.object(QMessageBox, "warning"):
                self.assertFalse(page.generate_review_draft())
            self.assertIn("发生变化", page.report_status.text())

            page._trusted_ocr_context["result"] = ocr_result
            report_source.write_bytes(b"report-file-was-replaced")
            with patch.object(QMessageBox, "warning"):
                self.assertFalse(page.generate_review_draft())
            self.assertIn("原始 OCR 报告文件", page.report_status.text())
            self.assertEqual(self.store.count("reports"), 1)
        finally:
            page._set_dirty(False)
            page.close()

    def test_explicit_signing_creates_revision_audit_and_archive_rows(self) -> None:
        page = self._page()
        archive: ReportArchivePage | None = None
        try:
            self._prepare_doctor_input(page)
            self.assertTrue(page.save_current())
            self.assertTrue(page.generate_review_draft())
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                self.assertTrue(page.sign_and_archive())

            reviews = self.store.list_reviews("EXAM-A")
            reports = self.store.list_reports("EXAM-A")
            self.assertEqual([row["sign_status"] for row in reviews], ["draft", "signed"])
            self.assertEqual([row["status"] for row in reports], ["draft", "signed", "archived"])
            self.assertEqual(reports[-1]["revision"], 3)
            self.assertEqual(reports[-1]["signed_by"], "阿依古丽医生")
            self.assertEqual(reports[-1]["review_id"], reviews[-1]["review_id"])
            signed_content = json.loads(reports[-1]["content_json"])
            self.assertEqual(signed_content["review_id"], reviews[-1]["review_id"])
            signed_html = Path(signed_content["html_path"]).read_text(encoding="utf-8")
            signed_txt = Path(signed_content["txt_path"]).read_text(encoding="utf-8")
            self.assertIn("本地医生复核确认", signed_html)
            self.assertIn("阿依古丽医生", signed_html)
            self.assertIn(DISCLAIMER, signed_html)
            self.assertNotIn("技术附录（AI原始状态", signed_html)
            self.assertIn("内部追溯数据：已写入同版 JSON 记录", signed_txt)
            self.assertNotIn("AI原始状态码：", signed_txt)

            with closing(sqlite3.connect(self.store.database)) as connection:
                events = [
                    row[0]
                    for row in connection.execute(
                        "SELECT event_type FROM audit_events ORDER BY rowid"
                    )
                ]
            self.assertIn("review.created", events)
            self.assertIn("review.revised", events)
            self.assertIn("report.created", events)
            self.assertIn("report.signed", events)
            self.assertIn("report.archived", events)

            with patch.object(ReportArchivePage, "archive_root", return_value=self.root / "outputs"):
                archive = ReportArchivePage(store=self.store)
            headers = [archive.table.horizontalHeaderItem(i).text() for i in range(6)]
            self.assertEqual(
                headers,
                ["报告名称", "状态", "修订版", "检查号", "复核医生", "生成时间"],
            )
            values = [
                [archive.table.item(row, column).text() for column in range(6)]
                for row in range(archive.table.rowCount())
            ]
            self.assertEqual(values[0][1], "已本地归档")
            self.assertEqual(values[0][2], "v3")
            self.assertTrue(any(row[1] == "已本地归档" for row in values))
            self.assertTrue(any(row[2] == "v3" for row in values))
            self.assertTrue(any(row[3] == "EXAM-A" for row in values))
            self.assertTrue(any(row[4] == "阿依古丽医生" for row in values))

            Path(signed_content["html_path"]).write_text("替换后的文件", encoding="utf-8")
            archive.refresh()
            self.assertEqual(archive.table.item(0, 1).text(), "文件校验失败")
            archive.table.selectRow(0)
            self.assertFalse(archive.open_button.isEnabled())
        finally:
            if archive is not None:
                archive.close()
            page._set_dirty(False)
            page.close()

    def test_positive_result_needs_structured_lesion_record_before_local_confirmation(self) -> None:
        page = self._page()
        try:
            self.assertTrue(
                page.set_current_result(
                    self.result,
                    exam_context=self.exam_a,
                    image_binding=self.binding,
                )
            )
            page.result_combo.setCurrentIndex(page.result_combo.findData("true_polyp"))
            page.final_label.setText("医生复核：胃窦隆起性病变")
            page.quality_issue.setText("图像清晰，可复核")
            page.reviewer.setText("阿依古丽医生")
            page.note.setPlainText("结合相邻帧复核。")
            self.assertTrue(page.save_current())
            self.assertTrue(page.generate_review_draft())
            self.assertFalse(page.sign_button.isEnabled())
            with patch.object(QMessageBox, "warning"):
                self.assertFalse(page.sign_and_archive())
            self.assertIn("病灶部位", page.report_status.text())
        finally:
            page._set_dirty(False)
            page.close()

    def test_cancelled_signature_keeps_unsaved_doctor_changes(self) -> None:
        page = self._page()
        try:
            self._prepare_doctor_input(page)
            self.assertTrue(page.save_current())
            self.assertTrue(page.generate_review_draft())
            page.note.appendPlainText("签署前新增意见")
            self.assertTrue(page.is_dirty)
            with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                self.assertFalse(page.sign_and_archive())
            self.assertTrue(page.is_dirty)
            self.assertIn("签署前新增意见", page.note.toPlainText())
            self.assertEqual([r["status"] for r in self.store.list_reports("EXAM-A")], ["draft"])
        finally:
            page._set_dirty(False)
            page.close()

    def test_main_window_injects_one_store_and_hides_business_absolute_path(self) -> None:
        outputs = self.root / "outputs"
        with (
            patch("ui.main_window.data_root", return_value=self.root),
            patch.object(MainWindow, "_warn_missing_models"),
            patch.object(ReportArchivePage, "archive_root", return_value=outputs),
            patch(
                "ui.ocr_report_page.ocr_runtime_status",
                return_value={"ok": False, "message": "窗口注入测试不启动真实OCR"},
            ),
        ):
            window = MainWindow()
        try:
            self.assertIs(window.review_page.store, window.exam_store)
            self.assertIs(window.report_archive_page.store, window.exam_store)
            self.assertEqual(window.PAGE_NAMES, ["待复核", "新建 / 导入检查", "报告归档"])
            self.assertEqual(window.PAGE_REMOTE_ASSISTANT, 3)
            self.assertIs(window.stack.widget(3), window.remote_assistant_page)
            labels = [label.text() for label in window.findChildren(QLabel)]
            self.assertIn("数据保存在本机", labels)
            self.assertFalse(any(str(self.root) in label for label in labels))

            window.review_page.set_current_result(
                {"image": "unbound-frame.jpg", "status": "POLYP_REVIEW"}
            )
            window.review_page.note.setPlainText("首次启用检查前也不能丢失")
            window.patient_id_edit.setText("PATIENT-FIRST")
            window.exam_id_edit.setText("EXAM-FIRST")
            with patch.object(
                window.review_page, "_confirm_unsaved_changes", return_value=False
            ):
                window._activate_exam_context()
            self.assertEqual(window.active_exam, {})
            self.assertTrue(window.review_page.is_dirty)
        finally:
            window.review_page._set_dirty(False)
            window.close()


if __name__ == "__main__":
    unittest.main()
