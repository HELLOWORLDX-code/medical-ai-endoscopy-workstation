from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt  # noqa: E402
from PyQt5.QtWidgets import QApplication, QLabel, QScrollArea  # noqa: E402

from ui.batch_analysis_page import BatchAnalysisPage  # noqa: E402
from ui.fonts import default_app_font, ensure_chinese_fonts_loaded  # noqa: E402
from ui.main_window import APP_STYLE  # noqa: E402
from ui.model_status_page import ModelStatusPage  # noqa: E402
from ui.ocr_report_page import OcrReportPage  # noqa: E402


class AuxiliaryPageLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        ensure_chinese_fonts_loaded()
        cls.app.setFont(default_app_font())
        cls.app.setStyleSheet(APP_STYLE)

    def test_batch_page_has_real_empty_state_at_minimum_size(self) -> None:
        page = BatchAnalysisPage()
        page.resize(980, 640)
        page.show()
        self.app.processEvents()

        self.assertTrue(page.stats_panel.isHidden())
        self.assertGreaterEqual(page.choose_button.height(), 44)
        self.assertGreater(page.progress_bar.height(), 0)

        output = Path("outputs") / "layout_tests" / "batch_980x640.png"
        output.parent.mkdir(parents=True, exist_ok=True)
        self.assertTrue(page.grab().save(str(output)))
        page.close()

    def test_batch_page_requires_an_active_exam_before_import(self) -> None:
        page = BatchAnalysisPage()
        try:
            self.assertFalse(page.choose_button.isEnabled())
            self.assertFalse(page.start_button.isEnabled())
            self.assertIn("先", page.context_label.text())

            page.set_exam_context({"exam_id": "exam-001", "info_hash": "hash-001"})

            self.assertTrue(page.choose_button.isEnabled())
            self.assertIn("exam-001", page.context_label.text())
            page.folder = "C:/temporary/batch"
            page._update_import_availability()
            self.assertTrue(page.start_button.isEnabled())

            page.set_exam_context({"exam_id": "exam-002", "info_hash": "hash-002"})
            self.assertEqual(page.folder, "")
            self.assertFalse(page.start_button.isEnabled())
        finally:
            page.close()

    def test_system_limitations_are_not_squeezed_into_vertical_text(self) -> None:
        page = ModelStatusPage()
        page.resize(980, 640)
        page.show()
        self.app.processEvents()

        limitation = next(
            label
            for label in page.findChildren(QLabel)
            if label.text().startswith("当前主要支持")
        )
        self.assertGreater(limitation.width(), 400)
        self.assertFalse(page.diagnostics_content.isVisible())
        self.assertGreaterEqual(page.diagnostics_toggle.height(), 28)

        output = Path("outputs") / "layout_tests" / "system_980x640.png"
        output.parent.mkdir(parents=True, exist_ok=True)
        self.assertTrue(page.grab().save(str(output)))
        page.close()

    def test_system_page_does_not_overflow_horizontally_in_compact_view(self) -> None:
        page = ModelStatusPage()
        page.resize(500, 440)
        page.show()
        self.app.processEvents()
        scroll = page.findChild(QScrollArea, "modelStatusScroll")
        self.assertIsNotNone(scroll)
        self.assertEqual(scroll.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        self.assertFalse(page.diagnostics_content.isVisible())
        self.assertLessEqual(page.diagnostics_toggle.width(), scroll.viewport().width())
        page.close()

    def test_ocr_button_is_disabled_when_runtime_check_fails(self) -> None:
        unavailable = {
            "ok": False,
            "code": "OCR_DEPENDENCY_MISSING",
            "message": "OCR依赖不完整。",
        }
        with patch("ui.ocr_report_page.ocr_runtime_status", return_value=unavailable):
            page = OcrReportPage()
        page.source = "report.png"
        page._apply_ocr_runtime_status()

        self.assertFalse(page.ocr_button.isEnabled())
        self.assertIn("暂不可用", page.ocr_runtime_label.text())
        self.assertTrue(page.reanalyze_button.isEnabled())
        page.close()

    def test_ocr_page_uses_vertical_scroll_at_minimum_size(self) -> None:
        unavailable = {
            "ok": False,
            "code": "OCR_DEPENDENCY_MISSING",
            "message": "OCR依赖不完整。",
        }
        with patch("ui.ocr_report_page.ocr_runtime_status", return_value=unavailable):
            page = OcrReportPage()
        page.resize(752, 560)
        page.show()
        self.app.processEvents()

        scroll = page.findChild(QScrollArea, "ocrPageScroll")
        self.assertIsNotNone(scroll)
        self.assertGreater(scroll.widget().height(), scroll.viewport().height())
        self.assertEqual(scroll.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
        self.assertGreaterEqual(page.choose_button.height(), 44)
        page.close()

    def test_ocr_can_be_started_as_a_standalone_workflow(self) -> None:
        unavailable = {
            "ok": False,
            "code": "OCR_DEPENDENCY_MISSING",
            "message": "OCR依赖不完整。",
        }
        with patch("ui.ocr_report_page.ocr_runtime_status", return_value=unavailable):
            page = OcrReportPage(store=None, auto_self_test=False)
        try:
            self.assertTrue(page.binding_panel.isHidden())
            self.assertIn("可单独识别", page.context_label.text())
            self.assertTrue(page.reanalyze_button.isEnabled())
            with tempfile.TemporaryDirectory() as temp:
                report = Path(temp) / "report.jpg"
                report.write_bytes(b"standalone-report")
                with patch(
                    "ui.ocr_report_page.QFileDialog.getOpenFileName",
                    return_value=(str(report), "图片 (*.jpg)"),
                ):
                    page.choose_source()
                self.assertEqual(page.source, str(report))
                self.assertFalse(page.has_report_binding)
                self.assertIn("单独 OCR", page.path_label.text())
            expected = {"fields": {}, "json_path": "", "report_suggestion": []}
            page.raw_text.setPlainText("检查所见：胃窦黏膜充血。诊断意见：慢性胃炎。")
            with (
                patch("ui.ocr_report_page.reanalyze_text", return_value=expected),
                patch.object(page, "_display") as display,
            ):
                page.reanalyze()
            self.assertIs(page.last_result, expected)
            display.assert_called_once_with(expected)
        finally:
            page.close()

    def test_standalone_ocr_ready_state_uploads_then_starts_without_exam_binding(self) -> None:
        ready = {"ok": True, "message": "OCR组件已就绪。"}
        with patch("ui.ocr_report_page.ocr_runtime_status", return_value=ready):
            page = OcrReportPage(store=None, auto_self_test=False)
        try:
            page._ocr_self_test_passed = True
            with tempfile.TemporaryDirectory() as temp:
                report = Path(temp) / "standalone-report.jpg"
                report.write_bytes(b"standalone-report")
                with patch(
                    "ui.ocr_report_page.QFileDialog.getOpenFileName",
                    return_value=(str(report), "图片 (*.jpg)"),
                ):
                    page.choose_source()
                with patch("ui.ocr_report_page.OcrThread") as worker:
                    page.start_ocr()
                worker.assert_called_once_with(str(report), page)
                worker.return_value.start.assert_called_once()
                self.assertFalse(page.has_report_binding)
        finally:
            page.close()


if __name__ == "__main__":
    unittest.main()
