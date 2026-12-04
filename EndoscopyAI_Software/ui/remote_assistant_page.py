from __future__ import annotations

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.remote_review_assistant import (
    RemoteAssistantConfig,
    RemoteReviewError,
    provider_defaults,
)
from .common import DisclaimerBar, GuidePanel, PageTitle


class RemoteAssistantPage(QWidget):
    """In-memory settings for the explicitly requested remote review helper."""

    config_changed = pyqtSignal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config: RemoteAssistantConfig | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 18)
        layout.setSpacing(16)
        layout.addWidget(
            PageTitle(
                "联网 AI 服务",
                "连接后可在报告 OCR 结果页请求脱敏文本复核辅助；本地三模型分析不依赖联网服务。",
            )
        )
        layout.addWidget(
            GuidePanel(
                "使用范围",
                [
                    "填写 API Key 并启用本次会话连接。",
                    "在“新建 / 导入检查”的报告 OCR 结果中，点击“联网 AI 复核辅助”。",
                    "每次发送前都会再次确认；只发送脱敏后的结构化文字摘要。",
                ],
                "不会自动上传原始内镜图、PDF、姓名、患者号或检查号；不会替代医生诊断。",
            )
        )

        panel = QFrame()
        panel.setObjectName("contentPanel")
        form_layout = QVBoxLayout(panel)
        form_layout.setContentsMargins(22, 20, 22, 20)
        form_layout.setSpacing(14)
        form_layout.addWidget(QLabel("连接设置", objectName="panelTitle"))

        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        self.provider = QComboBox()
        self.provider.addItem("DeepSeek（推荐）", "deepseek")
        self.provider.addItem("其他兼容 OpenAI Chat Completions 的服务", "openai_compatible")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("仅保存在当前软件会话内")
        self.base_url = QLineEdit()
        self.base_url.setPlaceholderText("例如 https://api.deepseek.com 或完整 chat/completions 地址")
        self.model = QLineEdit()
        form.addRow("服务商", self.provider)
        form.addRow("API Key", self.api_key)
        form.addRow("接口地址", self.base_url)
        form.addRow("模型名称", self.model)
        form_layout.addLayout(form)

        self.status_label = QLabel("当前未连接联网 AI 服务；本地模型与 OCR 可独立使用。")
        self.status_label.setObjectName("remoteConnectionStatus")
        self.status_label.setWordWrap(True)
        form_layout.addWidget(self.status_label)

        actions = QHBoxLayout()
        self.connect_button = QPushButton("启用本次会话连接")
        self.connect_button.setProperty("primaryAction", True)
        self.connect_button.clicked.connect(self._enable_connection)
        self.clear_button = QPushButton("清除本次连接")
        self.clear_button.setProperty("secondary", True)
        self.clear_button.clicked.connect(self._clear_connection)
        actions.addWidget(self.connect_button)
        actions.addWidget(self.clear_button)
        actions.addStretch(1)
        form_layout.addLayout(actions)
        layout.addWidget(panel)
        layout.addStretch(1)
        layout.addWidget(DisclaimerBar())

        self.provider.currentIndexChanged.connect(self._apply_provider_defaults)
        self._apply_provider_defaults()
        self._set_configured_state(False)

    def current_config(self) -> RemoteAssistantConfig | None:
        return self._config

    def _apply_provider_defaults(self) -> None:
        base_url, model = provider_defaults(str(self.provider.currentData() or ""))
        # Switching from DeepSeek to a custom provider must never retain the
        # previous destination or model name.
        self.base_url.setText(base_url)
        self.model.setText(model)

    def _enable_connection(self) -> None:
        config = RemoteAssistantConfig(
            provider=str(self.provider.currentData() or "openai_compatible"),
            api_key=self.api_key.text(),
            base_url=self.base_url.text(),
            model=self.model.text(),
        )
        try:
            config.endpoint()
        except RemoteReviewError as exc:
            QMessageBox.warning(self, "连接设置不完整", exc.message)
            return
        self._config = config
        self.api_key.clear()
        self._set_configured_state(True)
        self.status_label.setText(
            f"本次会话已配置：{config.provider} / {config.model}。"
            "首次请求时验证服务可用性；如需切换服务，请先清除本次连接。"
        )
        self.status_label.setProperty("connected", True)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        self.config_changed.emit(config)

    def _clear_connection(self) -> None:
        self._config = None
        self.api_key.clear()
        self._set_configured_state(False)
        self.status_label.setText("当前未连接联网 AI 服务；本地模型与 OCR 可独立使用。")
        self.status_label.setProperty("connected", False)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        self.config_changed.emit(None)

    def _set_configured_state(self, configured: bool) -> None:
        """Avoid ambiguous edits after an in-memory destination has been selected."""
        for field in (self.provider, self.api_key, self.base_url, self.model):
            field.setEnabled(not configured)
        self.connect_button.setEnabled(not configured)
        self.clear_button.setEnabled(configured)
