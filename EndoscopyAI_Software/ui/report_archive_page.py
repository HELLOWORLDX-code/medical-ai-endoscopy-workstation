from __future__ import annotations

from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.exam_store import ExamStore
from core.safety_guard import data_root, log_exception
from .common import DisclaimerBar, PageTitle, open_local_path


REPORT_TYPES = {
    ".html": "网页报告",
    ".pdf": "PDF 报告",
    ".txt": "文本报告",
}
STATUS_LABELS = {
    "draft": "复核草稿",
    "signed": "已本地复核确认",
    "corrected": "已更正",
    "archived": "已本地归档",
}
STATUS_COLORS = {
    "复核草稿": ("#5d6b78", "#edf1f4"),
    "已本地复核确认": ("#176b4f", "#e7f5ee"),
    "已更正": ("#835a12", "#fff5dc"),
    "已本地归档": ("#174f72", "#e7f2f8"),
    "文件校验失败": ("#a51c30", "#fff0f1"),
    "文件缺失": ("#8a5a12", "#fff5dc"),
}


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ReportArchivePage(QWidget):
    """Exam-level archive. Only database-registered records are formal reports."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        store: ExamStore | None = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self._entries: list[dict[str, Any]] = []
        self._database_available = True
        # Kept for compatibility with callers that inspect generated paths.
        self._records: list[Path] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(14)
        layout.addWidget(
            PageTitle(
                "报告归档",
                "按检查查看已登记的复核草稿、本地复核确认记录和归档版本。",
            )
        )

        toolbar = QFrame()
        toolbar.setObjectName("contentPanel")
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(14, 12, 14, 12)
        self.refresh_button = QPushButton("刷新")
        self.refresh_button.clicked.connect(self.refresh)
        self.open_button = QPushButton("打开所选报告")
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self.open_selected)
        self.open_folder_button = QPushButton("打开归档目录")
        self.open_folder_button.setProperty("secondary", True)
        self.open_folder_button.clicked.connect(self.open_report_folder)
        toolbar_layout.addWidget(self.refresh_button)
        toolbar_layout.addWidget(self.open_button)
        toolbar_layout.addWidget(self.open_folder_button)
        layout.addWidget(toolbar)

        panel = QFrame()
        panel.setObjectName("contentPanel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 12, 12, 12)
        self.summary_label = QLabel("正在读取已登记复核记录…")
        self.summary_label.setObjectName("workflowContext")
        self.summary_label.setWordWrap(True)
        panel_layout.addWidget(self.summary_label)
        self.empty_label = QLabel("尚未生成报告。请先在“待复核”中生成复核草稿。")
        self.empty_label.setObjectName("archiveEmptyState")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.empty_label.setMinimumHeight(96)
        panel_layout.addWidget(self.empty_label)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["报告名称", "状态", "修订版", "检查号", "复核医生", "生成时间"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        header.setSectionResizeMode(5, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 100)
        self.table.setColumnWidth(2, 66)
        self.table.setColumnWidth(3, 126)
        self.table.setColumnWidth(4, 92)
        self.table.setColumnWidth(5, 128)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.itemDoubleClicked.connect(lambda _item: self.open_selected())
        panel_layout.addWidget(self.table, 1)
        layout.addWidget(panel, 1)
        layout.addWidget(DisclaimerBar())
        self.refresh()
        self._update_compact_layout()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_compact_layout()

    def _update_compact_layout(self) -> None:
        compact = self.width() < 1040
        very_compact = self.width() < 760
        self.table.setColumnHidden(2, compact)
        self.table.setColumnHidden(4, compact)
        self.table.setColumnHidden(3, very_compact)
        self.open_folder_button.setVisible(not compact)

    @staticmethod
    def archive_root() -> Path:
        return data_root() / "outputs"

    def _report_files(self) -> list[Path]:
        root = self.archive_root()
        if not root.is_dir():
            return []
        preferred_roots = [root / "reports"]
        files: dict[str, Path] = {}
        for folder in preferred_roots:
            if not folder.is_dir():
                continue
            for path in folder.rglob("*"):
                if path.is_file() and path.suffix.lower() in REPORT_TYPES:
                    files[str(path.resolve()).casefold()] = path
        return sorted(
            files.values(),
            key=lambda path: path.stat().st_mtime if path.exists() else 0,
            reverse=True,
        )[:300]

    def _database_reports(self) -> list[dict[str, Any]]:
        if self.store is None or not self.store.database.is_file():
            self._database_available = False
            return []
        entries: list[dict[str, Any]] = []
        self._database_available = True
        try:
            with closing(sqlite3.connect(str(self.store.database))) as connection:
                exam_ids = [
                    str(row[0])
                    for row in connection.execute("SELECT exam_id FROM exams ORDER BY created_at")
                ]
            for exam_id in exam_ids:
                for row in self.store.list_reports(exam_id):
                    try:
                        content = json.loads(str(row.get("content_json") or "{}"))
                    except (TypeError, ValueError, json.JSONDecodeError):
                        content = {}
                    candidates = [
                        (Path(str(content.get(key) or "")), str(content.get(hash_key) or ""))
                        for key, hash_key in (
                            ("html_path", "html_file_hash"),
                            ("pdf_path", "pdf_file_hash"),
                            ("txt_path", "txt_file_hash"),
                        )
                        if str(content.get(key) or "")
                    ]
                    report_candidate = next(
                        ((path, expected_hash) for path, expected_hash in candidates if path.is_file()),
                        None,
                    )
                    report_path = report_candidate[0] if report_candidate else None
                    display_path = report_path if report_path is not None else (
                        candidates[0][0] if candidates else Path()
                    )
                    integrity = "missing"
                    if report_candidate:
                        expected_hash = report_candidate[1]
                        if not expected_hash:
                            integrity = "legacy_unverified"
                        else:
                            try:
                                integrity = (
                                    "verified"
                                    if _file_sha256(report_candidate[0]) == expected_hash
                                    else "modified"
                                )
                            except OSError:
                                integrity = "missing"
                    stored_status = STATUS_LABELS.get(
                        str(row.get("status") or ""), str(row.get("status") or "")
                    )
                    if integrity == "legacy_unverified":
                        stored_status = "历史未校验记录"
                    display_status = (
                        "文件校验失败"
                        if integrity == "modified"
                        else "文件缺失"
                        if integrity == "missing"
                        else stored_status
                    )
                    entries.append(
                        {
                            "path": display_path,
                            "name": display_path.name or f"检查报告_{exam_id}",
                            "status": display_status,
                            "stored_status": stored_status,
                            "integrity": integrity,
                            "revision": f"v{row.get('revision')}",
                            "revision_number": int(row.get("revision") or 0),
                            "exam_id": exam_id,
                            "signer": str(row.get("signed_by") or "--"),
                            "created_at": str(row.get("created_at") or ""),
                            "database": True,
                        }
                    )
        except Exception as exc:
            log_exception(exc, "ReportArchivePage._database_reports")
            self._database_available = False
        return entries

    @staticmethod
    def _timestamp_label(value: str, path: Path) -> str:
        if value:
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).strftime(
                    "%Y-%m-%d %H:%M"
                )
            except ValueError:
                pass
        if path.is_file():
            return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        return "--"

    def refresh(self) -> None:
        database_entries = self._database_reports()
        self._entries = sorted(
            database_entries,
            key=lambda item: (
                str(item.get("created_at") or ""),
                int(item.get("revision_number") or 0),
            ),
            reverse=True,
        )[:300]
        self._records = [Path(entry["path"]) for entry in self._entries]
        self.table.setRowCount(len(self._entries))
        for row_index, entry in enumerate(self._entries):
            path = Path(entry["path"])
            values = (
                entry["name"],
                entry["status"],
                entry["revision"],
                entry["exam_id"],
                entry["signer"],
                self._timestamp_label(str(entry.get("created_at") or ""), path),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                integrity = str(entry.get("integrity") or "missing")
                tooltip = {
                    "verified": "已登记复核记录，文件校验通过",
                    "legacy_unverified": "历史记录缺少文件校验链，不作为当前归档凭据，已阻止直接打开",
                    "modified": "文件内容与归档记录不一致，已阻止打开",
                    "missing": "归档文件缺失，无法打开",
                }.get(integrity, "归档状态未知")
                item.setToolTip(tooltip)
                if column == 0:
                    item.setData(Qt.UserRole, str(path))
                if column == 1:
                    foreground, background = STATUS_COLORS.get(
                        str(entry["status"]), ("#35556a", "#edf3f6")
                    )
                    item.setForeground(QColor(foreground))
                    item.setBackground(QColor(background))
                self.table.setItem(row_index, column, item)
        has_records = bool(self._entries)
        self.table.setVisible(has_records)
        self.empty_label.setVisible(not has_records)
        signed_count = sum(
            1
            for entry in self._entries
            if (
                entry.get("integrity") == "verified"
                and entry.get("status") in {"已本地复核确认", "已更正", "已本地归档"}
            )
        )
        if not self._database_available:
            self.summary_label.setText("已登记复核记录暂不可读取，请联系管理员。未登记的本地文件不会显示为归档记录。")
        elif has_records:
            self.summary_label.setText(
                f"共 {len(self._entries)} 个已登记复核记录版本，其中已确认/更正/归档 {signed_count} 个。"
            )
        else:
            self.summary_label.setText("尚无已登记的复核记录。未登记的本地文件不会显示在此处。")
        self.open_button.setEnabled(False)

    def _selected_entry(self) -> dict[str, Any] | None:
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            return None
        row = selected[0].row()
        return self._entries[row] if 0 <= row < len(self._entries) else None

    def _selection_changed(self) -> None:
        entry = self._selected_entry()
        path = Path(entry["path"]) if entry else Path()
        can_open = bool(
            entry
            and path.is_file()
            and entry.get("integrity") == "verified"
        )
        self.open_button.setEnabled(can_open)

    def selected_path(self) -> Path | None:
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            return None
        item = self.table.item(selected[0].row(), 0)
        value = str(item.data(Qt.UserRole) or "") if item else ""
        return Path(value) if value else None

    def open_selected(self) -> None:
        entry = self._selected_entry()
        path = self.selected_path()
        if (
            entry is not None
            and entry.get("integrity") == "verified"
            and path is not None
            and path.is_file()
        ):
            open_local_path(path, self)

    def open_report_folder(self) -> None:
        root = self.archive_root()
        root.mkdir(parents=True, exist_ok=True)
        open_local_path(root, self)
