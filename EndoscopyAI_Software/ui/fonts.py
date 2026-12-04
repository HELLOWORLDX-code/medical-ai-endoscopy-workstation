from __future__ import annotations

from pathlib import Path

from PyQt5.QtGui import QFont, QFontDatabase


FONT_FAMILY = "Microsoft YaHei UI"


def ensure_chinese_fonts_loaded() -> None:
    candidates = [
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/msyh.ttf"),
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("C:/Windows/Fonts/simsun.ttc"),
    ]
    for path in candidates:
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))


def default_app_font() -> QFont:
    return QFont(FONT_FAMILY, 10)
