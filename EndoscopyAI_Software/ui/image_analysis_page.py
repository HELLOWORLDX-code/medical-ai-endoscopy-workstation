from __future__ import annotations

from pathlib import Path
import shutil

from PyQt5.QtCore import QThread, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.inference_engine import analyze_image
from core.report_generator import safe_presentation_text
from core.rule_engine import status_color
from core.safety_guard import DISCLAIMER, is_reviewable_result, log_exception
from .common import DisclaimerBar, ImageView, PageTitle, open_local_path


EVIDENCE_MODEL_LABELS = {
    "current_best": "主模型（息肉/残渣）",
    "polyp_specialist_v23": "息肉专用副模型",
    "v15_residue_specialist": "残渣/遮挡副模型",
}


def _format_model_trigger_score(result: dict) -> str:
    score = result.get("model_trigger_score")
    if (
        result.get("score_verified")
        and result.get("model_trigger_score_available")
        and score is not None
    ):
        return f"{float(score):.1%}"
    return "不适用（未形成模型触发）"


class ImageAnalysisThread(QThread):
    result_ready = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, image: str, use_gpu: bool, imgsz: int, parent=None) -> None:
        super().__init__(parent)
        self.image = image
        self.use_gpu = use_gpu
        self.imgsz = imgsz

    def run(self) -> None:
        try:
            self.result_ready.emit(
                analyze_image(self.image, use_gpu=self.use_gpu, imgsz=self.imgsz)
            )
        except Exception as exc:
            log_exception(exc, f"ImageAnalysisThread image={self.image}")
            self.failed.emit(str(exc))


class ImageAnalysisPage(QWidget):
    send_to_review = pyqtSignal(dict)
    analysis_completed = pyqtSignal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.image_path = ""
        self.last_result: dict = {}
        self.worker: ImageAnalysisThread | None = None
        self.exam_context: dict[str, str] = {}
        self.result_exam_id = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 18)
        outer.setSpacing(14)
        outer.addWidget(
            PageTitle(
                "单张分析",
                "在当前检查下选择一张内镜图片，生成供医生复核的候选区域提示。",
            )
        )

        toolbar = QFrame()
        toolbar.setObjectName("contentPanel")
        tools = QVBoxLayout(toolbar)
        tools.setContentsMargins(14, 12, 14, 12)
        tools.setSpacing(8)
        self.exam_context_label = QLabel("当前检查：请先在左侧启用检查")
        self.exam_context_label.setObjectName("imageExamContext")
        self.exam_context_label.setWordWrap(True)
        tools.addWidget(self.exam_context_label)
        primary_row = QHBoxLayout()
        self.choose_button = QPushButton("选择内镜图片")
        self.choose_button.setProperty("secondary", True)
        self.choose_button.setMinimumWidth(148)
        self.choose_button.clicked.connect(self.choose_image)
        self.choose_button.setEnabled(False)
        self.start_button = QPushButton("开始 AI 分析")
        self.start_button.setProperty("primaryAction", True)
        self.start_button.setEnabled(False)
        self.start_button.clicked.connect(self.start_analysis)
        primary_row.addWidget(self.choose_button)
        primary_row.addWidget(self.start_button)
        primary_row.addStretch(1)
        tools.addLayout(primary_row)

        detail_row = QHBoxLayout()
        self.advanced_check = QCheckBox("显示高级参数")
        self.advanced_check.setToolTip("给专业人员使用。普通用户保持关闭即可。")
        self.advanced_check.toggled.connect(self._set_advanced_visible)
        self.gpu_check = QCheckBox("优先使用 GPU")
        self.gpu_check.setChecked(True)
        self.imgsz_spin = QSpinBox()
        self.imgsz_spin.setRange(320, 1280)
        self.imgsz_spin.setSingleStep(32)
        self.imgsz_spin.setValue(768)
        self.imgsz_spin.setSuffix(" px")
        self.imgsz_spin.setToolTip("发布验证默认值为 768，非技术用户建议保持默认。")
        self.imgsz_label = QLabel("推理尺寸")
        self.path_label = QLabel("可直接把图片拖到本页")
        self.path_label.setWordWrap(True)
        detail_row.addWidget(self.path_label, 1)
        detail_row.addWidget(self.advanced_check)
        tools.addLayout(detail_row)

        self.advanced_row = QHBoxLayout()
        self.advanced_row.addWidget(self.gpu_check)
        self.advanced_row.addWidget(self.imgsz_label)
        self.advanced_row.addWidget(self.imgsz_spin)
        self.advanced_row.addStretch(1)
        tools.addLayout(self.advanced_row)
        outer.addWidget(toolbar)
        self._set_advanced_visible(False)
        self._update_import_availability()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(14)
        self.original_view = ImageView("原始图像")
        self.annotated_view = ImageView("AI 标注图", "完成分析后显示")
        self.image_splitter = QSplitter(Qt.Horizontal)
        self.image_splitter.setChildrenCollapsible(False)
        self.image_splitter.addWidget(self.original_view)
        self.image_splitter.addWidget(self.annotated_view)
        self.image_splitter.setSizes([560, 560])
        self._images_stacked = False
        body_layout.addWidget(self.image_splitter, 2)

        result_panel = QFrame()
        result_panel.setObjectName("contentPanel")
        result_layout = QVBoxLayout(result_panel)
        result_layout.setContentsMargins(16, 14, 16, 14)
        result_layout.addWidget(QLabel("本次 AI 辅助复核结果", objectName="panelTitle"))
        summary_grid = QGridLayout()
        self.status_badge = QLabel("等待分析")
        self.status_badge.setObjectName("statusBadge")
        self.status_badge.setStyleSheet("background:#64748b")
        self.trigger_score_label = QLabel("--")
        self.priority_label = QLabel("--")
        self.candidate_count_label = QLabel("--")
        self.trigger_score_caption = QLabel("模型触发分数")
        summary_grid.addWidget(QLabel("分析状态"), 0, 0)
        summary_grid.addWidget(self.status_badge, 0, 1)
        summary_grid.addWidget(QLabel("候选区域数"), 0, 2)
        summary_grid.addWidget(self.candidate_count_label, 0, 3)
        summary_grid.addWidget(QLabel("复核优先级"), 1, 0)
        summary_grid.addWidget(self.priority_label, 1, 1)
        summary_grid.addWidget(self.trigger_score_caption, 1, 2)
        summary_grid.addWidget(self.trigger_score_label, 1, 3)
        summary_grid.setColumnStretch(1, 1)
        summary_grid.setColumnStretch(3, 1)
        result_layout.addLayout(summary_grid)

        self.evidence_label = QLabel("AI依据：--")
        self.evidence_label.setWordWrap(True)
        self.risk_notice = QLabel("复核提示：--")
        self.risk_notice.setWordWrap(True)
        result_layout.addWidget(self.evidence_label)
        result_layout.addWidget(self.risk_notice)
        result_layout.addWidget(QLabel("医生复核建议", objectName="panelTitle"))
        self.advice_text = QPlainTextEdit()
        self.advice_text.setReadOnly(True)
        self.advice_text.setMinimumHeight(120)
        self.advice_text.setPlainText("完成分析后，规则化建议将在这里直接显示。")
        result_layout.addWidget(self.advice_text)
        action_layout = QVBoxLayout()
        primary_actions = QHBoxLayout()
        document_actions = QHBoxLayout()
        self.open_report_button = QPushButton("查看 AI 分析摘要（非正式）")
        self.open_report_button.setProperty("secondary", True)
        self.open_report_button.setEnabled(False)
        self.open_report_button.clicked.connect(self.open_report)
        self.export_button = QPushButton("导出 AI 分析摘要")
        self.export_button.setProperty("secondary", True)
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_report)
        self.review_button = QPushButton("进入医生复核")
        self.review_button.setProperty("primaryAction", True)
        self.review_button.setEnabled(False)
        self.review_button.clicked.connect(self._send_review)
        self.open_folder_button = QPushButton("打开结果目录")
        self.open_folder_button.setProperty("secondary", True)
        self.open_folder_button.setEnabled(False)
        self.open_folder_button.clicked.connect(self.open_result_folder)
        primary_actions.addWidget(self.review_button)
        primary_actions.addStretch(1)
        document_actions.addWidget(self.open_report_button)
        document_actions.addWidget(self.export_button)
        document_actions.addWidget(self.open_folder_button)
        document_actions.addStretch(1)
        action_layout.addLayout(primary_actions)
        action_layout.addLayout(document_actions)
        result_layout.addLayout(action_layout)
        body_layout.addWidget(result_panel, 1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        outer.addWidget(DisclaimerBar())
        self._set_advanced_visible(False)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if not self.exam_context.get("exam_id"):
            event.ignore()
            return
        urls = event.mimeData().urls()
        if urls and urls[0].toLocalFile().lower().endswith(
            (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")
        ):
            event.acceptProposedAction()

    def _set_advanced_visible(self, visible: bool) -> None:
        for index in range(self.advanced_row.count()):
            item = self.advanced_row.itemAt(index)
            if item is not None and item.widget() is not None:
                item.widget().setVisible(visible)
        if hasattr(self, "trigger_score_caption"):
            for widget in (self.trigger_score_caption, self.trigger_score_label):
                widget.setVisible(visible)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not hasattr(self, "image_splitter"):
            return
        # Keep source and annotated images comparable at common 980px workstations.
        stacked = self.width() < 720
        if stacked != self._images_stacked:
            self._images_stacked = stacked
            self.image_splitter.setOrientation(Qt.Vertical if stacked else Qt.Horizontal)
            self.image_splitter.setSizes([560, 560])

    def set_exam_context(self, exam: dict | None) -> None:
        previous_exam_id = self.exam_context.get("exam_id", "")
        self.exam_context = {
            "exam_id": str((exam or {}).get("exam_id") or "").strip(),
            "patient_id": str((exam or {}).get("patient_id") or "").strip(),
        }
        if previous_exam_id and previous_exam_id != self.exam_context["exam_id"]:
            self._clear_for_exam_change()
        if self.exam_context["exam_id"]:
            self.exam_context_label.setText(
                f"当前检查：{self.exam_context['exam_id']}　患者脱敏标识：{self.exam_context['patient_id'] or '未填写'}"
            )
        else:
            self.exam_context_label.setText("当前检查：请先在左侧填写信息并启用检查；未启用检查不能开始分析。")
        self._update_import_availability()

    def _update_import_availability(self) -> None:
        has_exam = bool(self.exam_context.get("exam_id"))
        idle = self.worker is None
        self.choose_button.setEnabled(has_exam and idle)
        self.choose_button.setText("选择内镜图片" if has_exam else "请先建立检查")
        self.start_button.setEnabled(bool(self.image_path and has_exam and idle))

    def _clear_for_exam_change(self) -> None:
        """Never carry a prior exam's image result into a new exam context."""
        self.image_path = ""
        self.result_exam_id = ""
        self.last_result = {}
        self.path_label.setText("请为当前检查选择内镜图片")
        self.original_view.clear("切换检查后请重新选择内镜图片")
        self.annotated_view.clear("切换检查后已清空上一检查的 AI 结果")
        self._enable_result_actions(False)
        self._reset_result()

    def dropEvent(self, event) -> None:  # noqa: N802
        if not self.exam_context.get("exam_id"):
            event.ignore()
            return
        urls = event.mimeData().urls()
        if urls:
            self.set_image(urls[0].toLocalFile())
            event.acceptProposedAction()

    def choose_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择内镜图片",
            "",
            "图片 (*.jpg *.jpeg *.png *.bmp *.webp *.tif *.tiff)",
        )
        if path:
            self.set_image(path)

    def set_image(self, path: str) -> None:
        self.image_path = path
        if not self.original_view.set_image(path):
            self.image_path = ""
            self.start_button.setEnabled(False)
            return
        self.path_label.setText(Path(path).name)
        self._update_import_availability()
        self.annotated_view.clear("点击“开始 AI 分析”")
        self.last_result = {}
        self.result_exam_id = ""
        self._enable_result_actions(False)
        self._reset_result()

    def start_analysis(self) -> None:
        if not self.image_path or self.worker is not None:
            return
        if not self.exam_context.get("exam_id"):
            QMessageBox.information(self, "请先启用检查", "请先在左侧填写患者脱敏标识和检查号并启用检查，再开始分析。")
            return
        self.start_button.setEnabled(False)
        self.choose_button.setEnabled(False)
        self.start_button.setText("正在分析…")
        self.status_badge.setText("图像质量检查中")
        self.status_badge.setStyleSheet("background:#176b93")
        self.advice_text.setPlainText(
            "正在进行图像质量门控；通过后才会加载并调用三个模型，请稍候。"
        )
        self.worker = ImageAnalysisThread(
            self.image_path,
            self.gpu_check.isChecked(),
            self.imgsz_spin.value(),
            self,
        )
        self.worker.result_ready.connect(self._analysis_finished)
        self.worker.failed.connect(self._analysis_failed)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _analysis_finished(self, result: dict) -> None:
        self.last_result = result
        self.result_exam_id = self.exam_context.get("exam_id", "")
        self.analysis_completed.emit(result)
        annotated = result.get("annotated_image", "")
        if annotated:
            self.annotated_view.set_image(annotated)
        else:
            self.annotated_view.clear("本次未生成标注图")
        status = str(result.get("presentation_status") or result.get("status", "ERROR"))
        self.status_badge.setText(
            safe_presentation_text(result.get("status_title") or "无法分析")
        )
        self.status_badge.setStyleSheet(f"background:{status_color(status)}")
        self.trigger_score_label.setText(_format_model_trigger_score(result))
        self.candidate_count_label.setText(str(len(result.get("fused_results") or [])))
        self.priority_label.setText(
            safe_presentation_text(result.get("review_priority") or "--")
        )
        models = sorted(
            {
                str(model)
                for item in result.get("fused_results") or []
                for model in item.get("evidence_models", [])
            }
        )
        model_labels = [EVIDENCE_MODEL_LABELS.get(model, model) for model in models]
        self.evidence_label.setText(
            "AI依据：" + ("、".join(model_labels) if model_labels else "未形成有效区域证据")
        )
        self.risk_notice.setText(
            "复核提示："
            + safe_presentation_text(result.get("risk_notice") or result.get("error") or "--")
        )
        advice = [safe_presentation_text(item) for item in result.get("advice", [])]
        self.advice_text.setPlainText("\n\n".join(advice))
        self._enable_result_actions(bool(result.get("report_path")))
        if result.get("error"):
            QMessageBox.warning(
                self,
                "本次分析未完成",
                f"{result.get('error')}\n\n请重新选择一张清晰的 JPG/PNG 图片再试；如果仍失败，请把这个提示截图发给技术人员。",
            )

    def _analysis_failed(self, message: str) -> None:
        self.status_badge.setText("无法分析")
        self.status_badge.setStyleSheet("background:#991b1b")
        self.advice_text.setPlainText(
            f"本次操作未能完成：{message}\n\n{DISCLAIMER}"
        )
        QMessageBox.warning(
            self,
            "分析未完成",
            "请重新选择一张清晰的 JPG/PNG 图片再试；如果仍失败，请把这个提示截图发给技术人员。",
        )

    def _worker_finished(self) -> None:
        if self.worker is not None:
            self.worker.deleteLater()
        self.worker = None
        self._update_import_availability()
        self.start_button.setText("开始 AI 分析")

    def _enable_result_actions(self, enabled: bool) -> None:
        self.open_report_button.setEnabled(enabled)
        self.export_button.setEnabled(enabled)
        self.review_button.setEnabled(
            bool(
                is_reviewable_result(self.last_result)
                and self.result_exam_id
                and self.result_exam_id == self.exam_context.get("exam_id")
            )
        )
        self.open_folder_button.setEnabled(bool(self.last_result.get("run_dir")))

    def _reset_result(self) -> None:
        self.status_badge.setText("等待分析")
        self.status_badge.setStyleSheet("background:#64748b")
        self.trigger_score_label.setText("--")
        self.priority_label.setText("--")
        self.candidate_count_label.setText("--")
        self.evidence_label.setText("AI依据：--")
        self.risk_notice.setText("复核提示：--")
        self.advice_text.setPlainText("完成分析后，规则化建议将在这里直接显示。")

    def open_report(self) -> None:
        open_local_path(self.last_result.get("report_path", ""), self)

    def open_result_folder(self) -> None:
        open_local_path(self.last_result.get("run_dir", ""), self)

    def export_report(self) -> None:
        source = Path(self.last_result.get("report_path", ""))
        if not source.is_file():
            QMessageBox.warning(self, "无法导出", "本次报告文件不存在。")
            return
        destination, _ = QFileDialog.getSaveFileName(
            self,
            "导出 AI 分析摘要（非正式）",
            source.name,
            "HTML 报告 (*.html)",
        )
        if not destination:
            return
        target = Path(destination)
        if target.suffix.lower() != ".html":
            target = target.with_suffix(".html")
        shutil.copy2(source, target)
        json_source = Path(self.last_result.get("json_path", ""))
        if json_source.is_file():
            shutil.copy2(json_source, target.with_suffix(".json"))
        QMessageBox.information(
            self,
            "导出完成",
            f"AI 分析摘要（非正式）已导出：\n{target}\n\n"
            "同时保存了一份结构化结果文件。该摘要不能替代医生签署的正式复核报告。",
        )

    def _send_review(self) -> None:
        if not self.last_result:
            return
        if not self.result_exam_id or self.result_exam_id != self.exam_context.get("exam_id"):
            QMessageBox.warning(
                self,
                "结果所属检查不一致",
                "当前页面的 AI 结果不属于已启用检查，已禁止送入复核。请重新选择图片并完成分析。",
            )
            return
        self.send_to_review.emit(self.last_result)
