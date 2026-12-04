from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton  # noqa: E402

from core.safety_guard import DISCLAIMER  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.image_analysis_page import ImageAnalysisPage  # noqa: E402
from ui.report_archive_page import ReportArchivePage  # noqa: E402


class PrimaryNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self) -> None:
        with (
            patch.object(MainWindow, "_warn_missing_models"),
            patch(
                "ui.ocr_report_page.ocr_runtime_status",
                return_value={"ok": False, "message": "导航测试不启动真实OCR"},
            ),
        ):
            self.window = MainWindow()
        self.window.resize(980, 640)
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.review_page._set_dirty(False)
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_business_navigation_has_three_large_entries_and_a_separate_ai_service(self) -> None:
        self.assertEqual(
            [button.text() for button in self.window.nav_buttons],
            ["待复核", "新建 / 导入检查", "报告归档"],
        )
        self.assertEqual(len(self.window.nav_buttons), 3)
        for button in self.window.nav_buttons:
            self.assertGreaterEqual(button.height(), 54)
            self.assertGreaterEqual(button.fontMetrics().height(), 16)

        admin_actions = [action.text() for action in self.window.admin_menu.actions()]
        self.assertEqual(
            admin_actions,
            ["系统与模型检查", "安装与快捷方式", "V25 脱敏演示资料"],
        )
        self.assertNotIn("系统检查", [button.text() for button in self.window.nav_buttons])
        self.assertEqual(self.window.remote_service_button.text(), "AI 服务（可选）")
        self.assertGreaterEqual(self.window.remote_service_button.height(), 40)
        self.window.remote_service_button.click()
        self.app.processEvents()
        self.assertEqual(self.window.stack.currentIndex(), self.window.PAGE_REMOTE_ASSISTANT)
        remote_page = self.window.remote_assistant_page
        remote_page.provider.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(remote_page.base_url.text(), "")
        self.assertEqual(remote_page.model.text(), "")
        remote_page.provider.setCurrentIndex(0)
        self.app.processEvents()
        self.assertEqual(remote_page.base_url.text(), "https://api.deepseek.com")
        for offset, action in enumerate(self.window.admin_menu.actions()):
            action.trigger()
            self.app.processEvents()
            self.assertEqual(self.window.stack.currentIndex(), self.window.PAGE_SYSTEM_STATUS + offset)

    def test_existing_analysis_pages_are_grouped_without_duplication(self) -> None:
        workspace = self.window.exam_workspace
        self.assertIs(workspace.tabs.widget(0), self.window.image_page)
        self.assertIs(workspace.tabs.widget(1), self.window.batch_page)
        self.assertIs(workspace.tabs.widget(2), self.window.ocr_page)
        self.assertEqual(self.window.stack.indexOf(self.window.image_page), -1)
        self.assertEqual(self.window.stack.indexOf(self.window.batch_page), -1)
        self.assertEqual(self.window.stack.indexOf(self.window.ocr_page), -1)
        self.assertEqual(workspace.tabs.count(), 3)

    def test_send_to_review_targets_primary_review_page(self) -> None:
        result = {"image": "test.jpg", "status": "NO_CLEAR_FINDING"}
        with patch.object(self.window.review_page, "set_current_result") as receive:
            self.window._send_result_to_review(result)
        receive.assert_called_once_with(result)
        self.assertEqual(self.window.stack.currentIndex(), self.window.PAGE_REVIEW)
        self.assertTrue(self.window.nav_buttons[self.window.PAGE_REVIEW].isChecked())

    def test_ocr_context_requires_matching_fusion_confirmation(self) -> None:
        result = {"image": "test.jpg", "status": "NO_CLEAR_FINDING"}
        self.window.active_exam = {
            "exam_id": "exam-001",
            "patient_id": "patient-001",
            "info_hash": "info-hash",
        }
        self.window._latest_image_binding = {
            "exam_id": "exam-001",
            "exam_info_hash": "info-hash",
            "media_id": "media-001",
            "ai_run_id": "run-001",
            "source_hash": "source-hash",
            "result": dict(result),
        }
        ocr = self.window.ocr_page
        ocr.exam_id = "exam-001"
        ocr.exam_info_hash = "info-hash"
        ocr.ocr_document_id = "ocr-001"
        ocr.ocr_source_hash = "ocr-source-hash"
        ocr.last_result = {"ocr_success": True}
        ocr.image_binding = {
            "exam_id": "exam-001",
            "media_id": "media-001",
            "ai_run_id": "run-001",
            "exam_info_hash": "info-hash",
        }
        ocr.fusion_confirmation = {}

        with patch.object(self.window.review_page, "set_current_result", return_value=True) as receive:
            self.window._send_result_to_review(result)
        self.assertEqual(receive.call_args.kwargs["ocr_context"], {})

        ocr.fusion_confirmation = {"confirmation_id": "confirm-001"}
        with patch.object(self.window.review_page, "set_current_result", return_value=True) as receive:
            self.window._send_result_to_review(result)
        self.assertEqual(
            receive.call_args.kwargs["ocr_context"]["fusion_confirmation_id"],
            "confirm-001",
        )

        ocr.image_binding["exam_info_hash"] = "different-info-hash"
        with patch.object(self.window.review_page, "set_current_result", return_value=True) as receive:
            self.window._send_result_to_review(result)
        self.assertEqual(receive.call_args.kwargs["ocr_context"], {})

    def test_bound_ocr_material_advances_workspace_to_import_step(self) -> None:
        self.window.active_exam = {
            "exam_id": "exam-001",
            "patient_id": "patient-001",
            "info_hash": "info-hash",
        }
        self.window.exam_workspace.set_exam_context(self.window.active_exam)
        ocr = self.window.ocr_page
        ocr.exam_id = "exam-001"
        ocr.exam_info_hash = "info-hash"
        ocr.ocr_document_id = "ocr-001"
        ocr.ocr_source_hash = "ocr-source-hash"

        self.window._mark_ocr_material_completed()

        self.assertEqual(self.window.exam_workspace._progress_step, 1)

    def test_quality_rejected_result_cannot_enter_review_or_exam_store(self) -> None:
        rejected = {
            "image": "report.jpg",
            "status": "QUALITY_INSUFFICIENT",
            "model_execution": {"attempted": False, "models": []},
            "report_path": "technical-report.html",
        }
        self.window.image_page.last_result = rejected
        self.window.image_page._enable_result_actions(True)
        self.assertFalse(self.window.image_page.review_button.isEnabled())

        with (
            patch.object(self.window.exam_store, "register_media") as register_media,
            patch.object(self.window.ocr_page, "reject_image_candidate") as reject,
        ):
            self.window._stage_image_result(rejected)

        register_media.assert_not_called()
        reject.assert_called_once()
        self.assertEqual(self.window._latest_image_binding, {})

        with (
            patch.object(self.window.review_page, "set_current_result") as receive,
            patch.object(QMessageBox, "warning") as warning,
        ):
            self.window._send_result_to_review(rejected)
        receive.assert_not_called()
        warning.assert_called_once()

        with patch.object(QMessageBox, "warning"):
            self.assertFalse(self.window.review_page.set_current_result(rejected))

    def test_switching_exam_clears_prior_image_result_and_review_action(self) -> None:
        page = ImageAnalysisPage()
        try:
            page.set_exam_context({"exam_id": "exam-a", "patient_id": "patient-a"})
            page.image_path = "exam-a.jpg"
            page.last_result = {
                "status": "NO_CLEAR_FINDING",
                "run_dir": "outputs/exam-a",
                "report_path": "outputs/exam-a/report.html",
            }
            page.result_exam_id = "exam-a"
            page.candidate_count_label.setText("3")
            page._enable_result_actions(True)

            page.set_exam_context({"exam_id": "exam-b", "patient_id": "patient-b"})

            self.assertEqual(page.image_path, "")
            self.assertEqual(page.last_result, {})
            self.assertEqual(page.result_exam_id, "")
            self.assertEqual(page.candidate_count_label.text(), "--")
            self.assertFalse(page.review_button.isEnabled())
            self.assertFalse(page.open_report_button.isEnabled())
        finally:
            page.close()

    def test_current_exam_metadata_controls_are_visible(self) -> None:
        self.assertEqual(self.window.exam_type_combo.count(), 4)
        self.assertTrue(self.window.exam_date_edit.text())
        self.assertIn("机构/科室", self.window.institution_edit.placeholderText())

    def test_existing_exam_restores_nested_and_legacy_institution_fields(self) -> None:
        base = {
            "exam_type": "upper_gi_endoscopy",
            "exam_time": "2026-07-14",
        }
        self.window._restore_exam_metadata(
            {**base, "exam_info_json": '{"details": {"institution": "消化内科"}}'}
        )
        self.assertEqual(self.window.institution_edit.text(), "消化内科")

        self.window._restore_exam_metadata(
            {**base, "exam_info_json": '{"institution": "内镜中心", "details": {}}'}
        )
        self.assertEqual(self.window.institution_edit.text(), "内镜中心")

    def test_dirty_review_guard_blocks_primary_and_admin_navigation(self) -> None:
        self.window.navigate(self.window.PAGE_REVIEW)
        self.window.review_page.current = {"record_key": "dirty-record"}
        self.window.review_page._set_dirty(True)

        with patch.object(
            self.window.review_page,
            "_confirm_unsaved_changes",
            return_value=False,
        ) as confirm:
            self.window.navigate(self.window.PAGE_EXAM_WORKSPACE)
            self.window.navigate(self.window.PAGE_SYSTEM_STATUS)

        self.assertEqual(confirm.call_count, 2)
        self.assertEqual(self.window.stack.currentIndex(), self.window.PAGE_REVIEW)
        self.assertTrue(self.window.review_page.is_dirty)

    def test_admin_pages_are_hidden_from_business_nav_and_v25_is_disclosed(self) -> None:
        self.assertEqual(self.window.stack.count(), 7)
        hidden_v25_buttons = [
            button
            for button in self.window.review_page.findChildren(QPushButton)
            if "内置复核报告" in button.text()
        ]
        self.assertEqual(len(hidden_v25_buttons), 2)
        self.assertTrue(all(button.isHidden() for button in hidden_v25_buttons))
        self.assertEqual(self.window.review_page.rows, [])
        self.assertNotIn("内置复核报告", self.window.review_page.source_label.text())

        self.window.navigate(self.window.PAGE_V25_DEMO)
        self.app.processEvents()
        labels = [label.text() for label in self.window.v25_demo_page.findChildren(QLabel)]
        combined = "\n".join(labels)
        self.assertIn("V25 脱敏演示资料", combined)
        self.assertIn("不参与新图片推理", combined)
        self.assertIn(DISCLAIMER, labels)
        self.assertFalse(any(button.isChecked() for button in self.window.nav_buttons))

    def test_report_archive_hides_unregistered_local_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            unregistered = root / "reports" / "debug-output.html"
            unregistered.parent.mkdir(parents=True)
            unregistered.write_text("<html>debug output</html>", encoding="utf-8")

            with patch.object(ReportArchivePage, "archive_root", return_value=root):
                page = ReportArchivePage()
            try:
                self.assertEqual(page.table.rowCount(), 0)
                self.assertTrue(page.empty_label.isVisible())
                self.assertNotIn("debug-output.html", [path.name for path in page._records])
            finally:
                page.close()

    def test_minimum_window_layout_remains_operable(self) -> None:
        self.window.navigate(self.window.PAGE_EXAM_WORKSPACE)
        self.app.processEvents()
        self.assertEqual(self.window.size().width(), 980)
        self.assertEqual(self.window.size().height(), 640)
        self.assertGreaterEqual(self.window.admin_button.height(), 50)
        self.assertGreater(self.window.exam_workspace.tabs.width(), 600)
        self.assertGreaterEqual(self.window.exam_workspace.tabs.tabBar().height(), 46)

        output_root = Path("outputs") / "layout_tests"
        output_root.mkdir(parents=True, exist_ok=True)
        page_names = ("review", "workspace", "archive", "remote_ai", "system", "setup", "v25_demo")
        for index, name in enumerate(page_names):
            self.window.navigate(index)
            self.app.processEvents()
            self.assertTrue(
                self.window.grab().save(str(output_root / f"primary_{name}_980x640.png"))
            )

    def test_compact_high_dpi_logical_view_keeps_navigation_reachable(self) -> None:
        self.window.navigate(self.window.PAGE_EXAM_WORKSPACE)
        self.window.resize(720, 440)
        self.app.processEvents()
        tab_bar = self.window.exam_workspace.tabs.tabBar()
        self.assertLessEqual(self.window.size().width(), 720)
        self.assertLessEqual(self.window.size().height(), 440)
        self.assertEqual(tab_bar.count(), 3)
        self.assertFalse(tab_bar.expanding())
        self.assertLessEqual(tab_bar.tabRect(2).right(), tab_bar.width())
        self.assertGreaterEqual(self.window.admin_button.height(), 50)
        self.assertGreater(self.window.sidebar_scroll.verticalScrollBar().maximum(), 0)
        self.window.sidebar_scroll.ensureWidgetVisible(self.window.admin_button)
        self.app.processEvents()
        admin_top = self.window.admin_button.mapTo(
            self.window.sidebar_scroll.viewport(), self.window.admin_button.rect().topLeft()
        ).y()
        self.assertGreaterEqual(admin_top, 0)
        self.assertLess(admin_top, self.window.sidebar_scroll.viewport().height())

    def test_compact_workspace_does_not_crop_import_actions_horizontally(self) -> None:
        self.window.navigate(self.window.PAGE_EXAM_WORKSPACE)
        self.window.resize(720, 440)
        self.app.processEvents()

        for page in (self.window.image_page, self.window.ocr_page):
            if page is self.window.ocr_page:
                self.window.exam_workspace.show_ocr_report()
            else:
                self.window.exam_workspace.show_single_image()
            self.app.processEvents()
            scroll = next(
                item
                for item in page.findChildren(QScrollArea)
                if item.widgetResizable()
            )
            self.assertEqual(scroll.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
            for button in (page.choose_button, page.start_button if page is self.window.image_page else page.ocr_button):
                origin = button.mapTo(scroll.viewport(), button.rect().topLeft())
                self.assertGreaterEqual(origin.x(), 0)
                self.assertLessEqual(origin.x() + button.width(), scroll.viewport().width())
            if page is self.window.image_page:
                for button in (
                    page.open_report_button,
                    page.export_button,
                    page.review_button,
                    page.open_folder_button,
                ):
                    self.assertFalse(button.isHidden())
                    origin = button.mapTo(scroll.viewport(), button.rect().topLeft())
                    self.assertGreaterEqual(origin.x(), 0)
                    self.assertLessEqual(origin.x() + button.width(), scroll.viewport().width())

if __name__ == "__main__":
    unittest.main()
