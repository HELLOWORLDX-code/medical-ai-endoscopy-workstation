from __future__ import annotations

import json
import os
from pathlib import Path

from PyQt5.QtWidgets import QApplication, QMessageBox

import core.model_manager as model_manager
import ui.main_window as main_window_module


class OcrPageWithoutSelfTest(main_window_module.OcrReportPage):
    def __init__(self, parent=None, *, store=None, auto_self_test: bool = True) -> None:
        super().__init__(parent, store=store, auto_self_test=False)


def main() -> int:
    evidence_path = Path(os.environ["LEGACY_PYQT_SMOKE_EVIDENCE"]).resolve()
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    main_window_module.OcrReportPage = OcrPageWithoutSelfTest
    QMessageBox.warning = staticmethod(lambda *args, **kwargs: QMessageBox.Ok)
    QMessageBox.information = staticmethod(lambda *args, **kwargs: QMessageBox.Ok)

    app = QApplication([])
    window = main_window_module.MainWindow()
    window.show()
    app.processEvents()
    workers = (
        window.image_page.worker,
        window.batch_page.worker,
        window.ocr_page.worker,
        window.ocr_page.self_test_worker,
        window.ocr_page.remote_worker,
    )
    result = {
        "window_visible": bool(window.isVisible()),
        "window_title": window.windowTitle(),
        "window_size": [window.size().width(), window.size().height()],
        "analysis_workers_idle": all(worker is None or not worker.isRunning() for worker in workers),
        "model_bundle_loaded": model_manager._MODEL_BUNDLE is not None,
        "ocr_self_test_disabled": window.ocr_page.self_test_worker is None,
    }
    evidence_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    window.close()
    app.processEvents()
    if not result["window_visible"] or "工作站" not in result["window_title"]:
        return 2
    if not result["analysis_workers_idle"] or result["model_bundle_loaded"]:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
