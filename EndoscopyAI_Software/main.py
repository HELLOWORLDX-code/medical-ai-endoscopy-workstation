from __future__ import annotations

import sys
from pathlib import Path

# Windows 上 Qt 与 PyTorch 的底层运行库可能冲突，PyTorch 必须先完成 DLL 初始化。
try:
    import torch as _torch  # noqa: F401
except Exception:
    _torch = None

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QMessageBox

from core.safety_guard import log_exception, log_path
from ui.fonts import default_app_font, ensure_chinese_fonts_loaded
from ui.main_window import MainWindow
from ui.setup_wizard import PRODUCT_NAME, run_setup_if_needed


def _exception_hook(exc_type, exc_value, exc_traceback) -> None:
    exception = exc_value if isinstance(exc_value, BaseException) else Exception(str(exc_value))
    log_exception(exception, "unhandled_gui_exception")
    QMessageBox.critical(
        None,
        "软件遇到问题",
        "操作没有完成。请先重新打开软件再试一次。\n\n"
        f"如果问题仍然出现，请把下面这个日志位置发给技术人员：\n{log_path()}",
    )


def main() -> int:
    if "--verify-runtime" in sys.argv:
        return verify_runtime(sys.argv)
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    ensure_chinese_fonts_loaded()
    app.setFont(default_app_font())
    app.setApplicationName(PRODUCT_NAME)
    app.setOrganizationName("新疆消化内镜AI工作站")
    app.setStyle("Fusion")
    sys.excepthook = _exception_hook
    if run_setup_if_needed(sys.argv):
        return 0
    window = MainWindow()
    window.show()
    return app.exec_()


def verify_runtime(arguments: list[str]) -> int:
    from core.inference_engine import analyze_image
    from core.ocr_engine import analyze_report
    from core.report_generator import write_json
    from core.safety_guard import DISCLAIMER, data_root

    index = arguments.index("--verify-runtime")
    image = arguments[index + 1] if len(arguments) > index + 1 else ""
    report = arguments[index + 2] if len(arguments) > index + 2 else ""
    result = analyze_image(image, use_gpu=False, imgsz=320)
    verification = {
        "image_result": {
            "status": result.get("status"),
            "presentation_status": result.get("presentation_status"),
            "annotated_image": result.get("annotated_image"),
            "json_path": result.get("json_path"),
            "report_path": result.get("report_path"),
            "error": result.get("error"),
        },
        "ocr_result": {},
        "disclaimer": DISCLAIMER,
    }
    if report:
        ocr_result = analyze_report(report)
        verification["ocr_result"] = {
            "ocr_success": ocr_result.get("ocr_success"),
            "raw_text_length": len(str(ocr_result.get("raw_text") or "")),
            "json_path": ocr_result.get("json_path"),
            "error": ocr_result.get("error"),
        }
    destination = data_root() / "runtime_verification.json"
    write_json(verification, destination)
    image_ok = not result.get("error") and Path(str(result.get("annotated_image", ""))).is_file()
    ocr_ok = not report or (
        verification["ocr_result"].get("ocr_success")
        and not verification["ocr_result"].get("error")
    )
    return 0 if image_ok and ocr_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
