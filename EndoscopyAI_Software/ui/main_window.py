from __future__ import annotations

from datetime import date
import json
import sqlite3

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QComboBox,
    QFrame,
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.exam_store import ExamBindingError, ExamStore, hash_payload, sha256_file
from core.model_manager import check_models, dependency_status
from core.review_manager import v25_paths
from core.safety_guard import data_root, is_reviewable_result, log_exception, reviewability
from .batch_analysis_page import BatchAnalysisPage
from .common import DisclaimerBar, GuidePanel, PageTitle, open_local_path
from .exam_workspace_page import ExamWorkspacePage
from .fonts import ensure_chinese_fonts_loaded
from .image_analysis_page import ImageAnalysisPage
from .model_status_page import ModelStatusPage
from .ocr_report_page import OcrReportPage
from .report_archive_page import ReportArchivePage
from .remote_assistant_page import RemoteAssistantPage
from .review_page import ReviewPage
from .setup_wizard import PRODUCT_NAME, PRODUCT_SUBTITLE, SetupWizard


APP_STYLE = """
 QWidget { font-family: "Microsoft YaHei"; font-size: 15px; color: #172b3a; }
 QMainWindow, QWidget#appRoot { background: #f4f7fb; }
 QFrame#appTopbar { background: #ffffff; border: none; border-bottom: 1px solid #dce7ee; }
 QLabel#appTopbarTitle { color: #103b59; font-size: 19px; font-weight: 700; }
 QLabel#appTopbarDetail { color: #5d7383; font-size: 14px; }
 QLabel#appTopbarState { background: #edf8f6; color: #126148; border: 1px solid #b7dfcf; border-radius: 12px; padding: 5px 11px; font-size: 13px; font-weight: 700; }
 QFrame#sidebar { background: #0b2239; border: none; }
 QScrollArea#sidebarScroll, QWidget#sidebarViewport { background: #0b2239; border: none; }
 QScrollArea#sidebarScroll QScrollBar:vertical { background: transparent; width: 8px; margin: 4px 1px; }
 QScrollArea#sidebarScroll QScrollBar::handle:vertical { background: #55788f; border-radius: 3px; min-height: 28px; }
 QScrollArea#sidebarScroll QScrollBar::add-line:vertical, QScrollArea#sidebarScroll QScrollBar::sub-line:vertical { height: 0; }
 QLabel#brandTitle { color: #ffffff; font-size: 20px; font-weight: 700; line-height: 1.25; }
 QLabel#brandSub { color: #bfd0dc; font-size: 14px; line-height: 1.45; }
 QLabel#sidebarSection {
   color: #a8c1d0; font-size: 13px; font-weight: 700; padding: 14px 0 6px 0;
   border-bottom: 1px solid #31516a;
 }
 QFrame#sidebar QLineEdit {
   background: #ffffff; color: #17344a; border: 1px solid #aac0ce; border-radius: 4px;
   padding: 7px 8px; min-height: 24px;
 }
 QFrame#sidebar QComboBox {
   background: #ffffff; color: #17344a; border: 1px solid #aac0ce; border-radius: 4px;
   padding: 7px 8px; min-height: 24px;
 }
 QFrame#sidebar QComboBox:focus { border: 2px solid #63b1d2; padding: 6px 7px; }
 QFrame#sidebar QLineEdit:focus { border: 2px solid #63b1d2; padding: 6px 7px; }
QPushButton#navButton {
   background: transparent; color: #eaf2f7; border: 1px solid transparent; border-radius: 6px;
   padding: 11px 13px; text-align: left; font-size: 16px; min-height: 32px;
 }
 QPushButton#navButton:hover { background: #163e5a; }
 QPushButton#navButton:checked {
   background: #f7fbfd; color: #123e5b; border-left: 4px solid #23b5ad; padding-left: 9px;
   font-weight: 700;
 }
QToolButton#adminButton {
   background: transparent; color: #d8e7ef; border: 1px solid #41627a; border-radius: 6px;
   padding: 9px 10px; text-align: left; font-size: 14px; min-height: 30px; font-weight: 600;
 }
QToolButton#adminButton:hover, QToolButton#adminButton:pressed { background: #163e5a; }
QPushButton#remoteServiceButton {
  background: #113f5b; color: #e8f9f7; border: 1px solid #2d8790; border-radius: 6px;
  padding: 9px 11px; text-align: left; font-size: 15px; min-height: 30px; font-weight: 700;
}
QPushButton#remoteServiceButton:hover { background: #155c70; }
 QMenu { background: #ffffff; border: 1px solid #b7c8d4; padding: 4px; }
 QMenu::item { color: #17344a; padding: 9px 28px 9px 12px; min-width: 210px; }
QMenu::item:selected { background: #e8f2f8; color: #123b5d; }
 QLabel#pageTitle { color: #102f49; font-size: 28px; font-weight: 700; line-height: 1.25; }
 QLabel#pageSubtitle { color: #53697a; font-size: 15px; line-height: 1.5; }
QLabel#panelTitle { color: #153f5c; font-size: 18px; font-weight: 700; }
QFrame#contentPanel, QFrame#imagePanel, QFrame#statCard {
   background: #ffffff; border: 1px solid #dbe5ec; border-radius: 7px;
}
QFrame#guidePanel {
   background: #eef8f8; border: 1px solid #bee3df; border-radius: 7px;
}
 QLabel#guideTitle { color: #174d55; font-size: 17px; font-weight: 700; }
 QLabel#guideText { color: #34484e; font-size: 15px; line-height: 1.5; }
 QLabel#guideNote { color: #7a4a11; font-size: 14px; font-weight: 600; line-height: 1.45; }
 QLabel#imageCanvas { background: #111820; color: #d6e1ea; border-radius: 3px; }
 QFrame#disclaimerBar { background: #f8faf9; border: 1px solid #d6e0e0; border-radius: 6px; }
 QLabel#disclaimerText { color: #526675; font-size: 13px; font-weight: 500; line-height: 1.45; }
QPushButton {
   background: #0b7285; color: white; border: none; border-radius: 6px;
   padding: 10px 16px; min-height: 32px; font-weight: 600; font-size: 16px;
}
QPushButton:hover { background: #075f72; }
QPushButton:disabled { background: #9aaab5; color: #edf2f5; }
QPushButton[secondary="true"] { background: white; color: #155d73; border: 1px solid #a8c6d3; }
QPushButton[secondary="true"]:hover { background: #eff8fa; }
 QPushButton[primaryAction="true"] { background: #0f8794; min-width: 156px; font-size: 16px; font-weight: 700; }
QPushButton[primaryAction="true"]:hover { background: #0a6e7a; }
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox {
   background: #ffffff; border: 1px solid #b9c7d3; border-radius: 4px; padding: 7px;
  selection-background-color: #2b7fa7;
}
QTableWidget, QTreeWidget { background: white; border: 1px solid #cbd6df; gridline-color: #dce4ea; }
 QHeaderView::section { background: #e8f0f4; color: #274b67; padding: 7px 8px; border: none; border-right: 1px solid #ccd8e1; font-weight: 700; }
QProgressBar { border: 1px solid #aebdca; border-radius: 4px; background: white; text-align: center; min-height: 22px; }
QProgressBar::chunk { background: #2388b5; }
QLabel#statValue { color: #123f5b; font-size: 28px; font-weight: 700; }
QLabel#statTitle { color: #52646b; font-size: 15px; }
QLabel#statusBadge { color: white; border-radius: 5px; padding: 7px 12px; font-weight: 700; }
 QTabWidget#examWorkspaceTabs::pane { border: none; background: #f2f5f7; }
QTabBar::tab {
  background: #dce7ee; color: #284a62; border: 1px solid #bdccd6;
   padding: 8px 11px; min-width: 96px; min-height: 22px; font-size: 15px; font-weight: 600;
}
QTabBar::tab:selected { background: white; color: #0f577b; border-bottom-color: white; }
QLabel#workspaceModeHint {
  background: #e8f2f8; color: #234d68; border-top: 1px solid #c6d8e4;
  padding: 6px 12px; font-size: 14px;
}
QFrame#examWorkflowBar {
  background: #ffffff; border-bottom: 1px solid #d5e1e8;
}
QLabel#workflowStep {
  color: #607284; background: #eef3f6; border: 1px solid #dbe6ec; border-radius: 12px; padding: 6px 12px;
  font-size: 14px; font-weight: 600;
}
QLabel#workflowStep[active="true"] { color: #ffffff; background: #0b7f8a; border-color: #0b7f8a; }
QLabel#workflowContext { color: #466274; font-size: 14px; }
QLabel#workflowTitle { color: #123e5b; font-size: 18px; font-weight: 700; }
QLabel#workflowState { color: #126148; background: #edf8f6; border: 1px solid #b7dfcf; border-radius: 12px; padding: 5px 11px; font-size: 13px; font-weight: 700; }
QLabel#reviewCompletionHint { color: #607284; font-size: 13px; }
QLabel#archiveEmptyState { color: #607284; font-size: 17px; }
 QLabel#remoteConnectionStatus { background: #f0f5f8; color: #4f6474; border: 1px solid #d6e2e9; border-radius: 6px; padding: 10px 12px; font-weight: 600; }
 QLabel#remoteConnectionStatus[connected="true"] { background: #ecf8f4; color: #126147; border: 1px solid #a9dcc5; }
"""


class SetupAdminPage(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(16)
        layout.addWidget(
            PageTitle(
                "管理员工具 / 安装与快捷方式",
                "用于部署、修复运行环境或创建桌面快捷方式；普通业务操作无需进入此页。",
            )
        )
        layout.addWidget(
            GuidePanel(
                "开始前请确认",
                [
                    "关闭正在运行的分析任务，避免安装过程占用模型文件。",
                    "安装或修复过程中保持电源连接，不要强制结束进程。",
                    "完成后可创建桌面快捷方式，并从桌面启动同一个工作站。",
                ],
                "此入口不会训练模型，也不会改写三个既有模型权重。",
            )
        )
        panel = QFrame()
        panel.setObjectName("contentPanel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(20, 18, 20, 18)
        panel_layout.setSpacing(12)
        panel_layout.addWidget(QLabel("图形化安装维护", objectName="panelTitle"))
        description = QLabel(
            "安装向导会以中文步骤显示当前阶段，并提供创建桌面快捷方式等选项。"
        )
        description.setWordWrap(True)
        panel_layout.addWidget(description)
        setup_button = QPushButton("打开安装与维护向导")
        setup_button.setMinimumSize(260, 54)
        setup_button.clicked.connect(self.open_setup_wizard)
        panel_layout.addWidget(setup_button, 0, Qt.AlignLeft)
        layout.addWidget(panel)
        layout.addStretch(1)
        layout.addWidget(DisclaimerBar())

    def open_setup_wizard(self) -> None:
        SetupWizard(self).exec_()


class V25DemoPage(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(16)
        layout.addWidget(
            PageTitle(
                "管理员工具 / V25 脱敏演示资料",
                "这是一组已经生成的医生复核展示资料，不参与新图片推理。",
            )
        )
        notice = QFrame()
        notice.setObjectName("guidePanel")
        notice_layout = QVBoxLayout(notice)
        notice_layout.setContentsMargins(18, 16, 18, 16)
        notice_layout.addWidget(QLabel("资料属性", objectName="guideTitle"))
        description = QLabel(
            "V25 内容仅作为脱敏演示样例，用于查看报告展示形式。"
            "它不是模型、不是实时病例库，也不能代表当前上传图片的分析结果。"
        )
        description.setWordWrap(True)
        description.setObjectName("guideText")
        notice_layout.addWidget(description)
        layout.addWidget(notice)

        actions = QFrame()
        actions.setObjectName("contentPanel")
        action_layout = QHBoxLayout(actions)
        action_layout.setContentsMargins(18, 16, 18, 16)
        open_report = QPushButton("打开 V25 脱敏演示报告")
        open_report.setMinimumHeight(52)
        open_report.clicked.connect(lambda: open_local_path(v25_paths()["html"], self))
        open_folder = QPushButton("打开演示资料目录")
        open_folder.setProperty("secondary", True)
        open_folder.setMinimumHeight(52)
        open_folder.clicked.connect(lambda: open_local_path(v25_paths()["root"], self))
        action_layout.addWidget(open_report)
        action_layout.addWidget(open_folder)
        action_layout.addStretch(1)
        layout.addWidget(actions)
        layout.addStretch(1)
        layout.addWidget(DisclaimerBar())


class MainWindow(QMainWindow):
    PAGE_REVIEW = 0
    PAGE_EXAM_WORKSPACE = 1
    PAGE_REPORT_ARCHIVE = 2
    PAGE_REMOTE_ASSISTANT = 3
    PAGE_SYSTEM_STATUS = 4
    PAGE_SETUP = 5
    PAGE_V25_DEMO = 6
    PAGE_NAMES = ["待复核", "新建 / 导入检查", "报告归档"]

    def __init__(self) -> None:
        super().__init__()
        ensure_chinese_fonts_loaded()
        self.setWindowTitle(PRODUCT_NAME)
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            minimum_width = max(560, min(720, available.width()))
            minimum_height = max(360, min(440, available.height()))
            self.setMinimumSize(minimum_width, minimum_height)
            self.resize(
                min(1440, max(minimum_width, int(available.width() * 0.94))),
                min(900, max(minimum_height, int(available.height() * 0.92))),
            )
        else:
            self.setMinimumSize(720, 440)
            self.resize(1280, 760)
        self.setStyleSheet(APP_STYLE)
        self.exam_store = ExamStore(data_root() / "exam_context.sqlite3")
        self.active_exam: dict = {}
        self._latest_image_binding: dict = {}

        root = QWidget()
        root.setObjectName("appRoot")
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(12, 18, 12, 14)
        sidebar_layout.setSpacing(6)
        brand = QLabel("新疆消化内镜 AI\n智能复核工作站")
        brand.setObjectName("brandTitle")
        sidebar_layout.addWidget(brand)
        sub = QLabel("本地多模型 · 报告 OCR · 医生复核")
        sub.setObjectName("brandSub")
        sub.setWordWrap(True)
        sidebar_layout.addWidget(sub)
        sidebar_layout.addSpacing(6)
        exam_title = QLabel("当前检查")
        exam_title.setObjectName("sidebarSection")
        sidebar_layout.addWidget(exam_title)
        self.patient_id_edit = QLineEdit()
        self.patient_id_edit.setMinimumHeight(38)
        self.patient_id_edit.setPlaceholderText("患者号（必填）")
        self.exam_id_edit = QLineEdit()
        self.exam_id_edit.setMinimumHeight(38)
        self.exam_id_edit.setPlaceholderText("检查号（必填）")
        self.exam_type_combo = QComboBox()
        self.exam_type_combo.setMinimumHeight(38)
        self.exam_type_combo.addItem("检查类型（新建时必填）", "")
        self.exam_type_combo.addItem("上消化道内镜（胃镜）", "upper_gi_endoscopy")
        self.exam_type_combo.addItem("结肠镜检查", "colonoscopy")
        self.exam_type_combo.addItem("其他消化内镜", "other_endoscopy")
        self.exam_date_edit = QLineEdit()
        self.exam_date_edit.setMinimumHeight(38)
        self.exam_date_edit.setPlaceholderText("检查日期（YYYY-MM-DD，新建时必填）")
        self.exam_date_edit.setText(date.today().isoformat())
        self.institution_edit = QLineEdit()
        self.institution_edit.setMinimumHeight(38)
        self.institution_edit.setPlaceholderText("机构/科室（可选）")
        self.activate_exam_button = QPushButton("启用 / 切换检查")
        self.activate_exam_button.setMinimumHeight(40)
        self.activate_exam_button.clicked.connect(self._activate_exam_context)
        self.exam_form = QFrame()
        exam_form_layout = QVBoxLayout(self.exam_form)
        exam_form_layout.setContentsMargins(0, 0, 0, 0)
        exam_form_layout.setSpacing(6)
        for widget in (
            self.patient_id_edit,
            self.exam_id_edit,
            self.exam_type_combo,
            self.exam_date_edit,
            self.institution_edit,
            self.activate_exam_button,
        ):
            exam_form_layout.addWidget(widget)
        self.active_exam_label = QLabel("未启用检查\n启用后才能进行图像分析、OCR绑定和归档复核")
        self.active_exam_label.setWordWrap(True)
        self.active_exam_label.setObjectName("brandSub")
        self.change_exam_button = QPushButton("新建 / 切换检查")
        self.change_exam_button.setProperty("secondary", True)
        self.change_exam_button.setMinimumHeight(38)
        self.change_exam_button.clicked.connect(self._show_exam_editor)
        sidebar_layout.addWidget(self.exam_form)
        sidebar_layout.addWidget(self.active_exam_label)
        sidebar_layout.addWidget(self.change_exam_button)
        sidebar_layout.addSpacing(6)
        workspace_title = QLabel("工作区")
        workspace_title.setObjectName("sidebarSection")
        sidebar_layout.addWidget(workspace_title)
        self.nav_buttons: list[QPushButton] = []
        for index, name in enumerate(self.PAGE_NAMES):
            button = QPushButton(name)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setMinimumHeight(42)
            button.clicked.connect(lambda checked=False, page=index: self.navigate(page))
            sidebar_layout.addWidget(button)
            self.nav_buttons.append(button)
        sidebar_layout.addSpacing(4)
        self.remote_service_button = QPushButton("AI 服务（可选）")
        self.remote_service_button.setObjectName("remoteServiceButton")
        self.remote_service_button.setMinimumHeight(40)
        self.remote_service_button.setToolTip(
            "连接 DeepSeek 或兼容服务；仅在报告 OCR 页面主动请求脱敏文本复核辅助时使用。"
        )
        self.remote_service_button.clicked.connect(
            lambda: self.navigate(self.PAGE_REMOTE_ASSISTANT)
        )
        sidebar_layout.addWidget(self.remote_service_button)
        sidebar_layout.addSpacing(4)
        self.admin_button = QToolButton()
        self.admin_button.setObjectName("adminButton")
        self.admin_button.setText("管理员工具")
        self.admin_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.admin_button.setPopupMode(QToolButton.InstantPopup)
        self.admin_button.setMinimumHeight(40)
        self.admin_menu = QMenu(self.admin_button)
        system_action = self.admin_menu.addAction("系统与模型检查")
        system_action.triggered.connect(lambda: self.navigate(self.PAGE_SYSTEM_STATUS))
        setup_action = self.admin_menu.addAction("安装与快捷方式")
        setup_action.triggered.connect(lambda: self.navigate(self.PAGE_SETUP))
        demo_action = self.admin_menu.addAction("V25 脱敏演示资料")
        demo_action.triggered.connect(lambda: self.navigate(self.PAGE_V25_DEMO))
        self.admin_button.setMenu(self.admin_menu)
        sidebar_layout.addWidget(self.admin_button)
        sidebar_layout.addStretch(1)
        path_label = QLabel("数据保存在本机")
        path_label.setWordWrap(True)
        path_label.setObjectName("brandSub")
        sidebar_layout.addWidget(path_label)
        self.sidebar = sidebar
        self.sidebar_scroll = QScrollArea()
        self.sidebar_scroll.setObjectName("sidebarScroll")
        self.sidebar_scroll.viewport().setObjectName("sidebarViewport")
        self.sidebar_scroll.setWidgetResizable(True)
        self.sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sidebar_scroll.setFrameShape(QFrame.NoFrame)
        self.sidebar_scroll.setFixedWidth(244)
        self.sidebar_scroll.setWidget(sidebar)
        # Keep first use focused on the three business work areas. The complete
        # exam form opens only when the user explicitly starts a new exam.
        self._set_exam_edit_mode(False)
        self._update_sidebar_width()
        layout.addWidget(self.sidebar_scroll)

        content = QWidget()
        content.setObjectName("workspaceContent")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        topbar = QFrame()
        topbar.setObjectName("appTopbar")
        topbar_layout = QHBoxLayout(topbar)
        topbar_layout.setContentsMargins(28, 13, 28, 13)
        topbar_layout.setSpacing(12)
        topbar_layout.addWidget(QLabel("临床辅助复核台", objectName="appTopbarTitle"))
        self.topbar_detail_label = QLabel(
            "内镜图像 · 报告 OCR · 医生复核", objectName="appTopbarDetail"
        )
        topbar_layout.addWidget(self.topbar_detail_label)
        topbar_layout.addStretch(1)
        self.topbar_state_label = QLabel("等待建立检查")
        self.topbar_state_label.setObjectName("appTopbarState")
        topbar_layout.addWidget(self.topbar_state_label)
        content_layout.addWidget(topbar)

        self.stack = QStackedWidget()
        self.image_page = ImageAnalysisPage()
        self.batch_page = BatchAnalysisPage()
        self.review_page = ReviewPage(store=self.exam_store)
        self._configure_business_review_page()
        self.ocr_page = OcrReportPage(store=self.exam_store)
        self.remote_assistant_page = RemoteAssistantPage()
        self.exam_workspace = ExamWorkspacePage(
            self.image_page,
            self.batch_page,
            self.ocr_page,
        )
        self.report_archive_page = ReportArchivePage(store=self.exam_store)
        self.model_page = ModelStatusPage()
        self.setup_page = SetupAdminPage()
        self.v25_demo_page = V25DemoPage()
        for page in (
            self.review_page,
            self.exam_workspace,
            self.report_archive_page,
            self.remote_assistant_page,
            self.model_page,
            self.setup_page,
            self.v25_demo_page,
        ):
            self.stack.addWidget(page)
        content_layout.addWidget(self.stack, 1)
        layout.addWidget(content, 1)

        self.image_page.send_to_review.connect(self._send_result_to_review)
        self.image_page.analysis_completed.connect(self._stage_image_result)
        self.ocr_page.image_binding_requested.connect(self._bind_latest_image_result)
        self.ocr_page.send_to_review.connect(self._send_result_to_review)
        self.ocr_page.material_completed.connect(self._mark_ocr_material_completed)
        self.remote_assistant_page.config_changed.connect(
            self.ocr_page.set_remote_assistant_config
        )
        self.batch_page.analysis_completed.connect(self._stage_batch_results)
        self.batch_page.review_queue_requested.connect(self._open_batch_review_queue)
        self.review_page.report_saved.connect(self.report_archive_page.refresh)
        self.navigate(self.PAGE_EXAM_WORKSPACE)
        self._update_sidebar_width()
        self._warn_missing_models()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "sidebar_scroll"):
            self._update_sidebar_width()

    def _update_sidebar_width(self) -> None:
        """Keep the active workspace usable when the window is narrowed."""
        width = self.width()
        if width < 760:
            sidebar_width = 168
        elif width < 1080:
            sidebar_width = 208
        else:
            sidebar_width = 252
        self.sidebar_scroll.setFixedWidth(sidebar_width)
        if hasattr(self, "topbar_detail_label"):
            self.topbar_detail_label.setVisible(width >= 920)

    def _set_exam_edit_mode(self, editing: bool) -> None:
        """Keep the side bar compact after an exam has been activated."""
        if not hasattr(self, "exam_form"):
            return
        self.exam_form.setVisible(editing)
        self.active_exam_label.setVisible(not editing or not bool(self.active_exam))
        self.change_exam_button.setVisible(not editing)

    def _show_exam_editor(self) -> None:
        self._set_exam_edit_mode(True)
        self.patient_id_edit.setFocus()

    def _configure_business_review_page(self) -> None:
        """Keep V25 demo material out of the live review queue."""
        for button in self.review_page.findChildren(QPushButton):
            if "内置复核报告" in button.text():
                button.hide()
        for label in self.review_page.findChildren(QLabel):
            if label.text() == "医生复核":
                label.setText("待复核")
                break
        if self.review_page.source_label.text().startswith("内置复核报告"):
            self.review_page.rows = []
            self.review_page.filtered_rows = []
            self.review_page.apply_filter(guard=False)
        self.review_page.source_label.setText("尚无待复核记录；请从分析结果发送或导入结果文件。")

    def _activate_exam_context(self) -> None:
        if (
            self.image_page.worker is not None
            or self.batch_page.worker is not None
            or self.ocr_page.worker is not None
        ):
            QMessageBox.information(
                self,
                "任务正在运行",
                "图像分析、批量分析或OCR正在运行，不能切换检查；请等待当前任务结束。",
            )
            return
        patient_id = self.patient_id_edit.text().strip()
        exam_id = self.exam_id_edit.text().strip()
        if not patient_id or not exam_id:
            QMessageBox.warning(
                self,
                "检查信息不完整",
                "患者号和检查号均为必填项；未建立检查上下文时禁止图像与报告融合。",
            )
            return
        switching_exam = not self.active_exam or (
            self.active_exam.get("exam_id") != exam_id
            or self.active_exam.get("patient_id") != patient_id
        )
        if (
            switching_exam
            and self.review_page.is_dirty
            and not self.review_page._confirm_unsaved_changes("切换当前检查")
        ):
            return
        try:
            try:
                existing_exam = self.exam_store.get_exam(exam_id)
            except ExamBindingError as exc:
                if exc.code != "EXAM_NOT_FOUND":
                    raise
                existing_exam = None

            if existing_exam is not None:
                if existing_exam["patient_id"] != patient_id:
                    raise ExamBindingError(
                        "EXAM_INFO_MISMATCH",
                        "该检查号已绑定其他患者脱敏标识，已阻止切换和覆盖。",
                    )
                if not existing_exam.get("exam_type") or not existing_exam.get("exam_time"):
                    raise ExamBindingError(
                        "EXAM_METADATA_INCOMPLETE",
                        "该历史检查缺少检查类型或检查日期。为避免在正式复核中使用不完整资料，"
                        "已禁止启用；请使用完整检查信息新建记录，或由管理员按审计流程补全原始记录。",
                    )
                exam = existing_exam
                self._restore_exam_metadata(exam)
            else:
                exam_type = str(self.exam_type_combo.currentData() or "").strip()
                exam_time = self.exam_date_edit.text().strip()
                institution = self.institution_edit.text().strip()
                if not exam_type or not exam_time:
                    raise ExamBindingError(
                        "EXAM_METADATA_MISSING",
                        "新建检查需填写检查类型和检查日期，确保后续资料能准确归属。",
                    )
                try:
                    date.fromisoformat(exam_time)
                except ValueError as exc:
                    raise ExamBindingError(
                        "EXAM_DATE_INVALID",
                        "检查日期格式应为 YYYY-MM-DD，例如 2026-07-14。",
                    ) from exc
                exam = self.exam_store.create_exam(
                    exam_id,
                    patient_id,
                    exam_type=exam_type,
                    exam_time=exam_time,
                    exam_info={"institution": institution},
                    actor="local-ui-user",
                )
        except ExamBindingError as exc:
            QMessageBox.warning(self, "检查切换已阻止", str(exc))
            return
        changed = not self.active_exam or (
            self.active_exam.get("exam_id") != exam["exam_id"]
            or self.active_exam.get("info_hash") != exam["info_hash"]
        )
        if changed:
            self._latest_image_binding = {}
            self.ocr_page.set_image_candidate_available(False)
        try:
            self.ocr_page.set_exam_context(
                exam["exam_id"],
                exam["patient_id"],
                exam["info_hash"],
            )
        except ExamBindingError as exc:
            QMessageBox.warning(self, "检查切换已阻止", str(exc))
            return
        self.active_exam = exam
        self.exam_workspace.set_exam_context(exam)
        self.image_page.set_exam_context(exam)
        self.batch_page.set_exam_context(exam)
        self.review_page.set_exam_context(exam, clear_binding=changed)
        self.active_exam_label.setText(
            f"患者号：{exam['patient_id']}\n检查号：{exam['exam_id']}\n"
            f"{self._exam_type_label(exam.get('exam_type'))} · {exam.get('exam_time') or '日期未记录'}"
        )
        self.topbar_state_label.setText(
            f"当前检查已启用 · {self._exam_type_label(exam.get('exam_type'))}"
        )
        self.ocr_page.set_image_candidate_available(
            bool(self._latest_image_binding), exam["exam_id"]
        )
        self._set_exam_edit_mode(False)

    def _restore_exam_metadata(self, exam: dict) -> None:
        """Show stored immutable context when an existing exam is selected."""
        self.exam_date_edit.setText(str(exam.get("exam_time") or ""))
        exam_type = str(exam.get("exam_type") or "")
        type_index = self.exam_type_combo.findData(exam_type)
        self.exam_type_combo.setCurrentIndex(max(0, type_index))
        try:
            info = json.loads(str(exam.get("exam_info_json") or "{}"))
        except (TypeError, ValueError):
            info = {}
        details = info.get("details") if isinstance(info, dict) else {}
        institution = details.get("institution") if isinstance(details, dict) else ""
        if not institution and isinstance(info, dict):
            institution = info.get("institution") or ""
        self.institution_edit.setText(str(institution or ""))

    @staticmethod
    def _exam_type_label(value: object) -> str:
        labels = {
            "upper_gi_endoscopy": "胃镜",
            "colonoscopy": "结肠镜",
            "other_endoscopy": "消化内镜",
        }
        return labels.get(str(value or ""), "检查类型未记录")

    def _stage_image_result(self, result: dict) -> None:
        self._latest_image_binding = {}
        self.ocr_page.set_image_candidate_available(False)
        self.ocr_page.clear_image_binding(
            "新的图像分析已完成，旧关联已清空；请确认同一检查后重新关联。"
        )
        if not is_reviewable_result(result):
            _, reason = reviewability(result)
            self.ocr_page.reject_image_candidate(
                reason + " 本次结果不会进入待复核或参与融合。"
            )
            return
        if not self.active_exam:
            QMessageBox.warning(
                self,
                "图像结果未绑定检查",
                "本次图像分析开始前未启用检查，因此结果不能与任何OCR报告融合。\n\n"
                "请先填写患者号和检查号、启用检查，再重新分析图像。",
            )
            return
        image_path = str(result.get("image") or "")
        try:
            source_hash = sha256_file(image_path)
            media = self.exam_store.register_media(
                self.active_exam["exam_id"],
                source_path=image_path,
                source_hash=source_hash,
                exam_info_hash=self.active_exam["info_hash"],
                metadata={"source": "single_image_analysis"},
                actor="local-ui-user",
            )
            ai_run = self.exam_store.record_ai_run(
                self.active_exam["exam_id"],
                media["media_id"],
                result,
                source_hash=source_hash,
                exam_info_hash=self.active_exam["info_hash"],
                actor="local-ui-user",
            )
        except ExamBindingError as exc:
            QMessageBox.warning(self, "图像结果绑定失败", str(exc))
            return
        if result.get("error"):
            self.ocr_page.reject_image_candidate("图像分析未成功，不能用于融合")
            return
        self._latest_image_binding = {
            "exam_id": self.active_exam["exam_id"],
            "exam_info_hash": self.active_exam["info_hash"],
            "media_id": media["media_id"],
            "ai_run_id": ai_run["ai_run_id"],
            "source_hash": source_hash,
            "result": dict(result),
        }
        self.exam_workspace.set_progress(1)
        self.ocr_page.set_image_candidate_available(True, self.active_exam["exam_id"])

    def _stage_batch_results(self, batch_result: dict, run_context: dict) -> None:
        """Persist every batch image against the exact exam active at run start."""
        if not self.active_exam or (
            run_context.get("exam_id") != self.active_exam.get("exam_id")
            or run_context.get("info_hash") != self.active_exam.get("info_hash")
        ):
            QMessageBox.warning(
                self,
                "批量结果未归档",
                "批量任务完成时当前检查已变化。为避免跨检查写入，结果未进入病例库；请在原检查下重新分析。",
            )
            return

        entries = batch_result.get("results")
        if not isinstance(entries, list):
            return
        registered = 0
        failed = 0
        for item in entries:
            if not isinstance(item, dict):
                failed += 1
                continue
            image_path = str(item.get("image") or "")
            try:
                source_hash = sha256_file(image_path)
                self.exam_store.register_media_and_record_ai_run(
                    self.active_exam["exam_id"],
                    item,
                    source_path=image_path,
                    source_hash=source_hash,
                    exam_info_hash=self.active_exam["info_hash"],
                    metadata={
                        "source": "batch_image_analysis",
                        "batch_run_dir": str(batch_result.get("run_dir") or ""),
                    },
                    actor="local-ui-user",
                )
                registered += 1
            except (ExamBindingError, OSError, ValueError, sqlite3.Error) as exc:
                log_exception(exc, f"MainWindow._stage_batch_results image={image_path}")
                failed += 1
        if registered:
            self.exam_workspace.set_progress(1)
        self.batch_page.show_binding_summary(registered, len(entries), failed)

    def _open_batch_review_queue(self) -> None:
        """Send the user from a completed batch directly to the trusted review queue."""
        self.review_page.refresh_sources()
        self.review_page.source_label.setText("已载入当前检查的批量分析结果，请选择一条开始医生复核。")
        self.navigate(self.PAGE_REVIEW)

    def _bind_latest_image_result(self) -> None:
        binding = self._latest_image_binding
        if not binding:
            QMessageBox.warning(
                self,
                "没有可关联的图像结果",
                "请先在当前检查下完成一次图像分析。切换检查后不会沿用旧结果。",
            )
            return
        if (
            not self.active_exam
            or binding["exam_id"] != self.active_exam.get("exam_id")
            or binding["exam_id"] != self.ocr_page.exam_id
        ):
            QMessageBox.warning(
                self,
                "跨检查关联已阻止",
                "图像结果与当前OCR报告不属于同一次检查，可能涉及不同患者，已禁止融合。",
            )
            return
        if self.ocr_page.bind_image_result(
            binding["result"],
            exam_id=binding["exam_id"],
            media_id=binding["media_id"],
            ai_run_id=binding["ai_run_id"],
            source_hash=binding["source_hash"],
            exam_info_hash=binding["exam_info_hash"],
            confirmed_by="local-ui-user",
        ):
            self.exam_workspace.set_progress(2)

    def navigate(self, index: int) -> None:
        if not 0 <= index < self.stack.count():
            return
        if (
            self.stack.currentWidget() is self.review_page
            and index != self.PAGE_REVIEW
            and self.review_page.is_dirty
            and not self.review_page._confirm_unsaved_changes("离开待复核页面")
        ):
            return
        self.stack.setCurrentIndex(index)
        for button_index, button in enumerate(self.nav_buttons):
            button.setChecked(button_index == index)
        if index == self.PAGE_REPORT_ARCHIVE:
            self.report_archive_page.refresh()
        elif index == self.PAGE_SYSTEM_STATUS:
            self.model_page.refresh()

    def _send_result_to_review(self, result: dict) -> None:
        reviewable, reason = reviewability(result)
        if not reviewable:
            QMessageBox.warning(self, "结果不可复核", reason)
            return
        trusted_binding: dict = {}
        trusted_ocr_context: dict = {}
        binding = self._latest_image_binding
        if (
            self.active_exam
            and binding
            and binding.get("exam_id") == self.active_exam.get("exam_id")
            and isinstance(binding.get("result"), dict)
            and hash_payload(binding["result"]) == hash_payload(result)
        ):
            trusted_binding = binding
        if (
            self.active_exam
            and self.ocr_page.has_report_binding
            and self.ocr_page.exam_id == self.active_exam.get("exam_id")
            and self.ocr_page.exam_info_hash == self.active_exam.get("info_hash")
            and self.ocr_page.last_result.get("ocr_success")
            and self.ocr_page.image_binding.get("exam_id") == self.active_exam.get("exam_id")
            and self.ocr_page.image_binding.get("exam_info_hash")
            == self.active_exam.get("info_hash")
            and trusted_binding.get("exam_info_hash") == self.active_exam.get("info_hash")
            and self.ocr_page.image_binding.get("ai_run_id")
            == trusted_binding.get("ai_run_id")
            and self.ocr_page.image_binding.get("media_id")
            == trusted_binding.get("media_id")
            and self.ocr_page.fusion_confirmation.get("confirmation_id")
        ):
            trusted_ocr_context = {
                "exam_id": self.ocr_page.exam_id,
                "exam_info_hash": self.ocr_page.exam_info_hash,
                "ocr_document_id": self.ocr_page.ocr_document_id,
                "source_hash": self.ocr_page.ocr_source_hash,
                "fusion_confirmation_id": str(
                    self.ocr_page.fusion_confirmation.get("confirmation_id") or ""
                ),
                "result": dict(self.ocr_page.last_result),
            }
        if self.active_exam or trusted_binding:
            loaded = self.review_page.set_current_result(
                result,
                exam_context=self.active_exam,
                image_binding=trusted_binding,
                ocr_context=trusted_ocr_context,
            )
        else:
            loaded = self.review_page.set_current_result(result)
        if loaded:
            self.exam_workspace.set_progress(2)
            self.review_page.source_label.setText(
                "当前分析结果已绑定检查并进入待复核。"
                if trusted_binding
                else "当前分析结果已进入待复核，但未建立可信检查绑定；正式报告功能已锁定。"
            )
        self.navigate(self.PAGE_REVIEW)

    def _mark_ocr_material_completed(self) -> None:
        if (
            self.active_exam
            and self.ocr_page.has_report_binding
            and self.ocr_page.exam_id == self.active_exam.get("exam_id")
            and self.ocr_page.exam_info_hash == self.active_exam.get("info_hash")
        ):
            self.exam_workspace.set_progress(1)

    def _warn_missing_models(self) -> None:
        state = check_models()
        dependencies = dependency_status()
        if state["ready"] and dependencies["ready"]:
            return
        messages = []
        if not state["ready"]:
            messages.append("缺少模型文件：\n" + "\n".join(state["missing"]))
        if not dependencies["ready"]:
            messages.append("缺少运行组件：" + "、".join(dependencies["missing"]))
        QMessageBox.warning(
            self,
            "分析组件不完整",
            "图像分析暂不可用：\n\n" + "\n\n".join(messages),
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        workers = (
            self.image_page.worker,
            self.batch_page.worker,
            self.ocr_page.worker,
            self.ocr_page.self_test_worker,
            self.ocr_page.remote_worker,
        )
        if any(worker is not None and worker.isRunning() for worker in workers):
            QMessageBox.information(
                self,
                "任务正在运行",
                "当前分析尚未结束。为避免结果文件不完整，请等待任务完成后再关闭软件。",
            )
            event.ignore()
            return
        event.accept()
