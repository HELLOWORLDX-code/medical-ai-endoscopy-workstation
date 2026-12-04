from __future__ import annotations

import os
from pathlib import Path

from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtGui import QDesktopServices, QPixmap
from PyQt5.QtWidgets import (
    QFrame,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.safety_guard import DISCLAIMER, log_exception


def open_local_path(path: str | Path, parent: QWidget | None = None) -> bool:
    target = Path(path)
    if not target.exists():
        QMessageBox.warning(
            parent,
            "没有找到结果文件",
            "软件没有找到要打开的文件。\n\n"
            "建议重新分析一次；如果仍失败，请把当前页面截图发给技术人员。",
        )
        return False
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
            return True
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
    except Exception as exc:
        log_exception(exc, f"open_local_path target={target}")
        QMessageBox.warning(
            parent,
            "无法打开结果",
            "系统没有成功打开结果文件。请确认文件仍在原位置；如仍无法打开，请联系技术人员并查看本机错误日志。",
        )
        return False


class DisclaimerBar(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("disclaimerBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 9, 14, 9)
        label = QLabel(DISCLAIMER)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        label.setObjectName("disclaimerText")
        layout.addWidget(label)


class PageTitle(QWidget):
    def __init__(self, title: str, subtitle: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        heading = QLabel(title)
        heading.setWordWrap(True)
        heading.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)
        if subtitle:
            detail = QLabel(subtitle)
            detail.setWordWrap(True)
            detail.setObjectName("pageSubtitle")
            layout.addWidget(detail)


class GuidePanel(QFrame):
    def __init__(
        self,
        title: str,
        steps: list[str],
        note: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("guidePanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(9)
        heading = QLabel(title)
        heading.setWordWrap(True)
        heading.setObjectName("guideTitle")
        layout.addWidget(heading)
        body = QLabel("\n".join(f"{index + 1}. {step}" for index, step in enumerate(steps)))
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.setObjectName("guideText")
        layout.addWidget(body)
        if note:
            note_label = QLabel(note)
            note_label.setWordWrap(True)
            note_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            note_label.setObjectName("guideNote")
            layout.addWidget(note_label)


class ImageView(QFrame):
    def __init__(self, title: str, empty_text: str = "尚未选择图像", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("imagePanel")
        self._pixmap = QPixmap()
        self._empty_text = empty_text
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        heading = QLabel(title)
        heading.setObjectName("panelTitle")
        header.addWidget(heading)
        header.addStretch(1)
        self.preview_button = QPushButton("放大查看")
        self.preview_button.setProperty("secondary", True)
        self.preview_button.setEnabled(False)
        self.preview_button.clicked.connect(self._open_preview)
        header.addWidget(self.preview_button)
        layout.addLayout(header)
        self.image_label = QLabel(empty_text)
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(210, 170)
        self.image_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.image_label.setObjectName("imageCanvas")
        self.image_label.setToolTip("双击可放大查看")
        self.image_label.mouseDoubleClickEvent = self._open_preview_event
        layout.addWidget(self.image_label, 1)

    def set_image(self, path: str | Path) -> bool:
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            self.clear("图像读取失败")
            return False
        self._pixmap = pixmap
        self.preview_button.setEnabled(True)
        self._update_pixmap()
        return True

    def clear(self, text: str | None = None) -> None:
        self._pixmap = QPixmap()
        self.preview_button.setEnabled(False)
        self.image_label.setPixmap(QPixmap())
        self.image_label.setText(text or self._empty_text)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_pixmap()

    def _update_pixmap(self) -> None:
        if self._pixmap.isNull():
            return
        size = self.image_label.size()
        if size.width() > 10 and size.height() > 10:
            self.image_label.setText("")
            self.image_label.setPixmap(
                self._pixmap.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )

    def _open_preview_event(self, _event) -> None:
        self._open_preview()

    def _open_preview(self) -> None:
        if self._pixmap.isNull():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("图像放大查看")
        dialog.setMinimumSize(420, 320)
        screen = self.screen()
        if screen is not None:
            available = screen.availableGeometry()
            dialog.resize(
                min(1200, max(420, int(available.width() * 0.82))),
                min(900, max(320, int(available.height() * 0.82))),
            )
        else:
            dialog.resize(900, 680)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(12, 12, 12, 12)
        preview = QLabel()
        preview.setAlignment(Qt.AlignCenter)
        preview.setPixmap(
            self._pixmap.scaled(1280, 900, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )
        layout.addWidget(preview, 1)
        dialog.exec_()


class StatCard(QFrame):
    def __init__(self, title: str, value: str = "0", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("statCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(4)
        self.value_label = QLabel(value)
        self.value_label.setObjectName("statValue")
        self.title_label = QLabel(title)
        self.title_label.setWordWrap(True)
        self.title_label.setObjectName("statTitle")
        layout.addWidget(self.value_label)
        layout.addWidget(self.title_label)

    def set_value(self, value: str | int) -> None:
        self.value_label.setText(str(value))
