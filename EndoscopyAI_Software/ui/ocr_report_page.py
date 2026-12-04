from __future__ import annotations

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.exam_store import ExamBindingError, ExamStore, hash_payload, sha256_file
from core.ocr_engine import analyze_report, ocr_runtime_status, reanalyze_text, self_test
from core.remote_review_assistant import (
    RemoteAssistantConfig,
    RemoteReviewError,
    build_minimized_evidence,
    provider_defaults,
    request_remote_review,
)
from core.rule_engine import fuse_image_and_report
from core.safety_guard import log_exception
from .common import DisclaimerBar, PageTitle, open_local_path


class OcrThread(QThread):
    result_ready = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, source: str, parent=None) -> None:
        super().__init__(parent)
        self.source = source

    def run(self) -> None:
        try:
            self.result_ready.emit(analyze_report(self.source))
        except Exception as exc:
            log_exception(exc, f"OcrThread source={self.source}")
            self.failed.emit(str(exc))


class OcrSelfTestThread(QThread):
    result_ready = pyqtSignal(dict)
    failed = pyqtSignal(dict)

    def run(self) -> None:
        try:
            self.result_ready.emit(self_test())
        except Exception as exc:
            log_exception(exc, "OcrSelfTestThread")
            self.failed.emit(
                {
                    "ok": False,
                    "code": "OCR_SELF_TEST_THREAD_FAILED",
                    "stage": "inference",
                    "message": "OCR真实自检异常结束，当前组件保持禁用。",
                    "details": {"exception_type": type(exc).__name__},
                }
            )


class RemoteReviewThread(QThread):
    result_ready = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, config: RemoteAssistantConfig, evidence: dict, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self.evidence = evidence

    def run(self) -> None:
        try:
            self.result_ready.emit(request_remote_review(self.config, self.evidence))
        except RemoteReviewError as exc:
            self.failed.emit(exc.message)
        except Exception as exc:
            log_exception(exc, "RemoteReviewThread")
            self.failed.emit("联网辅助请求未完成，未生成任何建议。")


class RemoteReviewConfigDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("联网 AI 复核辅助")
        self.setMinimumWidth(500)
        layout = QVBoxLayout(self)
        notice = QLabel(
            "本功能会把脱敏后的本次检查文字摘要和本地图像 AI 摘要发送给所选服务商，"
            "不会自动上传原始图片、PDF、患者姓名、患者号或检查号。API Key 仅在本次软件打开期间保存在内存中。"
        )
        notice.setWordWrap(True)
        notice.setObjectName("remoteAssistantNotice")
        layout.addWidget(notice)
        form = QFormLayout()
        self.provider = QComboBox()
        self.provider.addItem("DeepSeek（推荐）", "deepseek")
        self.provider.addItem("其他 OpenAI 兼容服务（高级）", "openai_compatible")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("仅本次会话使用，不写入文件")
        self.base_url = QLineEdit()
        self.model = QLineEdit()
        form.addRow("服务商", self.provider)
        form.addRow("API Key", self.api_key)
        self.base_url.setPlaceholderText("API 根地址或完整 chat/completions 地址")
        form.addRow("接口地址", self.base_url)
        form.addRow("模型名称", self.model)
        layout.addLayout(form)
        self.consent = QCheckBox("我已确认可以发送上述脱敏摘要，并会对联网结果进行医生复核。")
        layout.addWidget(self.consent)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Ok)
        buttons.button(QDialogButtonBox.Ok).setText("生成复核辅助")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.provider.currentIndexChanged.connect(self._apply_provider_defaults)
        self._apply_provider_defaults()

    def _apply_provider_defaults(self) -> None:
        provider = str(self.provider.currentData() or "")
        base_url, model = provider_defaults(provider)
        is_deepseek = provider == "deepseek"
        self.base_url.setEnabled(not is_deepseek)
        self.model.setEnabled(not is_deepseek)
        self.base_url.setText(base_url)
        self.model.setText(model)

    def _accept_if_valid(self) -> None:
        if not self.api_key.text().strip():
            QMessageBox.warning(self, "缺少 API Key", "请填写 API Key；该 Key 不会写入本地文件。")
            return
        if not self.consent.isChecked():
            QMessageBox.warning(self, "需要确认", "请先确认可发送脱敏摘要并由医生复核联网结果。")
            return
        self.accept()

    def config(self) -> RemoteAssistantConfig:
        return RemoteAssistantConfig(
            provider=str(self.provider.currentData() or "openai_compatible"),
            api_key=self.api_key.text(),
            base_url=self.base_url.text(),
            model=self.model.text(),
        )


class OcrReportPage(QWidget):
    image_binding_requested = pyqtSignal()
    send_to_review = pyqtSignal(dict)
    material_completed = pyqtSignal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        store: ExamStore | None = None,
        auto_self_test: bool = True,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.exam_id = ""
        self.patient_id = ""
        self.exam_info_hash = ""
        self.source = ""
        self.ocr_document_id = ""
        self.ocr_source_hash = ""
        self.last_result: dict = {}
        self.remote_config: RemoteAssistantConfig | None = None
        self.remote_assistant_result: dict = {}
        self.image_result: dict = {}
        self.image_binding: dict = {}
        self.fusion_confirmation: dict = {}
        self._candidate_exam_id = ""
        self.worker: OcrThread | None = None
        self.self_test_worker: OcrSelfTestThread | None = None
        self.remote_worker: RemoteReviewThread | None = None
        self.ocr_runtime = ocr_runtime_status()
        self.ocr_self_test_result: dict = {}
        self._ocr_self_test_passed = False
        self._ocr_self_test_timed_out = False
        self.self_test_timeout = QTimer(self)
        self.self_test_timeout.setSingleShot(True)
        self.self_test_timeout.timeout.connect(self._ocr_self_test_timeout)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setObjectName("ocrPageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("ocrPageBody")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 22, 24, 14)
        layout.setSpacing(14)
        layout.addWidget(
            PageTitle(
                "报告识别（OCR）",
                "识别报告截图或 PDF，允许人工校正原文后重新提取结构化字段。",
            )
        )
        self.binding_panel = QFrame()
        self.binding_panel.setObjectName("contentPanel")
        binding_layout = QHBoxLayout(self.binding_panel)
        binding_layout.setContentsMargins(14, 12, 14, 12)
        self.context_label = QLabel("当前未启用检查；可单独识别报告文字。")
        self.context_label.setWordWrap(True)
        self.binding_label = QLabel("图像结果未关联")
        self.binding_label.setWordWrap(True)
        self.bind_image_button = QPushButton("确认关联当前图像结果")
        self.bind_image_button.setProperty("secondary", True)
        self.bind_image_button.setEnabled(False)
        self.bind_image_button.setToolTip(
            "仅当图像 AI 运行和当前 OCR 报告都已绑定同一检查时才能确认。"
        )
        self.bind_image_button.clicked.connect(self._request_image_binding)
        binding_layout.addWidget(self.context_label, 2)
        binding_layout.addWidget(self.binding_label, 1)
        binding_layout.addWidget(self.bind_image_button)
        layout.addWidget(self.binding_panel)
        self.context_label.setStyleSheet(
            "color:#14532d;font-weight:700;"
            if self.exam_id
            else "background:#fff7e8;border:1px solid #e8c98d;border-radius:4px;padding:7px;color:#7a4300;font-weight:700;"
        )
        self.binding_panel.setVisible(True)

        toolbar = QFrame()
        toolbar.setObjectName("contentPanel")
        tools = QVBoxLayout(toolbar)
        tools.setContentsMargins(14, 12, 14, 12)
        tools.setSpacing(8)
        self.workflow_label = QLabel("操作流程：1 上传报告单 → 2 开始识别文字")
        self.workflow_label.setObjectName("ocrWorkflow")
        self.workflow_label.setStyleSheet("color:#174f6b;font-weight:700;")
        tools.addWidget(self.workflow_label)
        primary_row = QHBoxLayout()
        self.choose_button = QPushButton("上传报告单")
        self.choose_button.setProperty("primaryAction", True)
        self.choose_button.setMinimumWidth(142)
        self.choose_button.clicked.connect(self.choose_source)
        self.ocr_button = QPushButton("开始识别文字")
        self.ocr_button.setProperty("primaryAction", True)
        self.ocr_button.setEnabled(False)
        self.ocr_button.clicked.connect(self.start_ocr)
        primary_row.addWidget(self.choose_button)
        primary_row.addWidget(self.ocr_button)
        primary_row.addStretch(1)
        tools.addLayout(primary_row)

        detail_row = QHBoxLayout()
        self.reanalyze_button = QPushButton("根据文字重新生成建议")
        self.reanalyze_button.setProperty("secondary", True)
        self.reanalyze_button.setVisible(False)
        self.reanalyze_button.setEnabled(False)
        self.reanalyze_button.clicked.connect(self.reanalyze)
        self.path_label = QLabel("尚未选择文件")
        self.path_label.setWordWrap(True)
        detail_row.addWidget(self.path_label, 1)
        detail_row.addWidget(self.reanalyze_button)
        tools.addLayout(detail_row)
        layout.addWidget(toolbar)

        self.ocr_runtime_label = QLabel()
        self.ocr_runtime_label.setWordWrap(True)
        self.ocr_runtime_label.setObjectName("ocrRuntimeStatus")
        layout.addWidget(self.ocr_runtime_label)
        self._apply_ocr_runtime_status()
        if auto_self_test and self.ocr_runtime.get("ok"):
            QTimer.singleShot(0, self._start_ocr_self_test)

        self.content_splitter = QSplitter(Qt.Horizontal)
        self.content_splitter.setChildrenCollapsible(False)
        self._ocr_panels_stacked = False
        raw_panel = QFrame()
        raw_panel.setObjectName("contentPanel")
        raw_layout = QVBoxLayout(raw_panel)
        raw_layout.setContentsMargins(12, 12, 12, 12)
        raw_layout.addWidget(QLabel("识别出的报告文字（可人工修改/粘贴）", objectName="panelTitle"))
        self.raw_text = QPlainTextEdit()
        self.raw_text.setPlaceholderText(
            "OCR 文字会显示在这里。识别不准时可直接修改；识别失败时也可以把报告文字粘贴到这里，再点击“根据文字重新生成建议”。"
        )
        self.raw_text.textChanged.connect(self._refresh_workflow_actions)
        raw_layout.addWidget(self.raw_text)
        self.content_splitter.addWidget(raw_panel)

        result_panel = QFrame()
        result_panel.setObjectName("contentPanel")
        result_layout = QVBoxLayout(result_panel)
        result_layout.setContentsMargins(12, 12, 12, 12)
        result_layout.addWidget(QLabel("结构化结果和建议", objectName="panelTitle"))
        self.summary_label = QLabel("上传报告单或粘贴文字后，这里会显示复核等级和建议摘要。")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(
            "background:#eef7fb;border:1px solid #c7dbe8;border-radius:5px;"
            "padding:10px;color:#123b5d;font-weight:700;"
        )
        result_layout.addWidget(self.summary_label)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["字段", "内容"])
        self.tree.header().setStretchLastSection(True)
        result_layout.addWidget(self.tree, 1)
        self.status_label = QLabel("尚未分析")
        self.status_label.setWordWrap(True)
        result_layout.addWidget(self.status_label)
        result_actions = QHBoxLayout()
        self.review_button = QPushButton("进入医生复核")
        self.review_button.setProperty("primaryAction", True)
        self.review_button.setEnabled(False)
        self.review_button.clicked.connect(self._send_bound_result_to_review)
        result_actions.addWidget(self.review_button)
        self.open_json_button = QPushButton("打开结构化结果文件")
        self.open_json_button.setProperty("secondary", True)
        self.open_json_button.setEnabled(False)
        self.open_json_button.clicked.connect(self.open_json)
        result_actions.addWidget(self.open_json_button)
        self.remote_assistant_button = QPushButton("联网 AI 复核辅助")
        self.remote_assistant_button.setProperty("secondary", True)
        self.remote_assistant_button.setToolTip("仅发送脱敏文字摘要和本地图像 AI 摘要；不会自动上传原图或报告文件。")
        self.remote_assistant_button.setEnabled(False)
        self.remote_assistant_button.clicked.connect(self.start_remote_review)
        result_actions.addWidget(self.remote_assistant_button)
        result_actions.addStretch(1)
        result_layout.addLayout(result_actions)
        self.content_splitter.addWidget(result_panel)
        self.content_splitter.setSizes([620, 620])
        layout.addWidget(self.content_splitter, 1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        outer.addWidget(DisclaimerBar())
        self._refresh_workflow_actions()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not hasattr(self, "content_splitter"):
            return
        # Keep source text and structured results comparable at common 980px workstations.
        stacked = self.width() < 980
        if stacked != self._ocr_panels_stacked:
            self._ocr_panels_stacked = stacked
            self.content_splitter.setOrientation(Qt.Vertical if stacked else Qt.Horizontal)
            self.content_splitter.setSizes([620, 620])

    @property
    def has_report_binding(self) -> bool:
        return bool(self.exam_id and self.ocr_document_id and self.ocr_source_hash)

    @property
    def ocr_ready(self) -> bool:
        return bool(self.ocr_runtime.get("ok") and self._ocr_self_test_passed)

    @property
    def has_report_text(self) -> bool:
        return bool(self.raw_text.toPlainText().strip())

    def _refresh_workflow_actions(self) -> None:
        """Reveal follow-up actions only after their required input is present."""
        has_text = self.has_report_text
        can_bind_image = bool(
            has_text
            and self.has_report_binding
            and self._candidate_exam_id
            and self._candidate_exam_id == self.exam_id
            and not self.image_binding
        )
        self.reanalyze_button.setVisible(has_text)
        self.reanalyze_button.setEnabled(has_text)
        self.bind_image_button.setVisible(can_bind_image)
        self.bind_image_button.setEnabled(can_bind_image)
        self.binding_label.setVisible(bool(self.image_result) or can_bind_image)
        # OCR can be used independently. Do not lead with image-fusion controls
        # until a same-exam image candidate or an established binding exists.
        self.binding_panel.setVisible(
            bool(self.image_binding or self.image_result or self._candidate_exam_id)
        )

        if can_bind_image:
            self.workflow_label.setText("操作流程：4 确认关联当前图像结果")
        elif self.image_binding:
            self.workflow_label.setText("操作流程：图像结果已关联，可进入医生复核")
        elif has_text:
            self.workflow_label.setText("操作流程：3 核对或粘贴文字 → 根据文字重新生成建议")
        elif self.source:
            self.workflow_label.setText("操作流程：已上传报告单 → 2 开始识别文字")
        else:
            self.workflow_label.setText("操作流程：1 上传报告单 → 2 开始识别文字")

    def _apply_ocr_runtime_status(self) -> None:
        if self.ocr_ready:
            self.ocr_runtime_label.setText(
                "OCR组件：真实识别自检已通过，可识别报告图片和扫描版 PDF。"
            )
            self.ocr_runtime_label.setStyleSheet(
                "background:#edf8f1;border:1px solid #b8ddc5;border-radius:5px;"
                "padding:8px 10px;color:#14532d;font-weight:700;"
            )
        elif self.ocr_runtime.get("ok") and not self.ocr_self_test_result:
            self.ocr_runtime_label.setText(
                "OCR组件：正在执行真实识别自检，完成前不会启动报告识别。"
            )
            self.ocr_runtime_label.setStyleSheet(
                "background:#eef6fb;border:1px solid #b9d7e8;border-radius:5px;"
                "padding:8px 10px;color:#174f6b;font-weight:700;"
            )
        else:
            status = self.ocr_self_test_result or self.ocr_runtime
            message = str(status.get("message") or "OCR组件未通过运行检查。")
            self.ocr_runtime_label.setText(
                f"OCR组件：暂不可用。{message} "
                "仍可在下方粘贴报告文字并生成结构化复核提示。"
            )
            self.ocr_runtime_label.setStyleSheet(
                "background:#fff7e8;border:1px solid #e8c98d;border-radius:5px;"
                "padding:8px 10px;color:#7a4300;font-weight:700;"
            )
        self.ocr_button.setEnabled(bool(self.source) and self.ocr_ready)

    def _start_ocr_self_test(self) -> None:
        if (
            not self.ocr_runtime.get("ok")
            or self.self_test_worker is not None
            or self._ocr_self_test_passed
        ):
            return
        self.ocr_self_test_result = {}
        self._ocr_self_test_timed_out = False
        self._apply_ocr_runtime_status()
        self.self_test_worker = OcrSelfTestThread(self)
        self.self_test_worker.result_ready.connect(self._ocr_self_test_finished)
        self.self_test_worker.failed.connect(self._ocr_self_test_finished)
        self.self_test_worker.finished.connect(self._ocr_self_test_worker_finished)
        self.self_test_timeout.start(120000)
        self.self_test_worker.start()

    def _ocr_self_test_finished(self, result: dict) -> None:
        if self._ocr_self_test_timed_out:
            return
        self.self_test_timeout.stop()
        self.ocr_self_test_result = dict(result or {})
        self._ocr_self_test_passed = bool(self.ocr_self_test_result.get("ok"))
        self._apply_ocr_runtime_status()

    def _ocr_self_test_timeout(self) -> None:
        self._ocr_self_test_timed_out = True
        self._ocr_self_test_passed = False
        self.ocr_self_test_result = {
            "ok": False,
            "code": "OCR_SELF_TEST_TIMEOUT",
            "stage": "inference",
            "message": "OCR真实自检超过120秒，当前组件保持禁用；请查看错误日志。",
        }
        self._apply_ocr_runtime_status()

    def _ocr_self_test_worker_finished(self) -> None:
        self.self_test_timeout.stop()
        if self.self_test_worker is not None:
            self.self_test_worker.deleteLater()
        self.self_test_worker = None

    def set_exam_context(
        self,
        exam_id: str,
        patient_id: str,
        exam_info_hash: str,
    ) -> None:
        if self.worker is not None:
            raise ExamBindingError(
                "TASK_RUNNING",
                "OCR识别正在运行，不能切换检查；请等待当前任务结束。",
            )
        next_context = (
            str(exam_id or "").strip(),
            str(patient_id or "").strip(),
            str(exam_info_hash or "").strip(),
        )
        current_context = (self.exam_id, self.patient_id, self.exam_info_hash)
        if next_context != current_context:
            self._reset_report_state("检查已切换，旧报告和图像关联已清空。")
            self._candidate_exam_id = ""
        self.exam_id, self.patient_id, self.exam_info_hash = next_context
        if self.exam_id:
            self.context_label.setText(
                f"当前检查：{self.exam_id}　患者脱敏标识：{self.patient_id}"
            )
        else:
            self.context_label.setText(
                "当前为临时文字分析：不能进入正式报告，也不能与内镜图像融合。"
            )
        self.binding_panel.setVisible(True)
        self.context_label.setStyleSheet(
            "color:#14532d;font-weight:700;"
            if self.exam_id
            else "background:#fff7e8;border:1px solid #e8c98d;border-radius:4px;padding:7px;color:#7a4300;font-weight:700;"
        )
        self._update_bind_button()

    def clear_exam_context(self, reason: str = "当前检查已清除。") -> None:
        self.set_exam_context("", "", "")
        self.status_label.setText(reason)

    def set_image_candidate_available(self, available: bool, exam_id: str = "") -> None:
        self._candidate_exam_id = str(exam_id or "").strip() if available else ""
        self.binding_panel.setVisible(True)
        if not self.image_result:
            self.binding_label.setText(
                "有同检查图像结果待确认"
                if self._candidate_exam_id == self.exam_id and self.exam_id
                else "图像结果未关联"
            )
        self._update_bind_button()

    def reject_image_candidate(self, reason: str) -> None:
        self._candidate_exam_id = ""
        self.clear_image_binding(reason, refresh=True)
        self.binding_label.setText(reason)

    def _update_bind_button(self) -> None:
        self._refresh_workflow_actions()

    def _update_review_action(self) -> None:
        ready = bool(
            self.last_result
            and self.image_result
            and self.has_report_binding
            and self.fusion_confirmation
            and self.image_binding.get("exam_id") == self.exam_id
        )
        self.review_button.setEnabled(ready)
        self.review_button.setToolTip(
            "图像和报告已确认属于同一次检查，可进入医生复核。"
            if ready
            else "请先启用检查、完成报告文字分析，并确认关联同一次检查的图像结果。"
        )

    def _send_bound_result_to_review(self) -> None:
        self._update_review_action()
        if not self.review_button.isEnabled():
            QMessageBox.information(
                self,
                "尚不能进入医生复核",
                "请先启用检查、完成报告文字分析，并确认关联同一次检查的图像结果。",
            )
            return
        self.send_to_review.emit(dict(self.image_result))

    def _request_image_binding(self) -> None:
        if not self.exam_id:
            self._show_binding_block("请先在左侧启用检查，再关联图像结果。")
            return
        if not self.has_report_binding:
            self._show_binding_block("当前报告尚未绑定检查，请先选择报告。")
            return
        if self._candidate_exam_id != self.exam_id:
            self._show_binding_block(
                "当前图像结果未绑定本次检查，可能属于其他患者；请在正确检查下重新分析图像。"
            )
            return
        self.image_binding_requested.emit()

    def bind_image_result(
        self,
        result: dict,
        *,
        exam_id: str,
        media_id: str,
        ai_run_id: str,
        source_hash: str,
        exam_info_hash: str,
        confirmed_by: str = "local-ui-user",
    ) -> bool:
        if self.store is None:
            self._show_binding_block("检查级数据库不可用，已禁止图像与报告融合。")
            return False
        if exam_id != self.exam_id:
            self._show_binding_block(
                "图像结果与当前OCR报告不是同一次检查，可能涉及不同患者，已禁止融合。"
            )
            return False
        if not self.has_report_binding:
            self._show_binding_block("OCR报告尚未绑定当前检查，已禁止融合。")
            return False
        try:
            ai_run = self.store.get_ai_run(ai_run_id)
            if ai_run["media_id"] != media_id:
                raise ExamBindingError(
                    "IMAGE_UNBOUND",
                    "AI运行记录与当前图像资料不一致，已禁止融合。",
                )
            if ai_run["result_hash"] != hash_payload(dict(result or {})):
                raise ExamBindingError(
                    "AI_RESULT_HASH_MISMATCH",
                    "AI结果内容与入库记录不一致，结果可能已被改写，已禁止融合。",
                )
            confirmation = self.store.confirm_fusion(
                self.exam_id,
                ai_run_id,
                self.ocr_document_id,
                media_source_hash=source_hash,
                document_source_hash=self.ocr_source_hash,
                exam_info_hash=exam_info_hash,
                confirmed_by=confirmed_by,
                confirmation={"ui_action": "explicit-bind-button"},
            )
        except ExamBindingError as exc:
            self._show_binding_block(str(exc))
            return False
        self.image_result = dict(result or {})
        self.image_binding = {
            "exam_id": exam_id,
            "media_id": media_id,
            "ai_run_id": ai_run_id,
            "source_hash": source_hash,
            "exam_info_hash": exam_info_hash,
        }
        self.fusion_confirmation = confirmation
        self.binding_label.setText(f"已确认关联检查 {exam_id}")
        self._update_bind_button()
        if self.last_result:
            self._display(self.last_result, revalidate=False)
        else:
            self.status_label.setText("图像与报告关联已确认；完成OCR后才会显示融合结果。")
        return True

    def clear_image_binding(self, reason: str = "", *, refresh: bool = True) -> None:
        self.image_result = {}
        self.image_binding = {}
        self.fusion_confirmation = {}
        self.binding_label.setText("图像结果未关联")
        self._update_bind_button()
        self._update_review_action()
        if refresh and self.last_result:
            self._display(self.last_result)
        if reason:
            self.status_label.setText(reason)

    def _reset_report_state(self, reason: str) -> None:
        self.source = ""
        self.ocr_document_id = ""
        self.ocr_source_hash = ""
        self.last_result = {}
        self.remote_assistant_result = {}
        self.raw_text.clear()
        self.tree.clear()
        self.path_label.setText("尚未选择文件")
        self.ocr_button.setEnabled(False)
        self.open_json_button.setEnabled(False)
        self.remote_assistant_button.setEnabled(False)
        self.review_button.setEnabled(False)
        self.summary_label.setText("上传报告单或粘贴文字后，这里会显示复核等级和建议摘要。")
        self.clear_image_binding(refresh=False)
        self.status_label.setText(reason)
        self._refresh_workflow_actions()

    def _show_binding_block(self, message: str) -> None:
        self.binding_panel.setVisible(True)
        self.binding_label.setText(f"融合已阻断：{message}")
        self.status_label.setText(f"融合已阻断：{message}")
        QMessageBox.warning(self, "检查关联不一致", message)

    def _persist_ocr_result(
        self,
        text: str,
        result: dict,
        *,
        source: str,
        status: str | None = None,
    ) -> None:
        """Persist only exam-bound OCR; standalone OCR remains usable without a case."""
        if self.store is None or not self.ocr_document_id:
            return
        try:
            self.store.update_ocr_result(
                self.ocr_document_id,
                text,
                status=status,
                metadata={"result_hash": hash_payload(result), "source": source},
                actor="local-ui-user",
            )
        except Exception as exc:
            log_exception(exc, "OcrReportPage._persist_ocr_result")
            self.status_label.setText(
                "文字分析已完成，但本地归档暂未保存；可先打开结构化结果文件留存。"
            )

    def _notify_material_completed(self, result: dict) -> None:
        if self.has_report_binding and result and not result.get("error"):
            self.material_completed.emit()

    def choose_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择内镜报告",
            "",
            "报告文件 (*.jpg *.jpeg *.png *.bmp *.webp *.tif *.tiff *.pdf)",
        )
        if path:
            try:
                source_hash = sha256_file(path)
                document = None
                if self.store is not None and self.exam_id:
                    document = self.store.register_ocr_document(
                        self.exam_id,
                        source_path=path,
                        source_hash=source_hash,
                        exam_info_hash=self.exam_info_hash,
                        metadata={"source_type": "uploaded_report"},
                        actor="local-ui-user",
                    )
            except ExamBindingError as exc:
                self._show_binding_block(str(exc))
                return
            except OSError:
                self.status_label.setText("无法读取所选报告文件，请重新选择文件后再试。")
                QMessageBox.warning(self, "报告无法读取", "无法读取所选报告文件，请重新选择文件后再试。")
                return
            self._reset_report_state("已选择新报告，旧图像关联已清空，请重新确认关联。")
            self.source = path
            self.ocr_source_hash = source_hash
            if document is not None:
                self.ocr_document_id = document["ocr_document_id"]
                self.ocr_source_hash = document["source_hash"]
                self.path_label.setText(path)
            else:
                self.path_label.setText(f"{path}（单独 OCR）")
                self.status_label.setText(
                    "报告已导入，可直接识别或人工粘贴文字；如需与图像融合，请先启用检查后重新导入。"
                )
            self.ocr_button.setEnabled(self.ocr_ready)
            if not self.ocr_ready:
                self.status_label.setText(
                    "报告已导入，但 OCR 组件暂不可用；请把报告文字粘贴到左侧后重新分析。"
                )
            self._refresh_workflow_actions()

    def start_ocr(self) -> None:
        if not self.source or self.worker is not None:
            return
        if not self.ocr_ready:
            self.status_label.setText(
                "OCR 组件未通过运行检查，未启动识别；可直接粘贴报告文字后重新分析。"
            )
            return
        try:
            if self.ocr_source_hash and sha256_file(self.source) != self.ocr_source_hash:
                raise ExamBindingError(
                    "SOURCE_HASH_MISMATCH",
                    "报告文件在选择后发生变化，来源哈希不匹配，请重新选择报告。",
                )
        except ExamBindingError as exc:
            self._show_binding_block(str(exc))
            return
        except OSError:
            self.status_label.setText("报告文件无法读取，可能已被移动或替换，请重新选择。")
            QMessageBox.warning(self, "报告无法读取", "报告文件无法读取，请重新选择后再试。")
            return
        self.ocr_button.setEnabled(False)
        self.choose_button.setEnabled(False)
        self.ocr_button.setText("正在识别...")
        self.status_label.setText("正在识别报告文字，首次加载 OCR 组件可能需要一些时间。")
        self.worker = OcrThread(self.source, self)
        self.worker.result_ready.connect(self._finished)
        self.worker.failed.connect(self._failed)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def reanalyze(self) -> None:
        text = self.raw_text.toPlainText()
        if not text.strip():
            QMessageBox.information(self, "没有报告文字", "请先选择报告或粘贴报告文字。")
            return
        if not self.ocr_document_id and self.store is not None and self.exam_id:
            try:
                document = self.store.register_ocr_document(
                    self.exam_id,
                    source_hash=hash_payload({"manual_report_text": text}),
                    exam_info_hash=self.exam_info_hash,
                    metadata={"source_type": "manual_text"},
                    actor="local-ui-user",
                )
            except ExamBindingError as exc:
                self._show_binding_block(str(exc))
                return
            self.clear_image_binding(
                "已建立新的人工报告文本，旧图像关联已清空，请重新确认关联。",
                refresh=False,
            )
            self.ocr_document_id = document["ocr_document_id"]
            self.ocr_source_hash = document["source_hash"]
            self.path_label.setText("人工录入报告文字")
            self._update_bind_button()
        try:
            result = reanalyze_text(text, source=self.source or "人工校正文本")
        except Exception as exc:
            log_exception(exc, "OcrReportPage.reanalyze")
            self.status_label.setText("未能根据当前文字生成建议，请检查文字后重试。")
            QMessageBox.warning(
                self,
                "文字分析未完成",
                "未能根据当前文字生成建议，请检查文字后重试；原始文字已保留。",
            )
            return
        self._persist_ocr_result(text, result, source="manual_reanalysis")
        self.last_result = result
        self.remote_assistant_result = {}
        self._display(result)
        self.open_json_button.setEnabled(bool(result.get("json_path")))
        self._notify_material_completed(result)

    def _finished(self, result: dict) -> None:
        self.last_result = result
        self.remote_assistant_result = {}
        raw_text = str(result.get("raw_text") or "")
        self.raw_text.setPlainText(raw_text)
        self._persist_ocr_result(
            raw_text,
            result,
            source="ocr",
            status="failed" if result.get("error") else "analyzed",
        )
        self._display(result)
        self.open_json_button.setEnabled(bool(result.get("json_path")))
        self._notify_material_completed(result)
        if result.get("error"):
            QMessageBox.warning(
                self,
                "OCR 未完成",
                f"{result['error']}\n\n"
                "可直接把报告中的“检查所见、诊断意见、病理和建议”输入左侧后重新分析。",
            )

    def start_remote_review(self) -> None:
        if self.remote_worker is not None:
            return
        if not self.last_result or not self.raw_text.toPlainText().strip():
            QMessageBox.information(self, "缺少本次检查资料", "请先完成报告文字识别或人工校正后再使用联网辅助。")
            return
        config = self.remote_config
        if config is None:
            dialog = RemoteReviewConfigDialog(self)
            if dialog.exec_() != QDialog.Accepted:
                return
            config = dialog.config()
        else:
            confirmation = QMessageBox.question(
                self,
                "确认发送脱敏摘要",
                "将向已连接服务发送本次检查的脱敏结构化文字摘要和本地图像 AI 摘要。\n"
                "不会自动发送原始图片、PDF、姓名、患者号或检查号。\n\n"
                "联网内容仅用于医生复核辅助，是否继续？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if confirmation != QMessageBox.Yes:
                return
        try:
            evidence = build_minimized_evidence(
                self.last_result,
                self.image_result or None,
                sensitive_values=(self.patient_id, self.exam_id),
            )
            if not evidence.get("report"):
                raise RemoteReviewError("REMOTE_EVIDENCE_EMPTY", "未提取到可发送的脱敏检查字段，请先人工校正报告文字。")
            config.endpoint()
        except RemoteReviewError as exc:
            QMessageBox.warning(self, "联网辅助未启动", exc.message)
            return
        self.remote_assistant_button.setEnabled(False)
        self.remote_assistant_button.setText("正在生成复核辅助...")
        self.status_label.setText("正在生成联网复核辅助，仅发送脱敏摘要；请勿关闭当前页面。")
        self.remote_worker = RemoteReviewThread(config, evidence, self)
        self.remote_worker.result_ready.connect(self._remote_review_finished)
        self.remote_worker.failed.connect(self._remote_review_failed)
        self.remote_worker.finished.connect(self._remote_review_worker_finished)
        self.remote_worker.start()

    def set_remote_assistant_config(self, config: RemoteAssistantConfig | None) -> None:
        """Keep credentials in memory only and make the OCR entry self-explanatory."""
        self.remote_config = config
        if config is None:
            self.remote_assistant_button.setText("联网 AI 复核辅助")
            self.remote_assistant_button.setToolTip(
                "可在左侧“AI 服务”连接 DeepSeek 或兼容服务；仅发送脱敏文字摘要。"
            )
        else:
            self.remote_assistant_button.setText("使用已连接 AI 复核")
            self.remote_assistant_button.setToolTip(
                f"已连接 {config.provider} / {config.model}；每次发送前仍需确认脱敏范围。"
            )

    def _remote_review_finished(self, result: dict) -> None:
        self.remote_assistant_result = dict(result or {})
        self._display(self.last_result)
        self.status_label.setText("联网复核辅助已生成；请逐项由医生核对后再写入正式复核意见。")

    def _remote_review_failed(self, message: str) -> None:
        self.remote_assistant_result = {}
        self.status_label.setText("联网辅助未完成，原有本地规则建议未改变。")
        QMessageBox.warning(self, "联网辅助未完成", message)

    def _remote_review_worker_finished(self) -> None:
        if self.remote_worker is not None:
            self.remote_worker.deleteLater()
        self.remote_worker = None
        self.remote_assistant_button.setText(
            "使用已连接 AI 复核" if self.remote_config is not None else "联网 AI 复核辅助"
        )
        self.remote_assistant_button.setEnabled(bool(self.last_result))

    def _display(self, result: dict, *, revalidate: bool = True) -> None:
        self.tree.clear()
        fields_node = QTreeWidgetItem(["结构化字段", ""])
        for key, value in (result.get("fields") or {}).items():
            fields_node.addChild(QTreeWidgetItem([str(key), str(value or "未提取")]))
        self.tree.addTopLevelItem(fields_node)
        terms_node = QTreeWidgetItem(["命中关键词", ""])
        for scene, terms in (result.get("extracted_terms") or {}).items():
            terms_node.addChild(QTreeWidgetItem([str(scene), "、".join(terms)]))
        self.tree.addTopLevelItem(terms_node)
        negated_node = QTreeWidgetItem(["否定语境关键词", ""])
        for scene, terms in (result.get("negated_terms") or {}).items():
            negated_node.addChild(QTreeWidgetItem([str(scene), "、".join(terms)]))
        self.tree.addTopLevelItem(negated_node)
        evidence_node = QTreeWidgetItem(["本次个案依据", ""])
        evidence = result.get("case_evidence") or {}
        evidence_labels = {
            "locations": "部位",
            "sizes": "尺寸",
            "grades": "分级/分期",
            "actions": "已记录处置",
            "counts": "数量描述",
        }
        for key, label in evidence_labels.items():
            values = evidence.get(key) or []
            if key == "sizes":
                rendered = "、".join(str(item.get("text") or "") for item in values)
            else:
                rendered = "、".join(str(item) for item in values)
            evidence_node.addChild(QTreeWidgetItem([label, rendered or "未提取"]))
        self.tree.addTopLevelItem(evidence_node)
        advice_node = QTreeWidgetItem(["规则化建议", ""])
        for item in result.get("report_suggestion") or []:
            advice_node.addChild(QTreeWidgetItem(["建议", str(item)]))
        self.tree.addTopLevelItem(advice_node)
        if self.remote_assistant_result:
            remote_node = QTreeWidgetItem(["联网 AI 复核辅助（需医生确认）", ""])
            remote_node.addChild(
                QTreeWidgetItem(
                    ["摘要", str(self.remote_assistant_result.get("review_summary") or "未生成摘要")]
                )
            )
            remote_labels = {
                "review_focus": "建议重点复核",
                "questions_for_clinician": "建议由医生确认",
                "urgent_signs": "可能危险信号",
                "data_gaps": "资料缺口",
            }
            for key, label in remote_labels.items():
                values = self.remote_assistant_result.get(key) or []
                for value in values:
                    remote_node.addChild(QTreeWidgetItem([label, str(value)]))
            remote_node.addChild(
                QTreeWidgetItem(["使用提示", str(self.remote_assistant_result.get("notice") or "")])
            )
            self.tree.addTopLevelItem(remote_node)
        fusion: dict = {}
        fusion_note = ""
        if self.image_result:
            try:
                if self.store is None or not self.image_binding:
                    raise ExamBindingError(
                        "IMAGE_UNBOUND",
                        "图像结果没有完整的检查级绑定信息，已禁止融合。",
                    )
                if revalidate:
                    ai_run = self.store.get_ai_run(self.image_binding["ai_run_id"])
                    if ai_run["result_hash"] != hash_payload(self.image_result):
                        raise ExamBindingError(
                            "AI_RESULT_HASH_MISMATCH",
                            "AI结果内容与入库记录不一致，已禁止融合。",
                        )
                    self.fusion_confirmation = self.store.confirm_fusion(
                        self.exam_id,
                        self.image_binding["ai_run_id"],
                        self.ocr_document_id,
                        media_source_hash=self.image_binding["source_hash"],
                        document_source_hash=self.ocr_source_hash,
                        exam_info_hash=self.image_binding["exam_info_hash"],
                        confirmed_by="local-ui-user",
                        confirmation={"ui_action": "fusion-time-revalidation"},
                    )
                if not self.fusion_confirmation:
                    raise ExamBindingError(
                        "CONFIRMATION_MISSING",
                        "未找到本次图像与报告的关联确认记录，已禁止融合。",
                    )
                fusion = fuse_image_and_report(self.image_result, result)
                self.binding_label.setText(f"已确认关联检查 {self.exam_id}")
                fusion_note = "\n图像与报告已通过同检查及来源哈希校验。"
            except (ExamBindingError, KeyError) as exc:
                message = str(exc) if isinstance(exc, ExamBindingError) else "图像绑定字段不完整，已禁止融合。"
                self.fusion_confirmation = {}
                self.binding_label.setText(f"融合已阻断：{message}")
                fusion_note = f"\n融合已阻断：{message}"
                self.tree.addTopLevelItem(QTreeWidgetItem(["图像与报告融合", message]))
        if fusion:
            self.tree.addTopLevelItem(
                QTreeWidgetItem(["图像与报告一致性", fusion["consistency"]])
            )
        self.tree.expandAll()
        self.tree.resizeColumnToContents(0)
        suggestions = result.get("report_suggestion") or []
        self.summary_label.setText(
            f"复核等级：{result.get('risk_level', '--')}　"
            f"识别场景：{result.get('disease_scene', '--')}　"
            f"建议数量：{len(suggestions)} 条"
        )
        self.status_label.setText(
            f"场景：{result.get('disease_scene', '--')}　"
            f"复核等级：{result.get('risk_level', '--')}\n"
            "OCR 文字必须由人工核对，结构化结果不能直接作为医学结论。"
            f"{fusion_note}"
        )
        if self.remote_worker is None:
            self.remote_assistant_button.setEnabled(bool(result))
        self._update_review_action()

    def _failed(self, message: str) -> None:
        self.status_label.setText("报告单识别未完成，可直接把报告文字粘贴到左侧后重新生成建议。")
        QMessageBox.warning(
            self,
            "报告单识别未完成",
            f"{message}\n\n可以把报告里的“检查所见、诊断意见、建议”粘贴到左侧，再点击“根据文字重新生成建议”。",
        )

    def _worker_finished(self) -> None:
        if self.worker is not None:
            self.worker.deleteLater()
        self.worker = None
        self.choose_button.setEnabled(True)
        self.ocr_button.setEnabled(bool(self.source) and self.ocr_ready)
        self.ocr_button.setText("开始识别文字")

    def open_json(self) -> None:
        open_local_path(self.last_result.get("json_path", ""), self)
