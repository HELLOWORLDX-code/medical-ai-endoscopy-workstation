from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import torch  # noqa: F401
except ImportError:
    torch = None

from PyQt5.QtGui import QFont  # noqa: E402
from PyQt5.QtWidgets import QApplication, QLabel  # noqa: E402

from core.safety_guard import DISCLAIMER  # noqa: E402
from ui.fonts import ensure_chinese_fonts_loaded  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402


class GuiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        ensure_chinese_fonts_loaded()

    def test_chinese_text_is_rendered_in_screenshot(self) -> None:
        label = QLabel("新疆消化内镜AI工作站")
        label.setFont(QFont("Microsoft YaHei UI", 24))
        label.setStyleSheet("color:#123b5d;background:white;padding:20px;")
        label.resize(600, 120)
        label.show()
        self.app.processEvents()
        pixmap = label.grab()
        output = Path("outputs") / "font_probe_test.png"
        output.parent.mkdir(parents=True, exist_ok=True)
        self.assertTrue(pixmap.save(str(output)))
        image = pixmap.toImage()
        non_white = 0
        for y in range(image.height()):
            for x in range(image.width()):
                color = image.pixelColor(x, y)
                if color.red() < 245 or color.green() < 245 or color.blue() < 245:
                    non_white += 1
        self.assertGreater(non_white, 500, "中文字体未渲染到截图中")

    def test_main_window_has_six_pages_and_disclaimers(self) -> None:
        with (
            patch.object(MainWindow, "_warn_missing_models"),
            patch(
                "ui.ocr_report_page.ocr_runtime_status",
                return_value={"ok": False, "message": "GUI布局测试不启动真实OCR"},
            ),
        ):
            window = MainWindow()
        window.resize(1440, 900)
        window.show()
        self.app.processEvents()
        self.assertEqual(window.stack.count(), 6)
        for index in range(window.stack.count()):
            window.navigate(index)
            self.app.processEvents()
            page = window.stack.widget(index)
            texts = [label.text() for label in page.findChildren(QLabel)]
            self.assertIn(DISCLAIMER, texts, f"第 {index + 1} 页缺少免责声明")
            output = Path("outputs") / "gui_screens" / f"page_{index + 1}.png"
            output.parent.mkdir(parents=True, exist_ok=True)
            self.assertTrue(window.grab().save(str(output)))
        window.close()


if __name__ == "__main__":
    unittest.main()
