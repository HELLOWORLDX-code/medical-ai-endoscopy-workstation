from __future__ import annotations

import csv
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import (  # noqa: E402
    QApplication,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.review_manager import (  # noqa: E402
    REVIEW_FIELDS,
    load_csv_rows,
    save_review,
)
from ui.review_page import ReviewPage  # noqa: E402


class ReviewWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def _new_page(self, root: Path) -> ReviewPage:
        package = root / "missing_review_package"
        paths = {
            "root": package,
            "html": package / "report.html",
            "csv": package / "report.csv",
            "summary": package / "summary.json",
        }
        with patch("ui.review_page.v25_paths", return_value=paths):
            return ReviewPage()

    @staticmethod
    def _source_rows() -> list[dict[str, str]]:
        return [
            {
                "image": "exam_frame_001.jpg",
                "status": "POLYP_REVIEW",
                "primary_class": "polyp",
                "model_trigger_score": "0.31",
                "model_trigger_score_available": "true",
                "score_scope": "polyp",
                "score_verified": "true",
                "patient_id": "P-001",
                "exam_id": "E-2026-07",
                "reviewer": "D-08",
            },
            {
                "image": "exam_frame_002.jpg",
                "status": "HIGH_PRIORITY_POLYP",
                "primary_class": "polyp",
                "model_trigger_score": "0.82",
                "model_trigger_score_available": "true",
                "score_scope": "polyp",
                "score_verified": "true",
            },
        ]

    def test_legacy_generic_max_conf_is_not_reused_as_clinical_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            page = self._new_page(Path(temp))
            try:
                legacy = page._normalize(
                    {
                        "image": "legacy.jpg",
                        "status": "POLYP_REVIEW",
                        "max_conf": "0.99",
                        "display_confidence": "0.99",
                    }
                )
                self.assertEqual(legacy["primary_class"], "polyp")
                self.assertEqual(legacy["model_trigger_score"], "")
                self.assertEqual(legacy["confidence_available"], "false")

                residue = page._normalize(
                    {
                        "image": "residue.jpg",
                        "status": "RESIDUE_HIGH",
                        "polyp_model_trigger_score": "0.99",
                        "residue_model_trigger_score": "0.37",
                        "score_scope": "residue",
                        "score_verified": "true",
                    }
                )
                self.assertEqual(residue["primary_class"], "residue")
                self.assertEqual(residue["model_trigger_score"], "0.370000")
                self.assertEqual(residue["confidence_available"], "true")

                mismatched = page._normalize(
                    {
                        "image": "mismatched.jpg",
                        "status": "POLYP_REVIEW",
                        "primary_class": "residue",
                        "model_trigger_score": "0.99",
                    }
                )
                self.assertEqual(mismatched["model_trigger_score"], "")
                self.assertEqual(mismatched["confidence_available"], "false")

                wrong_scope = page._normalize(
                    {
                        "image": "wrong-scope.jpg",
                        "status": "POLYP_REVIEW",
                        "primary_class": "polyp",
                        "model_trigger_score": "0.62",
                        "score_scope": "residue",
                        "score_verified": "true",
                    }
                )
                self.assertEqual(wrong_scope["model_trigger_score"], "")
                self.assertEqual(wrong_scope["confidence_available"], "false")
            finally:
                page.close()
                page.deleteLater()
                self.app.processEvents()

    def _populate(self, page: ReviewPage) -> None:
        page.rows = [page._normalize(row) for row in self._source_rows()]
        page.apply_filter(guard=False)

    def test_legacy_csv_gains_stable_key_and_keeps_revision_chain(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first_image = root / "first" / "frame.jpg"
            first_image.parent.mkdir()
            first_image.write_bytes(b"same-image-content")
            image_hash = hashlib.sha256(first_image.read_bytes()).hexdigest()
            destination = root / "doctor_review.csv"
            legacy_fields = [field for field in REVIEW_FIELDS if field != "record_key"]
            legacy = {field: "" for field in legacy_fields}
            legacy.update(
                {
                    "image": str(first_image),
                    "status": "POLYP_REVIEW",
                    "doctor_result": "uncertain",
                    "use_for_training": "no",
                    "review_id": "legacy-review-id",
                    "image_sha256": image_hash,
                    "revision": "1",
                    "conflict_flag": "no",
                }
            )
            with destination.open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.DictWriter(stream, fieldnames=legacy_fields)
                writer.writeheader()
                writer.writerow(legacy)

            moved_image = root / "moved" / "renamed-frame.jpg"
            moved_image.parent.mkdir()
            moved_image.write_bytes(first_image.read_bytes())
            save_review(
                {
                    "image": str(moved_image),
                    "status": "POLYP_REVIEW",
                    "doctor_result": "uncertain",
                    "use_for_training": "no",
                },
                destination,
            )

            rows = load_csv_rows(destination)
            self.assertEqual(len(rows), 2)
            self.assertTrue(rows[0]["record_key"].startswith("image:"))
            self.assertEqual(rows[0]["record_key"], rows[1]["record_key"])
            self.assertEqual(rows[1]["revision"], "2")
            self.assertEqual(rows[1]["supersedes_review_id"], "legacy-review-id")

    def test_empty_state_dirty_guard_and_save_next_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            page = self._new_page(root)
            try:
                self.assertEqual(page.result_combo.currentData(), "")
                self.assertNotEqual(page.result_combo.currentText(), "确认息肉候选")
                self.assertTrue(all(not widget.isEnabled() for widget in page._form_widgets))
                self.assertFalse(page.save_button.isEnabled())
                self.assertFalse(page.save_next_button.isEnabled())

                self._populate(page)
                page.table.selectRow(0)
                self.app.processEvents()
                first_key = page.current["record_key"]
                self.assertEqual(page.result_combo.currentData(), "")
                page.patient_id.setText("P-001")
                page.exam_id.setText("E-2026-07")
                page.reviewer.setText("D-08")
                page.result_combo.setCurrentIndex(page.result_combo.findData("uncertain"))
                page.note.setPlainText("相邻帧复核")
                self.assertTrue(page.is_dirty)
                self.assertEqual(page.table.item(0, 1).text(), "低优先级")
                self.assertEqual(page.table.item(0, 3).text(), "有未保存修改")

                with patch.object(page, "_confirm_unsaved_changes", return_value=False):
                    page.table.selectRow(1)
                self.assertEqual(page.current["record_key"], first_key)
                self.assertEqual(page.table.selectionModel().selectedRows()[0].row(), 0)

                review_csv = root / "doctor_review.csv"

                def save_to_test_path(record):
                    return save_review(record, review_csv)

                with (
                    patch("ui.review_page.save_review", side_effect=save_to_test_path),
                    patch.object(QMessageBox, "information") as success_dialog,
                ):
                    self.assertTrue(page.save_current(advance=True))
                    success_dialog.assert_not_called()

                self.assertEqual(page.table.item(0, 1).text(), "低优先级")
                self.assertEqual(page.table.item(0, 3).text(), "已保存")
                self.assertEqual(page.table.selectionModel().selectedRows()[0].row(), 1)
                self.assertEqual(page.patient_id.text(), "P-001")
                self.assertEqual(page.exam_id.text(), "E-2026-07")
                self.assertEqual(page.reviewer.text(), "D-08")
                self.assertIn("上一条已保存", page.page_status.text())
                self.assertFalse(page.is_dirty)

                current_key = page.current["record_key"]
                page.note.setPlainText("第二条修改")
                self.assertTrue(page.is_dirty)
                with patch.object(page, "_confirm_unsaved_changes", return_value=False):
                    page.filter_combo.setCurrentIndex(
                        page.filter_combo.findData("POLYP_REVIEW")
                    )
                self.assertEqual(page.filter_combo.currentIndex(), 0)
                self.assertEqual(page.current["record_key"], current_key)
                self.assertEqual(page.table.selectionModel().selectedRows()[0].row(), 1)
            finally:
                page._set_dirty(False)
                page.close()
                page.deleteLater()
                self.app.processEvents()

    def test_save_buttons_require_complete_bound_review_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            page = self._new_page(Path(temp))
            try:
                self._populate(page)
                page.table.selectRow(0)
                self.app.processEvents()

                with patch.object(page, "_binding_keys_present", return_value=True):
                    page.reviewer.setText("D-08")
                    page.result_combo.setCurrentIndex(0)
                    page._update_save_actions()
                    self.assertFalse(page.save_button.isEnabled())
                    self.assertFalse(page.save_next_button.isEnabled())

                    page.result_combo.setCurrentIndex(page.result_combo.findData("uncertain"))
                    page.reviewer.clear()
                    page._update_save_actions()
                    self.assertFalse(page.save_button.isEnabled())
                    self.assertFalse(page.save_next_button.isEnabled())

                    page.reviewer.setText("D-08")
                    page._update_save_actions()
                    self.assertTrue(page.save_button.isEnabled())
                    self.assertTrue(page.save_next_button.isEnabled())

                with patch.object(page, "_binding_keys_present", return_value=False):
                    page._update_save_actions()
                    self.assertFalse(page.save_button.isEnabled())
                    self.assertFalse(page.save_next_button.isEnabled())
            finally:
                page._set_dirty(False)
                page.close()
                page.deleteLater()
                self.app.processEvents()

    def test_cancelled_page_leave_and_window_close_keep_dirty_form(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root_widget = QWidget()
            layout = QVBoxLayout(root_widget)
            stack = QStackedWidget()
            page = self._new_page(Path(temp))
            other_page = QWidget()
            stack.addWidget(page)
            stack.addWidget(other_page)
            layout.addWidget(stack)
            root_widget.show()
            stack.setCurrentWidget(page)
            self.app.processEvents()
            try:
                page.set_current_result(self._source_rows()[0])
                page.note.setPlainText("不能静默丢失")
                self.assertTrue(page.is_dirty)

                with patch.object(page, "_confirm_unsaved_changes", return_value=False):
                    stack.setCurrentWidget(other_page)
                    self.app.processEvents()
                self.assertIs(stack.currentWidget(), page)
                self.assertEqual(page.note.toPlainText(), "不能静默丢失")
                self.assertTrue(page.is_dirty)

                with patch.object(page, "_confirm_unsaved_changes", return_value=False):
                    root_widget.close()
                    self.app.processEvents()
                self.assertTrue(root_widget.isVisible())
                self.assertTrue(page.is_dirty)
            finally:
                page._set_dirty(False)
                if page._guard_window is not None:
                    page._guard_window.removeEventFilter(page)
                    page._guard_window = None
                page._stack = None
                root_widget.close()
                root_widget.deleteLater()
                self.app.processEvents()

    def test_review_guard_integrates_with_main_window_navigation(self) -> None:
        from ui.main_window import MainWindow

        with (
            patch.object(MainWindow, "_warn_missing_models"),
            patch(
                "ui.ocr_report_page.ocr_runtime_status",
                return_value={"ok": False, "message": "导航保护测试不启动真实OCR"},
            ),
        ):
            window = MainWindow()
        window.show()
        self.app.processEvents()
        try:
            for index in range(window.stack.count()):
                window.navigate(index)
                self.app.processEvents()
                self.assertEqual(window.stack.currentIndex(), index)
            self.assertFalse(window.review_page.is_dirty)
        finally:
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
