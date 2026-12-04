from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.model_evaluation import latest_batch_summary, load_validation_result
from core.model_manager import runtime_status
from core.ocr_engine import ocr_runtime_status
from core.safety_guard import INTERNAL_VALIDATION_NOTICE, data_root
from .common import DisclaimerBar, PageTitle, StatCard, open_local_path


class ModelStatusPage(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setObjectName("modelStatusScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 22, 24, 14)
        layout.setSpacing(14)
        layout.addWidget(
            PageTitle(
                "系统状态",
                "查看软件当前可用性、近期自检结果与需处理事项。",
            )
        )

        summary_panel = QFrame()
        summary_panel.setObjectName("contentPanel")
        summary_layout = QVBoxLayout(summary_panel)
        summary_layout.setContentsMargins(16, 14, 16, 14)
        cards = QGridLayout()
        cards.setHorizontalSpacing(10)
        cards.setVerticalSpacing(10)
        cards.setColumnStretch(0, 1)
        cards.setColumnStretch(1, 1)
        self.ready_card = StatCard("系统可用性")
        self.ocr_card = StatCard("OCR 状态")
        self.latest_card = StatCard("最近运行")
        self.attention_card = StatCard("需要处理事项")
        for index, card in enumerate(
            (self.ready_card, self.ocr_card, self.latest_card, self.attention_card)
        ):
            card.setMinimumHeight(78)
            card.setMinimumWidth(0)
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            cards.addWidget(card, index // 2, index % 2)
        summary_layout.addLayout(cards)
        layout.addWidget(summary_panel)

        boundary_panel = QFrame()
        boundary_panel.setObjectName("contentPanel")
        boundary_layout = QVBoxLayout(boundary_panel)
        boundary_layout.setContentsMargins(16, 14, 16, 14)
        boundary_layout.setSpacing(8)
        boundary_layout.addWidget(QLabel("能力边界", objectName="panelTitle"))
        boundary_label = QLabel(
            "当前主要支持：疑似息肉区域复核、残渣/遮挡提示、低可信干扰过滤。\n"
            "不能宣称可靠识别：胃癌、食管癌、溃疡分期、出血严重程度、"
            "Barrett 确诊、静脉曲张分级或病理性质。"
        )
        boundary_label.setWordWrap(True)
        boundary_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        boundary_layout.addWidget(boundary_label)
        layout.addWidget(boundary_panel)

        diagnostics_panel = QFrame()
        diagnostics_panel.setObjectName("contentPanel")
        diagnostics_layout = QVBoxLayout(diagnostics_panel)
        diagnostics_layout.setContentsMargins(16, 12, 16, 14)
        diagnostics_layout.setSpacing(10)
        diagnostic_header = QHBoxLayout()
        self.diagnostics_toggle = QToolButton()
        self.diagnostics_toggle.setText("诊断与追溯（管理员）")
        self.diagnostics_toggle.setCheckable(True)
        self.diagnostics_toggle.setChecked(False)
        self.diagnostics_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.diagnostics_toggle.setArrowType(Qt.RightArrow)
        self.diagnostics_toggle.toggled.connect(self._toggle_diagnostics)
        diagnostic_header.addWidget(self.diagnostics_toggle)
        diagnostic_header.addStretch(1)
        diagnostics_layout.addLayout(diagnostic_header)

        self.diagnostics_content = QWidget()
        diagnostics_detail = QVBoxLayout(self.diagnostics_content)
        diagnostics_detail.setContentsMargins(0, 0, 0, 0)
        diagnostics_detail.setSpacing(8)
        diagnostics_detail.addWidget(QLabel("运行与版本信息", objectName="panelTitle"))
        self.runtime_detail_label = QLabel("--")
        self.runtime_detail_label.setWordWrap(True)
        self.runtime_detail_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        diagnostics_detail.addWidget(self.runtime_detail_label)
        diagnostics_detail.addWidget(QLabel("模型文件", objectName="panelTitle"))
        self.model_details_label = QLabel("--")
        self.model_details_label.setWordWrap(True)
        self.model_details_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        diagnostics_detail.addWidget(self.model_details_label)
        self.validation_metrics = QLabel("验证指标接口：--")
        self.validation_metrics.setWordWrap(True)
        self.validation_metrics.setTextInteractionFlags(Qt.TextSelectableByMouse)
        diagnostics_detail.addWidget(self.validation_metrics)
        validation_label = QLabel(INTERNAL_VALIDATION_NOTICE)
        validation_label.setWordWrap(True)
        validation_label.setStyleSheet("color:#8a4b08;font-weight:700")
        diagnostics_detail.addWidget(validation_label)
        action_grid = QGridLayout()
        action_grid.setHorizontalSpacing(8)
        action_grid.setVerticalSpacing(8)
        refresh_button = QPushButton("刷新状态")
        refresh_button.clicked.connect(self.refresh)
        outputs_button = QPushButton("打开输出目录")
        outputs_button.setProperty("secondary", True)
        outputs_button.clicked.connect(lambda: open_local_path(data_root() / "outputs", self))
        logs_button = QPushButton("打开日志目录")
        logs_button.setProperty("secondary", True)
        logs_button.clicked.connect(lambda: open_local_path(data_root() / "logs", self))
        action_grid.addWidget(refresh_button, 0, 0)
        action_grid.addWidget(outputs_button, 0, 1)
        action_grid.addWidget(logs_button, 1, 0)
        action_grid.setColumnStretch(0, 1)
        action_grid.setColumnStretch(1, 1)
        diagnostics_detail.addLayout(action_grid)
        self.diagnostics_content.setVisible(False)
        diagnostics_layout.addWidget(self.diagnostics_content)
        layout.addWidget(diagnostics_panel)
        layout.addStretch(1)

        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        outer.addWidget(DisclaimerBar())
        self.refresh()

    def _toggle_diagnostics(self, expanded: bool) -> None:
        self.diagnostics_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.diagnostics_content.setVisible(expanded)

    def refresh(self) -> None:
        state = runtime_status()
        ocr_state = ocr_runtime_status()
        models = state["models"]
        dependencies_ready = state["dependencies"]["ready"]
        models_ready = state["ready"]
        ocr_ready = bool(ocr_state.get("ok"))
        latest = latest_batch_summary()
        validation = load_validation_result()

        if dependencies_ready and models_ready:
            self.ready_card.set_value("可用")
        elif not dependencies_ready:
            self.ready_card.set_value("暂不可用")
        else:
            self.ready_card.set_value("需处理")
        self.ocr_card.set_value("可用" if ocr_ready else "暂不可用")

        issues = []
        if not dependencies_ready:
            issues.append("依赖组件")
        missing_models = [item["role"] for item in models.values() if not item["exists"]]
        if missing_models:
            issues.append("模型文件")
        elif not models_ready:
            issues.append("模型状态")
        if not ocr_ready:
            issues.append("OCR 组件")
        self.latest_card.set_value(
            str(latest.get("created_at") or "--")[:16] if latest else "暂无记录"
        )
        self.attention_card.set_value("无" if not issues else "、".join(issues))

        available = [
            key for key, value in validation.get("metrics", {}).items() if value is not None
        ]
        self.validation_metrics.setText(
            "验证指标接口："
            + (
                "、".join(available)
                if available
                else "已预留 Precision、Recall、F1、mAP、混淆矩阵、漏检/假阳性清单"
                "及患者/病灶/图片级统计，当前尚未导入正式结果。"
            )
        )

        if latest:
            run_dir = str(latest.get("run_dir", ""))
            self.runtime_detail_label.setText(
                f"最近运行：{latest.get('created_at', '--')}\n"
                f"处理图片：{latest.get('total', 0)} 张\n"
                f"运行目录：{run_dir or '--'}\n"
                f"推理设备：{'GPU' if state['cuda']['available'] else 'CPU'}\n"
                f"验证接口：{validation.get('status', '--')}"
            )
        else:
            self.runtime_detail_label.setText(
                f"最近自检：尚无本软件生成的批量运行记录\n"
                f"图像模型内存：{'已加载' if state['models_loaded'] else '待首次分析'}\n"
                f"推理设备：{'GPU' if state['cuda']['available'] else 'CPU'}\n"
                f"验证接口：{validation.get('status', '--')}"
            )

        model_details = []
        for item in models.values():
            status = "存在" if item["exists"] else "缺失"
            model_details.append(
                f"{item['role']}：{status}\n"
                f"版本：{item['version']}；大小：{item['size_mb']:.2f} MB\n"
                f"完整路径：{item['path']}"
            )
        self.model_details_label.setText("\n\n".join(model_details) or "未发现模型信息。")
