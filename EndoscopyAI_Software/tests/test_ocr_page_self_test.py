from __future__ import annotations

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
OCR_PAGE = ROOT / "ui" / "ocr_report_page.py"


class OcrPageSelfTestContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = OCR_PAGE.read_text(encoding="utf-8")

    def test_real_self_test_is_asynchronous_and_required_for_unlock(self) -> None:
        self.assertIn("class OcrSelfTestThread(QThread)", self.source)
        self.assertIn("self.result_ready.emit(self_test())", self.source)
        self.assertIn("QTimer.singleShot(0, self._start_ocr_self_test)", self.source)
        self.assertIn("self.ocr_runtime.get(\"ok\") and self._ocr_self_test_passed", self.source)
        self.assertIn("真实识别自检已通过", self.source)

    def test_self_test_exception_and_timeout_remain_fail_closed(self) -> None:
        self.assertIn("OCR_SELF_TEST_THREAD_FAILED", self.source)
        self.assertIn("OCR_SELF_TEST_TIMEOUT", self.source)
        self.assertIn("self._ocr_self_test_passed = False", self.source)
        self.assertIn("self.ocr_button.setEnabled(bool(self.source) and self.ocr_ready)", self.source)


if __name__ == "__main__":
    unittest.main()
