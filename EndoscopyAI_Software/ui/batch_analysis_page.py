from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from PyQt5.QtCore import QThread, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.inference_engine import analyze_folder, iter_image_files
from core.safety_guard import log_exception
from .common import DisclaimerBar, PageTitle, StatCard, open_local_path


class BatchAnalysisThread(QThread):
    result_ready = pyqtSignal(dict)
    progress = pyqtSignal(int, int, str)
    failed = pyqtSignal(str)

    def __init__(self, folder: str, use_gpu: bool, imgsz: int, parent=None) -> None:
        super().__init__(parent)
        self.folder = folder
        self.use_gpu = use_gpu
        self.imgsz = imgsz

    def run(self) -> None:
        try:
            result = analyze_folder(
                self.folder,
                use_gpu=self.use_gpu,
                imgsz=self.imgsz,
                progress_callback=lambda done, total, message: self.progress.emit(
                    done, total, message
                ),
            )
            self.result_ready.emit(result)
        except Exception as exc:
            log_exception(exc, f"BatchAnalysisThread folder={self.folder}")
            self.failed.emit(str(exc))


class BatchAnalysisPage(QWidget):
    analysis_completed = pyqtSignal(dict, dict)
    review_queue_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.folder = ""
        self.last_result: dict = {}
        self.worker: BatchAnalysisThread | None = None
        self.exam_context: dict[str, Any] = {}
        self._run_context: dict[str, Any] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 22, 24, 14)
        layout.setSpacing(14)
        layout.addWidget(
            PageTitle(
                "批量分析",
                "在当前检查下选择同一次检查的图片文件夹，生成逐图复核资料和汇总结果。",
            )
        )

        controls = QFrame()
        controls.setObjectName("contentPanel")
        control_layout = QVBoxLayout(controls)
        control_layout.setContentsMargins(16, 14, 16, 14)
        self.context_label = QLabel("请先在左侧建立并启用检查，再导入同一次检查的内镜图片。")
        self.context_label.setObjectName("workflowContext")
        self.context_label.setWordWrap(True)
        control_layout.addWidget(self.context_label)
        first_row = QHBoxLayout()
        self.choose_button = QPushButton("选择图片文件夹")
        self.choose_button.setProperty("secondary", True)
        self.choose_button.setMinimumWidth(162)
        self.choose_button.clicked.connect(self.choose_folder)
        self.path_label = QLabel("尚未选择文件夹")
        self.path_label.setWordWrap(True)
        first_row.addWidget(self.choose_button)
        first_row.addWidget(self.path_label, 1)
        control_layout.addLayout(first_row)
        second_row = QHBoxLayout()
        self.advanced_check = QCheckBox("显示高级设置")
        self.advanced_check.setToolTip("给技术人员使用。普通用户保持关闭即可。")
        self.advanced_check.toggled.connect(self._set_advanced_visible)
        self.gpu_check = QCheckBox("优先使用 GPU")
        self.gpu_check.setChecked(True)
        self.imgsz_spin = QSpinBox()
        self.imgsz_spin.setRange(320, 1280)
        self.imgsz_spin.setSingleStep(32)
        self.imgsz_spin.setValue(768)
        self.imgsz_spin.setSuffix(" px")
        self.imgsz_spin.setToolTip("发布验证默认值为 768，非技术用户建议保持默认。")
        self.imgsz_label = QLabel("图片分析大小")
        self.auto_open_check = QCheckBox("完成后自动打开结果目录")
        self.auto_open_check.setChecked(True)
        self.start_button = QPushButton("开始批量分析")
        self.start_button.setProperty("primaryAction", True)
        self.start_button.setEnabled(False)
        self.start_button.clicked.connect(self.start_analysis)
        second_row.addWidget(self.advanced_check)
        second_row.addWidget(self.gpu_check)
        second_row.addWidget(self.imgsz_label)
        second_row.addWidget(self.imgsz_spin)
        second_row.addWidget(self.auto_open_check)
        second_row.addStretch(1)
        second_row.addWidget(self.start_button)
        control_layout.addLayout(second_row)
        layout.addWidget(controls)
        self._set_advanced_visible(False)

        progress_panel = QFrame()
        progress_panel.setObjectName("contentPanel")
        progress_layout = QVBoxLayout(progress_panel)
        progress_layout.setContentsMargins(16, 14, 16, 14)
        self.progress_label = QLabel("等待开始")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        progress_layout.addWidget(self.progress_label)
        progress_layout.addWidget(self.progress_bar)
        layout.addWidget(progress_panel)

        self.stats_panel = QFrame()
        self.stats_panel.setObjectName("contentPanel")
        stats_layout = QVBoxLayout(self.stats_panel)
        stats_layout.setContentsMargins(16, 14, 16, 14)
        stats_layout.addWidget(QLabel("状态统计", objectName="panelTitle"))
        grid = QGridLayout()
        self.cards = {
            "HIGH_PRIORITY_POLYP": StatCard("高优先息肉复核"),
            "MEDIUM_PRIORITY_POLYP": StatCard("中优先息肉复核"),
            "POLYP_REVIEW": StatCard("低优先/补充复核"),
            "LIKELY_FALSE_POSITIVE": StatCard("疑似假阳性"),
            "RESIDUE_HIGH": StatCard("残渣/遮挡"),
            "CLEANLINESS_REVIEW": StatCard("清洁度复核"),
            "NO_CLEAR_FINDING": StatCard("无明确发现"),
            "QUALITY_INSUFFICIENT": StatCard("图片质量不足"),
            "ERROR": StatCard("未完成"),
        }
        for index, card in enumerate(self.cards.values()):
            card.setMinimumHeight(86)
            grid.addWidget(card, index // 3, index % 3)
        self._summary_card_keys = (
            "HIGH_PRIORITY_POLYP",
            "MEDIUM_PRIORITY_POLYP",
            "POLYP_REVIEW",
            "LIKELY_FALSE_POSITIVE",
        )
        for status in self.cards:
            self.cards[status].setVisible(status in self._summary_card_keys)
        self.cards["HIGH_PRIORITY_POLYP"].title_label.setText("需优先复核")
        self.cards["MEDIUM_PRIORITY_POLYP"].title_label.setText("待补充复核")
        self.cards["POLYP_REVIEW"].title_label.setText("质量不足或未完成")
        self.cards["LIKELY_FALSE_POSITIVE"].title_label.setText("无明确发现")
        for index, status in enumerate(self._summary_card_keys):
            grid.addWidget(self.cards[status], index // 2, index % 2)
        stats_layout.addLayout(grid)
        result_row = QHBoxLayout()
        self.review_queue_button = QPushButton("进入待复核队列")
        self.review_queue_button.setProperty("primaryAction", True)
        self.review_queue_button.setEnabled(False)
        self.review_queue_button.clicked.connect(self.review_queue_requested.emit)
        self.open_folder_button = QPushButton("打开结果目录")
        self.open_folder_button.setProperty("secondary", True)
        self.open_folder_button.setEnabled(False)
        self.open_folder_button.clicked.connect(self.open_result_folder)
        self.open_html_button = QPushButton("查看网页报告汇总")
        self.open_html_button.setProperty("secondary", True)
        self.open_html_button.setEnabled(False)
        self.open_html_button.clicked.connect(self.open_html)
        self.open_csv_button = QPushButton("打开表格汇总")
        self.open_csv_button.setProperty("secondary", True)
        self.open_csv_button.setEnabled(False)
        self.open_csv_button.clicked.connect(self.open_csv)
        result_row.addWidget(self.review_queue_button)
        result_row.addWidget(self.open_folder_button)
        result_row.addWidget(self.open_html_button)
        result_row.addWidget(self.open_csv_button)
        result_row.addStretch(1)
        stats_layout.addLayout(result_row)
        layout.addWidget(self.stats_panel)
        self.stats_panel.setVisible(False)
        layout.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        outer.addWidget(DisclaimerBar())
        self._update_import_availability()

    def set_exam_context(self, exam: Mapping[str, Any] | None) -> None:
        """Accept only an established exam; batch output must never be orphaned."""
        context = dict(exam or {})
        changed = (
            context.get("exam_id") != self.exam_context.get("exam_id")
            or context.get("info_hash") != self.exam_context.get("info_hash")
        )
        self.exam_context = context
        if changed:
            self.folder = ""
            self.last_result = {}
            self.path_label.setText("尚未选择图片文件夹")
            self.path_label.setToolTip("")
            self.progress_bar.setValue(0)
            self.progress_label.setText("等待开始")
            self.stats_panel.setVisible(False)
            self.open_folder_button.setEnabled(False)
            self.open_html_button.setEnabled(False)
            self.open_csv_button.setEnabled(False)
        self._update_import_availability()

    def _has_exam_context(self) -> bool:
        return bool(self.exam_context.get("exam_id") and self.exam_context.get("info_hash"))

    def _update_import_availability(self) -> None:
        ready = self._has_exam_context()
        if ready:
            self.context_label.setText(
                f"当前检查：{self.exam_context['exam_id']}。仅导入同一次检查的内镜图片；完成后会写入待复核记录。"
            )
        else:
            self.context_label.setText("请先在左侧建立并启用检查，再导入同一次检查的内镜图片。")
        if self.worker is None:
            self.choose_button.setEnabled(ready)
            self.start_button.setEnabled(ready and bool(self.folder))

    def _set_advanced_visible(self, visible: bool) -> None:
        self.gpu_check.setVisible(visible)
        self.imgsz_label.setVisible(visible)
        self.imgsz_spin.setVisible(visible)

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择待分析图片文件夹")
        if folder:
            self.folder = folder
            images = iter_image_files(folder)
            self.path_label.setToolTip(folder)
            if images:
                self.path_label.setText(f"已选择 {len(images)} 张图片　{Path(folder).name}")
                self.start_button.setEnabled(self._has_exam_context())
            else:
                self.path_label.setText("所选文件夹中没有可分析的 JPG/PNG 等图片")
                self.start_button.setEnabled(False)

    def start_analysis(self) -> None:
        if not self._has_exam_context():
            QMessageBox.information(self, "请先建立检查", "请先在左侧填写并启用检查，再进行批量分析。")
            return
        if not self.folder or self.worker is not None:
            return
        self._run_context = dict(self.exam_context)
        self.last_result = {}
        self.stats_panel.setVisible(False)
        for card in self.cards.values():
            card.set_value(0)
        self.progress_bar.setValue(0)
        self.progress_label.setText("正在准备模型…")
        self.start_button.setEnabled(False)
        self.choose_button.setEnabled(False)
        self.start_button.setText("正在分析…")
        self.worker = BatchAnalysisThread(
            self.folder,
            self.gpu_check.isChecked(),
            self.imgsz_spin.value(),
            self,
        )
        self.worker.progress.connect(self._progress)
        self.worker.result_ready.connect(self._finished)
        self.worker.failed.connect(self._failed)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _progress(self, done: int, total: int, message: str) -> None:
        value = int(done * 100 / total) if total else 0
        self.progress_bar.setValue(value)
        self.progress_label.setText(f"{message}  ({done}/{total})")

    def _finished(self, result: dict) -> None:
        self.last_result = result
        self.stats_panel.setVisible(bool(result.get("total")))
        counts = result.get("presentation_status_counts") or result.get("status_counts") or {}
        for status, card in self.cards.items():
            if status == "ERROR":
                error_count = sum(
                    value for key, value in counts.items() if str(key).startswith("ERROR")
                )
                card.set_value(error_count)
            else:
                card.set_value(counts.get(status, 0))
        priority_review = sum(
            int(counts.get(status, 0))
            for status in ("HIGH_PRIORITY_POLYP", "MEDIUM_PRIORITY_POLYP")
        )
        supplemental_review = sum(
            int(counts.get(status, 0))
            for status in (
                "POLYP_REVIEW",
                "LIKELY_FALSE_POSITIVE",
                "RESIDUE_HIGH",
                "CLEANLINESS_REVIEW",
            )
        )
        quality_or_error = int(counts.get("QUALITY_INSUFFICIENT", 0)) + sum(
            int(value) for key, value in counts.items() if str(key).startswith("ERROR")
        )
        self.cards["HIGH_PRIORITY_POLYP"].set_value(priority_review)
        self.cards["MEDIUM_PRIORITY_POLYP"].set_value(supplemental_review)
        self.cards["POLYP_REVIEW"].set_value(quality_or_error)
        self.cards["LIKELY_FALSE_POSITIVE"].set_value(counts.get("NO_CLEAR_FINDING", 0))
        self.progress_bar.setValue(100 if result.get("total") else 0)
        self.progress_label.setText(
            f"分析完成，共处理 {result.get('total', 0)} 张图片。"
            if result.get("total")
            else str(result.get("error") or "未找到图片")
        )
        self.open_folder_button.setEnabled(bool(result.get("run_dir")))
        self.open_html_button.setEnabled(bool(result.get("index_html")))
        self.open_csv_button.setEnabled(bool(result.get("summary_csv")))
        self.review_queue_button.setEnabled(False)
        if result.get("error"):
            QMessageBox.warning(self, "批量分析未完成", str(result["error"]))
        elif self.auto_open_check.isChecked():
            self.open_result_folder()
        if self._run_context:
            self.analysis_completed.emit(dict(result), dict(self._run_context))

    def _failed(self, message: str) -> None:
        self.stats_panel.setVisible(False)
        self.progress_label.setText("批量分析未完成，请检查文件夹里是否有清晰图片。")
        QMessageBox.warning(
            self,
            "批量分析未完成",
            f"{message}\n\n请确认文件夹里有 JPG/PNG 图片；如果仍失败，请把这个提示截图发给技术人员。",
        )

    def _worker_finished(self) -> None:
        if self.worker is not None:
            self.worker.deleteLater()
        self.worker = None
        self._run_context = {}
        self._update_import_availability()
        self.start_button.setText("开始批量分析")

    def show_binding_summary(self, registered: int, total: int, failed: int = 0) -> None:
        self.review_queue_button.setEnabled(registered > 0)
        if failed:
            self.progress_label.setText(
                f"分析完成：已将 {registered}/{total} 张图像写入当前检查；{failed} 张未能归档，请查看日志。"
            )
        else:
            self.progress_label.setText(
                f"分析完成：{registered} 张图像已写入当前检查，可在“待复核”中继续处理。"
            )

    def open_result_folder(self) -> None:
        open_local_path(self.last_result.get("run_dir", ""), self)

    def open_html(self) -> None:
        open_local_path(self.last_result.get("index_html", ""), self)

    def open_csv(self) -> None:
        open_local_path(self.last_result.get("summary_csv", ""), self)
