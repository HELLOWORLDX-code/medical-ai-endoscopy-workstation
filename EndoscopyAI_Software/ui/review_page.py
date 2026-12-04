from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping

from PyQt5.QtCore import QEvent, pyqtSignal, QSignalBlocker, QTimer, Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.clinical_report import generate_clinical_report
from core.exam_store import ExamBindingError, ExamStore, hash_payload, sha256_file
from core.review_manager import (
    DOCTOR_RESULTS,
    REVIEW_FIELDS,
    build_training_candidate_package,
    load_csv_rows,
    review_csv_path,
    save_review,
    stable_record_key,
    v25_paths,
)
from core.rule_engine import advice_for_status
from core.safety_guard import (
    DISCLAIMER,
    data_root,
    is_reviewable_result,
    log_exception,
    reviewability,
)
from .common import DisclaimerBar, ImageView, PageTitle, open_local_path


STATUS_LABELS = {
    "HIGH_PRIORITY_POLYP": "高优先",
    "MEDIUM_PRIORITY_POLYP": "中优先",
    "POLYP_REVIEW": "低优先",
    "LIKELY_FALSE_POSITIVE": "疑似假阳性",
    "RESIDUE_HIGH": "残渣/遮挡",
    "CLEANLINESS_REVIEW": "清洁度",
    "NO_CLEAR_FINDING": "无明确发现",
    "QUALITY_INSUFFICIENT": "图片质量不足",
}
DOCTOR_RESULT_LABELS = {
    "true_polyp": "确认息肉候选",
    "false_positive": "AI 误报",
    "uncertain": "暂不确定",
    "residue_or_bubble": "残渣或泡沫",
    "bad_quality": "图像质量差",
    "normal": "未见需标注异常",
}
LOCAL_CONFIRMATION_LIMITATION = (
    "本系统未接入医院身份服务；本地医生复核确认不构成正式电子签名。"
)
POSITIVE_OR_UNCERTAIN_RESULTS = {"true_polyp", "uncertain"}
NEGATIVE_OR_NO_ABNORMALITY_RESULTS = {
    "false_positive",
    "normal",
    "residue_or_bubble",
}
_POLYP_STATUSES = {
    "HIGH_PRIORITY_POLYP",
    "MEDIUM_PRIORITY_POLYP",
    "POLYP_REVIEW",
    "LIKELY_FALSE_POSITIVE",
}
_RESIDUE_STATUSES = {"RESIDUE_HIGH", "CLEANLINESS_REVIEW"}


def _primary_class_for_status(status: str) -> str | None:
    """Return the evidence class required for a displayed V24 status."""
    if status in _POLYP_STATUSES:
        return "polyp"
    if status in _RESIDUE_STATUSES:
        return "residue"
    return None


def _coerce_trigger_score(value: Any) -> str:
    """Normalize a declared model score without guessing from legacy fields."""
    try:
        score = float(value)
    except (TypeError, ValueError):
        return ""
    return f"{score:.6f}" if 0.0 <= score <= 1.0 else ""


def _primary_trigger_score(row: Mapping[str, Any], status: str) -> tuple[str | None, str, bool]:
    """Use only an explicit score for the status' own evidence class.

    Older review CSV files carried a generic ``max_conf`` field. It cannot prove
    which finding class produced the score, so it must never be repurposed for a
    current clinical-review display.
    """
    expected_class = _primary_class_for_status(status)
    declared_class = str(row.get("primary_class") or "")
    if expected_class not in {"polyp", "residue"}:
        return None, "", False
    if declared_class and declared_class != expected_class:
        return expected_class, "", False
    primary_class = expected_class

    declared_scope = str(row.get("score_scope") or "")
    if declared_scope and declared_scope != primary_class:
        return primary_class, "", False
    if str(row.get("score_verified")).strip().lower() not in {"1", "true", "yes"}:
        return primary_class, "", False

    declared_available = row.get("model_trigger_score_available")
    if str(declared_available).strip().lower() in {"0", "false", "no"}:
        return primary_class, "", False

    explicit_score = _coerce_trigger_score(row.get("model_trigger_score"))
    if explicit_score:
        return primary_class, explicit_score, True

    # The current summary CSV preserves class-specific columns. They are a safe
    # fallback only when the displayed status and the column name agree.
    class_column = f"{primary_class}_model_trigger_score"
    class_score = _coerce_trigger_score(row.get(class_column))
    if class_score:
        return primary_class, class_score, True
    return primary_class, "", False


class ReviewPage(QWidget):
    report_saved = pyqtSignal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        store: ExamStore | None = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.rows: list[dict[str, str]] = []
        self.filtered_rows: list[dict[str, str]] = []
        self.current: dict[str, str] = {}
        self._package_index: dict[tuple[str, str], Path] = {}
        self._dirty = False
        self._loading_form = False
        self._restoring_selection = False
        self._leave_prompt_active = False
        self._restore_page_pending = False
        self._last_filter_index = 0
        self._form_snapshot: dict[str, str] = {}
        self._saved_keys: set[str] = set()
        self._latest_reviews: dict[str, dict[str, str]] = {}
        self._exam_context = {"patient_id": "", "exam_id": ""}
        self._reviewer_context = ""
        self._trusted_exam: dict[str, Any] = {}
        self._trusted_binding: dict[str, Any] = {}
        self._trusted_ocr_context: dict[str, Any] = {}
        self._current_db_review_id = ""
        self._current_report_id = ""
        self._validated_fusion_confirmation_id = ""
        self._guard_window: QWidget | None = None
        self._stack: QStackedWidget | None = None
        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(650)
        self._draft_timer.timeout.connect(self._autosave_working_draft)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(14)
        layout.addWidget(
            PageTitle(
                "医生复核",
                "选择一条待复核检查，核对图像与资料后记录医生判断，再生成本地医生复核记录。",
            )
        )

        toolbar = QFrame()
        toolbar.setObjectName("contentPanel")
        tools = QHBoxLayout(toolbar)
        tools.setContentsMargins(14, 12, 14, 12)
        queue_heading = QLabel("待复核队列", objectName="panelTitle")
        import_button = QPushButton("导入外部分析结果")
        import_button.setProperty("secondary", True)
        import_button.clicked.connect(self.import_source)
        self.filter_combo = QComboBox()
        self.filter_combo.addItem("全部状态", "")
        for status, label in STATUS_LABELS.items():
            self.filter_combo.addItem(label, status)
        self.filter_combo.currentIndexChanged.connect(self.apply_filter)
        self.source_label = QLabel("尚未载入复核数据")
        self.source_label.setWordWrap(True)
        tools.addWidget(queue_heading)
        tools.addWidget(import_button)
        tools.addWidget(QLabel("筛选"))
        tools.addWidget(self.filter_combo)
        tools.addWidget(self.source_label, 1)
        layout.addWidget(toolbar)

        splitter = QSplitter(Qt.Horizontal)
        left = QFrame()
        left.setObjectName("contentPanel")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(10, 10, 10, 10)
        left.setMinimumWidth(190)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["序号", "AI 辅助提示", "模型触发分数", "复核进度"]
        )
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 52)
        self.table.setColumnWidth(2, 104)
        self.table.setColumnWidth(3, 112)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._row_selected)
        left_layout.addWidget(self.table)
        splitter.addWidget(left)

        right = QFrame()
        right.setObjectName("contentPanel")
        right.setMinimumHeight(0)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(12, 12, 12, 12)
        right_layout.setSpacing(8)
        self.original_view = ImageView("原图", "选择左侧记录")
        self.annotated_view = ImageView("AI 标注图", "选择左侧记录")
        self.original_view.image_label.setMinimumSize(160, 150)
        self.annotated_view.image_label.setMinimumSize(160, 150)
        self.review_image_splitter = QSplitter(Qt.Horizontal)
        self.review_image_splitter.setChildrenCollapsible(False)
        self.review_image_splitter.addWidget(self.original_view)
        self.review_image_splitter.addWidget(self.annotated_view)
        self.review_image_splitter.setSizes([420, 420])
        self._review_images_stacked = False
        right_layout.addWidget(self.review_image_splitter)

        self.ai_summary = QLabel("AI 结果：--")
        self.ai_summary.setWordWrap(True)
        right_layout.addWidget(self.ai_summary)
        self.check_context_label = QLabel("当前检查：未绑定")
        self.check_context_label.setObjectName("reviewCheckContext")
        self.check_context_label.setWordWrap(True)
        right_layout.addWidget(self.check_context_label)
        form = QGridLayout()
        self.result_combo = QComboBox()
        self.result_combo.addItem("请选择医生判断", "")
        for code in DOCTOR_RESULTS:
            self.result_combo.addItem(DOCTOR_RESULT_LABELS[code], code)
        self.training_combo = QComboBox()
        self.training_combo.addItem("否", "no")
        self.training_combo.addItem("是", "yes")
        self.final_label = QLineEdit()
        self.final_label.setPlaceholderText("医生最终标签，可留空")
        self.quality_issue = QLineEdit()
        self.quality_issue.setPlaceholderText("例如：模糊、反光、遮挡")
        self.patient_id = QLineEdit()
        self.patient_id.setPlaceholderText("由当前检查自动带入")
        self.patient_id.setReadOnly(True)
        self.exam_id = QLineEdit()
        self.exam_id.setPlaceholderText("由当前检查自动带入")
        self.exam_id.setReadOnly(True)
        self.reviewer = QLineEdit()
        self.reviewer.setPlaceholderText("复核医生姓名/工号")
        self.exam_completeness = QComboBox()
        self.exam_completeness.addItem("请选择检查完整性", "")
        self.exam_completeness.addItem("检查完整", "complete")
        self.exam_completeness.addItem("检查不完整", "incomplete")
        self.readability = QComboBox()
        self.readability.addItem("请选择可判读性", "")
        self.readability.addItem("可判读", "readable")
        self.readability.addItem("不可判读", "unreadable")
        self.lesion_site = QLineEdit()
        self.lesion_site.setPlaceholderText("例如：乙状结肠")
        self.lesion_count = QLineEdit()
        self.lesion_count.setPlaceholderText("整数，例如：1")
        self.lesion_max_diameter = QLineEdit()
        self.lesion_max_diameter.setPlaceholderText("数值，例如：6.5")
        form.addWidget(QLabel("医生判断"), 0, 0)
        form.addWidget(self.result_combo, 0, 1)
        form.addWidget(QLabel("医生复核结论"), 1, 0)
        form.addWidget(self.final_label, 1, 1)
        form.addWidget(QLabel("质量问题"), 2, 0)
        form.addWidget(self.quality_issue, 2, 1)
        form.addWidget(QLabel("复核医生"), 3, 0)
        form.addWidget(self.reviewer, 3, 1)
        self.exam_completeness_label = QLabel("检查完整性（阴性/无异常必填）")
        form.addWidget(self.exam_completeness_label, 4, 0)
        form.addWidget(self.exam_completeness, 4, 1)
        self.readability_label = QLabel("可判读性（阴性/无异常必填）")
        form.addWidget(self.readability_label, 5, 0)
        form.addWidget(self.readability, 5, 1)
        self.lesion_site_label = QLabel("病灶部位（阳性/不确定必填）")
        form.addWidget(self.lesion_site_label, 6, 0)
        form.addWidget(self.lesion_site, 6, 1)
        self.lesion_count_label = QLabel("病灶数量（阳性/不确定必填）")
        form.addWidget(self.lesion_count_label, 7, 0)
        form.addWidget(self.lesion_count, 7, 1)
        self.lesion_diameter_label = QLabel("最大径（mm，阳性/不确定必填）")
        form.addWidget(self.lesion_diameter_label, 8, 0)
        form.addWidget(self.lesion_max_diameter, 8, 1)
        self.training_label = QLabel("纳入学习候选")
        self.training_combo.setToolTip("仅标记候选；仍需脱敏、质控和人工标注，软件不会自动重新训练模型。")
        form.addWidget(self.training_label, 9, 0)
        form.addWidget(self.training_combo, 9, 1)
        form.setColumnStretch(1, 1)
        right_layout.addLayout(form)
        self.result_requirement_hint = QLabel("请先选择医生判断，系统会显示本地复核确认所需字段。")
        self.result_requirement_hint.setObjectName("reviewCompletionHint")
        self.result_requirement_hint.setWordWrap(True)
        right_layout.addWidget(self.result_requirement_hint)
        self.review_basis_label = QLabel("复核依据", objectName="panelTitle")
        right_layout.addWidget(self.review_basis_label)
        self.review_basis = QPlainTextEdit()
        self.review_basis.setPlaceholderText("记录图像、检查所见及支持本次医生结论的依据。")
        self.review_basis.setMaximumHeight(84)
        right_layout.addWidget(self.review_basis)
        self.lesion_description_label = QLabel("病灶形态/描述（阳性/不确定必填）", objectName="panelTitle")
        right_layout.addWidget(self.lesion_description_label)
        self.lesion_description = QPlainTextEdit()
        self.lesion_description.setPlaceholderText("阳性或不确定结论时，记录病灶形态或描述。")
        self.lesion_description.setMaximumHeight(84)
        right_layout.addWidget(self.lesion_description)
        self.management_record_label = QLabel("处置记录（阳性/不确定必填）", objectName="panelTitle")
        right_layout.addWidget(self.management_record_label)
        self.management_record = QPlainTextEdit()
        self.management_record.setPlaceholderText("记录取样、切除、转诊、观察或未处置的原因。")
        self.management_record.setMaximumHeight(84)
        right_layout.addWidget(self.management_record)
        self.followup_advice_label = QLabel("随访/建议", objectName="panelTitle")
        right_layout.addWidget(self.followup_advice_label)
        self.followup_advice = QPlainTextEdit()
        self.followup_advice.setPlaceholderText("每行一条随访或建议；可明确记录“无”。")
        self.followup_advice.setMaximumHeight(84)
        right_layout.addWidget(self.followup_advice)
        # Kept as a compatibility alias for integrations that still access the legacy note widget.
        self.note = self.review_basis
        self.page_status = QLabel("请选择左侧记录")
        self.page_status.setWordWrap(True)
        right_layout.addWidget(self.page_status)
        self.completion_hint = QLabel("请选择医生判断并填写复核医生后即可保存。")
        self.completion_hint.setWordWrap(True)
        self.completion_hint.setObjectName("reviewCompletionHint")
        right_layout.addWidget(self.completion_hint)
        primary_actions = QHBoxLayout()
        self.save_button = QPushButton("保存本条复核")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(lambda: self.save_current())
        self.save_next_button = QPushButton("保存并下一条")
        self.save_next_button.setEnabled(False)
        self.save_next_button.clicked.connect(lambda: self.save_current(advance=True))
        self.advanced_check = QCheckBox("显示高级学习功能")
        self.advanced_check.toggled.connect(self._set_advanced_visible)
        self.candidates_button = QPushButton("生成再训练候选包")
        self.candidates_button.setProperty("secondary", True)
        self.candidates_button.clicked.connect(self.generate_candidates)
        primary_actions.addWidget(self.save_button)
        primary_actions.addWidget(self.save_next_button)
        primary_actions.addStretch(1)
        right_layout.addLayout(primary_actions)
        self.advanced_check.hide()
        self.candidates_button.hide()

        report_panel = QFrame()
        report_panel.setObjectName("guidePanel")
        report_layout = QVBoxLayout(report_panel)
        report_layout.setContentsMargins(14, 10, 14, 10)
        self.report_status = QLabel(
            "本地复核归档：完成医生复核后可生成草稿并进行本地医生复核确认；"
            + LOCAL_CONFIRMATION_LIMITATION
        )
        self.report_status.setWordWrap(True)
        self.draft_button = QPushButton("生成复核草稿")
        self.draft_button.setObjectName("generateDraftButton")
        self.draft_button.setProperty("secondary", True)
        self.draft_button.setEnabled(False)
        self.draft_button.clicked.connect(self.generate_review_draft)
        self.sign_button = QPushButton("本地医生复核确认并归档")
        self.sign_button.setObjectName("signArchiveButton")
        self.sign_button.setToolTip(LOCAL_CONFIRMATION_LIMITATION)
        self.sign_button.setEnabled(False)
        self.sign_button.clicked.connect(self.sign_and_archive)
        self.open_report_button = QPushButton("查看报告")
        self.open_report_button.setProperty("secondary", True)
        self.open_report_button.setEnabled(False)
        self.open_report_button.clicked.connect(self.open_current_report)
        report_layout.addWidget(self.report_status)
        report_actions = QHBoxLayout()
        report_actions.addWidget(self.draft_button)
        report_actions.addWidget(self.sign_button)
        report_actions.addWidget(self.open_report_button)
        report_actions.addStretch(1)
        report_layout.addLayout(report_actions)
        right_layout.addWidget(report_panel)
        right_scroll = QScrollArea()
        right_scroll.setObjectName("reviewFormScroll")
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.NoFrame)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        right_scroll.setMinimumWidth(270)
        right_scroll.setWidget(right)
        splitter.addWidget(right_scroll)
        splitter.setSizes([390, 620])
        layout.addWidget(splitter, 1)
        layout.addWidget(DisclaimerBar())
        self._form_widgets = (
            self.result_combo,
            self.training_combo,
            self.final_label,
            self.quality_issue,
            self.patient_id,
            self.exam_id,
            self.reviewer,
            self.exam_completeness,
            self.readability,
            self.lesion_site,
            self.lesion_count,
            self.lesion_max_diameter,
            self.review_basis,
            self.lesion_description,
            self.management_record,
            self.followup_advice,
        )
        self.result_combo.currentIndexChanged.connect(self._form_modified)
        self.result_combo.currentIndexChanged.connect(self._update_result_specific_fields)
        self.training_combo.currentIndexChanged.connect(self._form_modified)
        self.final_label.textChanged.connect(self._form_modified)
        self.quality_issue.textChanged.connect(self._form_modified)
        self.patient_id.textChanged.connect(self._form_modified)
        self.exam_id.textChanged.connect(self._form_modified)
        self.reviewer.textChanged.connect(self._form_modified)
        self.reviewer.textChanged.connect(self._update_formal_actions)
        self.exam_completeness.currentIndexChanged.connect(self._form_modified)
        self.readability.currentIndexChanged.connect(self._form_modified)
        self.lesion_site.textChanged.connect(self._form_modified)
        self.lesion_count.textChanged.connect(self._form_modified)
        self.lesion_max_diameter.textChanged.connect(self._form_modified)
        self.review_basis.textChanged.connect(self._form_modified)
        self.lesion_description.textChanged.connect(self._form_modified)
        self.management_record.textChanged.connect(self._form_modified)
        self.followup_advice.textChanged.connect(self._form_modified)
        self._set_form_enabled(False)
        self._set_advanced_visible(False)
        self._update_result_specific_fields()
        self.refresh_sources()
        QTimer.singleShot(0, self._install_leave_guard)

    def _set_advanced_visible(self, visible: bool) -> None:
        self.candidates_button.setVisible(visible)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not hasattr(self, "review_image_splitter"):
            return
        # Keep the paired images comparable at common 980px workstations.
        # The main window side bar leaves substantially less than the outer
        # window width for image comparison on common 980px workstations.
        stacked = self.width() < 960
        if stacked != self._review_images_stacked:
            self._review_images_stacked = stacked
            self.review_image_splitter.setOrientation(Qt.Vertical if stacked else Qt.Horizontal)
            self.review_image_splitter.setSizes([420, 420])

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def set_exam_context(
        self,
        exam: Mapping[str, Any] | None,
        *,
        clear_binding: bool = True,
    ) -> None:
        trusted = dict(exam or {})
        if clear_binding:
            self._trusted_binding = {}
            self._trusted_ocr_context = {}
            self._current_db_review_id = ""
            self._current_report_id = ""
            self._validated_fusion_confirmation_id = ""
            if self.current:
                self._clear_current()
        self._trusted_exam = trusted
        self._exam_context = {
            "patient_id": str(trusted.get("patient_id") or ""),
            "exam_id": str(trusted.get("exam_id") or ""),
        }
        if not self.current:
            self._apply_form_values(
                {
                    "doctor_result": "",
                    "use_for_training": "no",
                    **self._exam_context,
                    "reviewer": self._reviewer_context,
                }
            )
        self._sync_context_editability()
        self._update_check_context_label()
        self._update_formal_actions()

    def _update_check_context_label(self) -> None:
        exam_id = str(self._exam_context.get("exam_id") or "").strip()
        patient_id = str(self._exam_context.get("patient_id") or "").strip()
        exam_type = {
            "upper_gi_endoscopy": "胃镜",
            "colonoscopy": "结肠镜",
            "other_endoscopy": "消化内镜",
        }.get(str(self._trusted_exam.get("exam_type") or ""), "检查类型未记录")
        exam_time = str(self._trusted_exam.get("exam_time") or "日期未记录")
        if exam_id:
            self.check_context_label.setText(
                f"当前检查：{exam_id}　患者脱敏标识：{patient_id or '未填写'}\n"
                f"{exam_type}　{exam_time}"
            )
        else:
            self.check_context_label.setText("当前检查：未绑定；当前记录不能生成归档复核记录。")

    def _sync_context_editability(self) -> None:
        locked = bool(self._trusted_exam)
        for field in (self.patient_id, self.exam_id):
            field.setReadOnly(locked)
            field.setToolTip(
                "该字段来自当前检查上下文，不能在复核页修改。"
                if locked
                else "未绑定检查时可用于兼容记录；不能据此生成归档复核记录。"
            )

    def _set_form_enabled(self, enabled: bool) -> None:
        for widget in self._form_widgets:
            widget.setEnabled(enabled)
        self._update_save_actions()
        self._update_formal_actions()

    def _legacy_doctor_note(self) -> str:
        """Preserve a readable legacy value while new fields remain separately stored."""
        parts = (
            ("复核依据", self.review_basis.toPlainText().strip()),
            ("处置记录", self.management_record.toPlainText().strip()),
            ("随访/建议", self.followup_advice.toPlainText().strip()),
        )
        return "\n\n".join(f"{label}：\n{text}" for label, text in parts if text)

    def _form_values(self) -> dict[str, str]:
        return {
            "doctor_result": str(self.result_combo.currentData() or ""),
            "use_for_training": str(self.training_combo.currentData() or "no"),
            "final_label": self.final_label.text(),
            "quality_issue": self.quality_issue.text(),
            "patient_id": self.patient_id.text(),
            "exam_id": self.exam_id.text(),
            "reviewer": self.reviewer.text(),
            "exam_completeness": str(self.exam_completeness.currentData() or ""),
            "readability": str(self.readability.currentData() or ""),
            "lesion_site": self.lesion_site.text(),
            "lesion_count": self.lesion_count.text(),
            "lesion_max_diameter_mm": self.lesion_max_diameter.text(),
            "review_basis": self.review_basis.toPlainText(),
            "lesion_description": self.lesion_description.toPlainText(),
            "management_record": self.management_record.toPlainText(),
            "followup_advice": self.followup_advice.toPlainText(),
            "doctor_note": self._legacy_doctor_note(),
        }

    def _apply_form_values(self, values: dict[str, str]) -> None:
        self._loading_form = True
        try:
            result_index = self.result_combo.findData(values.get("doctor_result") or "")
            self.result_combo.setCurrentIndex(max(0, result_index))
            training_index = self.training_combo.findData(
                values.get("use_for_training") or "no"
            )
            self.training_combo.setCurrentIndex(max(0, training_index))
            self.final_label.setText(values.get("final_label", ""))
            self.quality_issue.setText(values.get("quality_issue", ""))
            self.patient_id.setText(values.get("patient_id", ""))
            self.exam_id.setText(values.get("exam_id", ""))
            self.reviewer.setText(values.get("reviewer", ""))
            completeness_index = self.exam_completeness.findData(
                values.get("exam_completeness") or ""
            )
            self.exam_completeness.setCurrentIndex(max(0, completeness_index))
            readability_index = self.readability.findData(values.get("readability") or "")
            self.readability.setCurrentIndex(max(0, readability_index))
            self.lesion_site.setText(values.get("lesion_site", ""))
            self.lesion_count.setText(values.get("lesion_count", ""))
            self.lesion_max_diameter.setText(values.get("lesion_max_diameter_mm", ""))
            self.review_basis.setPlainText(
                values.get("review_basis") or values.get("doctor_note", "")
            )
            self.lesion_description.setPlainText(values.get("lesion_description", ""))
            self.management_record.setPlainText(values.get("management_record", ""))
            self.followup_advice.setPlainText(values.get("followup_advice", ""))
        finally:
            self._loading_form = False
        self._update_save_actions()

    def _form_modified(self, *_args) -> None:
        if self._loading_form or not self.current:
            return
        self._set_dirty(True)
        self._draft_timer.start()
        self._update_save_actions()

    def _update_result_specific_fields(self, *_args) -> None:
        """Show only the structured inputs required by the selected review result."""
        result_code = str(self.result_combo.currentData() or "")
        has_result = bool(result_code)
        needs_lesion_record = result_code in POSITIVE_OR_UNCERTAIN_RESULTS
        needs_negative_quality = result_code in NEGATIVE_OR_NO_ABNORMALITY_RESULTS
        for widget in (
            self.review_basis_label,
            self.review_basis,
            self.followup_advice_label,
            self.followup_advice,
        ):
            widget.setVisible(has_result)
        for widget in (
            self.lesion_site_label,
            self.lesion_site,
            self.lesion_count_label,
            self.lesion_count,
            self.lesion_diameter_label,
            self.lesion_max_diameter,
            self.lesion_description_label,
            self.lesion_description,
            self.management_record_label,
            self.management_record,
        ):
            widget.setVisible(needs_lesion_record)
        for widget in (
            self.exam_completeness_label,
            self.exam_completeness,
            self.readability_label,
            self.readability,
        ):
            widget.setVisible(needs_negative_quality)
        if needs_lesion_record:
            self.result_requirement_hint.setText(
                "本地复核确认前需填写：病灶部位、数量、最大径、形态/描述和处置记录。"
            )
        elif needs_negative_quality:
            self.result_requirement_hint.setText(
                "本地复核确认前需填写：检查完整性和可判读性。"
            )
        else:
            self.result_requirement_hint.setText(
                "请先选择医生判断，系统会显示本地复核确认所需字段。"
            )

    def _update_save_actions(self) -> None:
        """Make the next required clinical input visible before a save attempt."""
        if not hasattr(self, "save_button"):
            return
        doctor_result = str(self.result_combo.currentData() or "")
        reviewer = self.reviewer.text().strip()
        can_save = bool(
            self.current
            and doctor_result in DOCTOR_RESULTS
            and reviewer
            and self._binding_keys_present()
        )
        self.save_button.setEnabled(can_save)
        self.save_next_button.setEnabled(can_save)
        if not hasattr(self, "completion_hint"):
            return
        if not self.current:
            self.completion_hint.setText("请选择左侧记录后开始复核。")
            return
        missing: list[str] = []
        if doctor_result not in DOCTOR_RESULTS:
            missing.append("医生判断")
        if not reviewer:
            missing.append("复核医生")
        if not self._binding_keys_present():
            missing.append("可信检查绑定")
        self.completion_hint.setText(
            "还缺：" + "、".join(missing)
            if missing
            else "可保存本条复核；本地医生复核确认前仍需补全结论、质量和结构化记录。"
        )

    @staticmethod
    def _draft_actor() -> str:
        return "local-ui-user"

    def _working_draft_binding(self) -> tuple[str, str, str] | None:
        if not self.store or not self.current or not self._binding_keys_present():
            return None
        exam_id = str(self._trusted_exam.get("exam_id") or "")
        ai_run_id = str(self._trusted_binding.get("ai_run_id") or "")
        media_id = str(self._trusted_binding.get("media_id") or "")
        return (exam_id, ai_run_id, media_id) if all((exam_id, ai_run_id, media_id)) else None

    def _working_draft_values(self) -> dict[str, str]:
        binding = self._working_draft_binding()
        if binding is None or self.store is None:
            return {}
        exam_id, ai_run_id, _media_id = binding
        try:
            draft = self.store.get_working_draft(exam_id, ai_run_id, self._draft_actor())
            if not draft:
                return {}
            payload = json.loads(str(draft.get("draft_json") or "{}"))
            if hash_payload(payload) != str(draft.get("draft_hash") or ""):
                raise ExamBindingError("DRAFT_HASH_MISMATCH", "本地复核草稿完整性校验失败。")
            if str(payload.get("record_key") or "") != str(self.current.get("record_key") or ""):
                return {}
            form = payload.get("form")
            if not isinstance(form, Mapping):
                return {}
            fields = {
                "doctor_result",
                "use_for_training",
                "final_label",
                "quality_issue",
                "reviewer",
                "doctor_note",
                "exam_completeness",
                "readability",
                "lesion_site",
                "lesion_count",
                "lesion_max_diameter_mm",
                "review_basis",
                "lesion_description",
                "management_record",
                "followup_advice",
            }
            return {key: str(form.get(key) or "") for key in fields if key in form}
        except Exception as exc:
            log_exception(exc, "ReviewPage._working_draft_values")
            self.page_status.setText("本地复核草稿无法恢复，当前未保存内容不会用于归档复核记录。")
            return {}

    def _autosave_working_draft(self) -> None:
        if not self._dirty or self._loading_form:
            return
        binding = self._working_draft_binding()
        if binding is None or self.store is None:
            return
        exam_id, ai_run_id, media_id = binding
        form = self._form_values()
        safe_form = {
            key: form[key]
            for key in (
                "doctor_result",
                "use_for_training",
                "final_label",
                "quality_issue",
                "reviewer",
                "doctor_note",
                "exam_completeness",
                "readability",
                "lesion_site",
                "lesion_count",
                "lesion_max_diameter_mm",
                "review_basis",
                "lesion_description",
                "management_record",
                "followup_advice",
            )
        }
        try:
            self.store.save_working_draft(
                exam_id,
                ai_run_id,
                media_id,
                {"record_key": self.current.get("record_key", ""), "form": safe_form},
                actor=self._draft_actor(),
            )
        except Exception as exc:
            log_exception(exc, "ReviewPage._autosave_working_draft")
            self.page_status.setText("未保存复核草稿暂未写入本地数据库，请先手动保存或检查日志。")

    def _clear_working_draft(self) -> None:
        binding = self._working_draft_binding()
        if binding is None or self.store is None:
            return
        try:
            self.store.clear_working_draft(binding[0], binding[1], self._draft_actor())
        except Exception as exc:
            log_exception(exc, "ReviewPage._clear_working_draft")

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = bool(dirty and self.current)
        self._update_current_status()
        self._update_formal_actions()

    def _status_for_row(self, row: dict[str, str]) -> str:
        key = row.get("record_key") or stable_record_key(row)
        if self.current and key == self.current.get("record_key") and self._dirty:
            return "有未保存修改"
        return "已保存" if key in self._saved_keys else "待复核"

    def _update_current_status(self) -> None:
        if not self.current:
            self.page_status.setText("请选择左侧记录")
            self.page_status.setStyleSheet("color: #60758a;")
        elif self._dirty:
            self.page_status.setText("有未保存修改")
            self.page_status.setStyleSheet("color: #a15c00; font-weight: 600;")
        elif self.current.get("record_key") in self._saved_keys:
            self.page_status.setText("本条复核已保存")
            self.page_status.setStyleSheet("color: #18724b; font-weight: 600;")
        else:
            self.page_status.setText("本条尚未保存")
            self.page_status.setStyleSheet("color: #60758a;")

        for index, row in enumerate(self.filtered_rows):
            item = self.table.item(index, 3)
            if item is not None:
                item.setText(self._status_for_row(row))

    def _refresh_saved_reviews(self) -> None:
        self._saved_keys.clear()
        self._latest_reviews.clear()
        for row in load_csv_rows(review_csv_path()):
            key = stable_record_key(row)
            fallback_key = stable_record_key(
                {**row, "record_key": "", "image_sha256": ""}
            )
            for identity in {key, fallback_key}:
                if identity:
                    self._saved_keys.add(identity)
                    self._latest_reviews[identity] = row

    def _remember_context(self) -> None:
        self._exam_context = {
            "patient_id": self.patient_id.text().strip(),
            "exam_id": self.exam_id.text().strip(),
        }
        self._reviewer_context = self.reviewer.text().strip()

    def _context_for(self, record: dict[str, str]) -> dict[str, str]:
        if self._trusted_exam:
            return {
                "exam_id": str(self._trusted_exam.get("exam_id") or ""),
                "patient_id": str(self._trusted_exam.get("patient_id") or ""),
                "reviewer": str(record.get("reviewer") or "").strip()
                or self._reviewer_context,
            }
        incoming_exam = str(record.get("exam_id") or "").strip()
        incoming_patient = str(record.get("patient_id") or "").strip()
        same_exam = not incoming_exam or incoming_exam == self._exam_context["exam_id"]
        return {
            "exam_id": incoming_exam or self._exam_context["exam_id"],
            "patient_id": (
                incoming_patient
                or (self._exam_context["patient_id"] if same_exam else "")
            ),
            "reviewer": str(record.get("reviewer") or "").strip()
            or self._reviewer_context,
        }

    def _restore_form_snapshot(self) -> None:
        if self._form_snapshot:
            self._apply_form_values(self._form_snapshot)

    def _confirm_unsaved_changes(self, action: str) -> bool:
        if not self._dirty:
            return True
        self._leave_prompt_active = True
        try:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("复核内容尚未保存")
            box.setText(f"当前复核表单已有修改。{action}前请选择处理方式。")
            save_button = box.addButton("保存", QMessageBox.AcceptRole)
            discard_button = box.addButton("放弃修改", QMessageBox.DestructiveRole)
            cancel_button = box.addButton("取消", QMessageBox.RejectRole)
            box.setDefaultButton(save_button)
            box.exec_()
            clicked = box.clickedButton()
            if clicked is save_button:
                return self.save_current()
            if clicked is discard_button:
                self._restore_form_snapshot()
                self._set_dirty(False)
                self._clear_working_draft()
                return True
            if clicked is cancel_button:
                return False
            return False
        finally:
            self._leave_prompt_active = False

    def _install_leave_guard(self) -> None:
        window = self.window()
        if window is self or window is self._guard_window:
            return
        if self._guard_window is not None:
            self._guard_window.removeEventFilter(self)
        self._guard_window = window
        self._guard_window.installEventFilter(self)
        parent = self.parentWidget()
        self._stack = None
        while parent is not None:
            if isinstance(parent, QStackedWidget):
                self._stack = parent
                break
            parent = parent.parentWidget()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if (
            watched is self._guard_window
            and event.type() == QEvent.Close
            and self._dirty
            and not self._leave_prompt_active
        ):
            if not self._confirm_unsaved_changes("退出软件"):
                event.ignore()
                return True
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._install_leave_guard()

    def hideEvent(self, event) -> None:  # noqa: N802
        if (
            self._dirty
            and not event.spontaneous()
            and not self._leave_prompt_active
            and not self._confirm_unsaved_changes("离开复核页面")
        ):
            self._restore_page_pending = True
            QTimer.singleShot(0, self._restore_review_page)
        super().hideEvent(event)

    def _restore_review_page(self) -> None:
        if not self._restore_page_pending:
            return
        self._restore_page_pending = False
        if self._stack is None:
            self._install_leave_guard()
        if self._stack is None:
            self.show()
            return
        index = self._stack.indexOf(self)
        navigate = getattr(self._guard_window, "navigate", None)
        if callable(navigate) and index >= 0:
            navigate(index)
        else:
            self._stack.setCurrentWidget(self)

    def refresh_sources(self) -> None:
        """Keep the live queue limited to explicitly imported/current analysis results.

        The V25 files are administrator demo material and must never be added to
        a real review queue automatically.
        """
        return

    def _build_package_index(self) -> None:
        root = v25_paths()["root"]
        self._package_index = (
            {(path.parent.name.lower(), path.name): path for path in root.rglob("*") if path.is_file()}
            if root.is_dir()
            else {}
        )

    def _resolve_path(self, value: str, kind: str = "") -> str:
        raw = Path(value)
        if raw.is_file():
            return str(raw)
        parts = list(raw.parts)
        lower_parts = [part.lower() for part in parts]
        package_name = "v25_doctor_review_package"
        if package_name in lower_parts:
            relative = parts[lower_parts.index(package_name) + 1 :]
            candidate = v25_paths()["root"].joinpath(*relative)
            if candidate.is_file():
                return str(candidate)
        candidate = self._package_index.get((kind.lower(), raw.name))
        if candidate is None:
            candidate = next(
                (path for (_, name), path in self._package_index.items() if name == raw.name),
                None,
            )
        return str(candidate) if candidate else value

    def _normalize(self, row: dict) -> dict[str, str]:
        raw_status = str(row.get("v24_status") or row.get("status") or "")
        presentation_status = str(row.get("presentation_status") or raw_status)
        primary_class, model_trigger_score, confidence_available = _primary_trigger_score(
            row, presentation_status
        )
        current_advice = "；".join(
            item for item in advice_for_status(presentation_status) if item != DISCLAIMER
        )
        fused = row.get("fused_results") or []
        evidence = row.get("evidence_models") or ""
        if not evidence and isinstance(fused, list):
            evidence = "、".join(
                sorted(
                    {
                        str(model)
                        for item in fused
                        if isinstance(item, dict)
                        for model in item.get("evidence_models", [])
                    }
                )
            )
        quality = row.get("quality") or {}
        quality_issues = row.get("quality_issues") or row.get("quality_issue") or (
            "；".join(quality.get("issues") or []) if isinstance(quality, dict) else ""
        )
        normalized = {
            "image": self._resolve_path(
                str(row.get("image") or row.get("original_image") or ""), "original"
            ),
            "annotated_image": self._resolve_path(
                str(row.get("annotated_image") or ""), "annotated"
            ),
            "status": raw_status,
            "v24_status": raw_status,
            "presentation_status": presentation_status,
            "primary_class": primary_class or "",
            "model_trigger_score": model_trigger_score,
            # Kept only for stored-review compatibility. New displays read the
            # explicit class-specific field above, never generic max_conf.
            "max_conf": model_trigger_score or "0",
            "confidence_available": str(confidence_available).lower(),
            "ai_suggestion": current_advice,
            "evidence_models": str(evidence),
            "quality_issue": str(quality_issues),
            "source_json": str(
                row.get("source_json") or row.get("json_path") or row.get("json") or ""
            ),
            "model_versions": str(
                row.get("model_versions") or "未提供运行来源"
            ),
            "doctor_result": str(row.get("doctor_result") or ""),
            "doctor_note": str(row.get("doctor_note") or ""),
            "exam_completeness": str(row.get("exam_completeness") or ""),
            "readability": str(row.get("readability") or ""),
            "lesion_site": str(row.get("lesion_site") or ""),
            "lesion_count": str(row.get("lesion_count") or ""),
            "lesion_max_diameter_mm": str(row.get("lesion_max_diameter_mm") or ""),
            "review_basis": str(row.get("review_basis") or ""),
            "lesion_description": str(row.get("lesion_description") or ""),
            "management_record": str(row.get("management_record") or ""),
            "followup_advice": str(row.get("followup_advice") or ""),
            "use_for_training": str(row.get("use_for_training") or "no"),
            "final_label": str(row.get("final_label") or ""),
            "patient_id": str(row.get("patient_id") or ""),
            "exam_id": str(row.get("exam_id") or ""),
            "reviewer": str(row.get("reviewer") or ""),
            "image_sha256": str(row.get("image_sha256") or ""),
            "error": str(row.get("error") or ""),
            "model_execution": (
                dict(row.get("model_execution") or {})
                if isinstance(row.get("model_execution"), Mapping)
                else {}
            ),
        }
        normalized["record_key"] = stable_record_key({**row, **normalized})
        return normalized

    def load_v25(self) -> None:
        if not self._confirm_unsaved_changes("载入内置复核报告"):
            return
        source = v25_paths()["csv"]
        self._build_package_index()
        rows = load_csv_rows(source)
        if not rows:
            QMessageBox.warning(self, "无法载入", f"未读取到内置复核数据：\n{source}")
            return
        self.rows = [self._normalize(row) for row in rows]
        self._refresh_saved_reviews()
        self.source_label.setText(f"内置复核报告：{len(self.rows)} 条")
        self.apply_filter(guard=False)

    def import_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "导入AI分析结果",
            "",
            "结果文件 (*.csv *.json)",
        )
        if not path:
            return
        source = Path(path)
        try:
            if source.suffix.lower() == ".csv":
                raw_rows = load_csv_rows(source)
            else:
                data = json.loads(source.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    raw_rows = data
                elif isinstance(data, dict) and isinstance(data.get("results"), list):
                    raw_rows = data["results"]
                else:
                    raw_rows = [data]
            if not self._confirm_unsaved_changes("导入新的复核数据"):
                return
            normalized_rows = [
                self._normalize(row) for row in raw_rows if isinstance(row, dict)
            ]
            self.rows = [row for row in normalized_rows if is_reviewable_result(row)]
            rejected_count = len(normalized_rows) - len(self.rows)
            self._refresh_saved_reviews()
            self.source_label.setText(
                f"{source.name}：可复核 {len(self.rows)} 条，"
                f"已拒绝 {rejected_count} 条不可判读/错误结果"
            )
            self.apply_filter(guard=False)
        except Exception as exc:
            log_exception(exc, f"ReviewPage.import_source path={source}")
            QMessageBox.warning(self, "导入失败", str(exc))

    def apply_filter(self, _index: int | None = None, guard: bool = True) -> None:
        requested_index = self.filter_combo.currentIndex()
        if guard and self._dirty and not self._confirm_unsaved_changes("更改筛选条件"):
            with QSignalBlocker(self.filter_combo):
                self.filter_combo.setCurrentIndex(self._last_filter_index)
            self._restore_current_selection()
            return
        self._last_filter_index = requested_index
        status = str(self.filter_combo.currentData() or "")
        self.filtered_rows = [
            row
            for row in self.rows
            if not status
            or row.get("status") == status
            or row.get("presentation_status") == status
        ]
        with QSignalBlocker(self.table):
            self.table.clearSelection()
            self.table.setRowCount(len(self.filtered_rows))
            for index, row in enumerate(self.filtered_rows):
                try:
                    confidence = f"{float(row.get('model_trigger_score') or 0):.1%}"
                except (TypeError, ValueError):
                    confidence = "--"
                if row.get("confidence_available") != "true":
                    confidence = "--"
                values = [
                    str(index + 1),
                    STATUS_LABELS.get(
                        row.get("presentation_status", ""),
                        row.get("presentation_status") or row.get("status", ""),
                    ),
                    confidence,
                    self._status_for_row(row),
                ]
                for column, value in enumerate(values):
                    self.table.setItem(index, column, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(0, 52)
        self.table.setColumnWidth(2, 104)
        self.table.setColumnWidth(3, 112)
        self._clear_current()

    def _clear_current(self) -> None:
        self.current = {}
        self._trusted_binding = {}
        self._trusted_ocr_context = {}
        self._current_db_review_id = ""
        self._current_report_id = ""
        self._form_snapshot = {}
        self._apply_form_values(
            {
                "doctor_result": "",
                "use_for_training": "no",
                "patient_id": self._exam_context["patient_id"],
                "exam_id": self._exam_context["exam_id"],
                "reviewer": self._reviewer_context,
            }
        )
        self.ai_summary.setText("AI 结果：--")
        self.original_view.clear("选择左侧记录")
        self.annotated_view.clear("选择左侧记录")
        self._set_form_enabled(False)
        self._set_dirty(False)

    def _restore_current_selection(self) -> None:
        current_key = self.current.get("record_key")
        if not current_key:
            return
        self._restoring_selection = True
        try:
            with QSignalBlocker(self.table):
                self.table.clearSelection()
                for index, row in enumerate(self.filtered_rows):
                    if row.get("record_key") == current_key:
                        self.table.selectRow(index)
                        break
        finally:
            self._restoring_selection = False

    def _row_selected(self) -> None:
        if self._restoring_selection:
            return
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            return
        index = selected[0].row()
        if not 0 <= index < len(self.filtered_rows):
            return
        target = self.filtered_rows[index]
        if target.get("record_key") == self.current.get("record_key"):
            return
        if not self._confirm_unsaved_changes("切换复核记录"):
            self._restore_current_selection()
            return
        self._trusted_binding = {}
        self._current_db_review_id = ""
        self._current_report_id = ""
        self._load_current_result(target)

    def set_current_result(
        self,
        result: dict,
        *,
        exam_context: Mapping[str, Any] | None = None,
        image_binding: Mapping[str, Any] | None = None,
        ocr_context: Mapping[str, Any] | None = None,
    ) -> bool:
        reviewable, reason = reviewability(result)
        if not reviewable:
            QMessageBox.warning(self, "结果不可进入待复核", reason)
            return False
        if not self._confirm_unsaved_changes("打开新的复核记录"):
            return False
        self._trusted_exam = dict(exam_context or {})
        self._trusted_binding = dict(image_binding or {})
        self._trusted_ocr_context = dict(ocr_context or {})
        self._current_db_review_id = ""
        self._current_report_id = ""
        self._validated_fusion_confirmation_id = ""
        if self._trusted_exam:
            self._exam_context = {
                "patient_id": str(self._trusted_exam.get("patient_id") or ""),
                "exam_id": str(self._trusted_exam.get("exam_id") or ""),
            }
        self._sync_context_editability()
        self._update_check_context_label()
        self._load_current_result(result)
        return True

    def _load_current_result(self, result: dict) -> None:
        self.current = self._normalize(result)
        saved = self._latest_reviews.get(self.current["record_key"], {})
        working_draft = self._working_draft_values()

        def saved_value(field: str, default: str = "") -> str:
            if field in working_draft:
                return str(working_draft.get(field) or "")
            if saved:
                return str(saved.get(field) or "")
            return str(default or "")

        self.original_view.set_image(self.current.get("image", ""))
        self.annotated_view.set_image(self.current.get("annotated_image", ""))
        status = self.current.get("presentation_status") or self.current.get("status", "")
        try:
            confidence_text = f"{float(self.current.get('model_trigger_score') or 0):.1%}"
        except (TypeError, ValueError):
            confidence_text = "--"
        score_text = (
            f"{confidence_text}（AI提示强弱，不是患病概率）"
            if self.current.get("confidence_available") == "true"
            else "不适用（未形成AI提示分数）"
        )
        self.ai_summary.setText(
            f"AI 结果：{STATUS_LABELS.get(status, status)}　"
            f"AI提示强弱：{score_text}\n"
            f"AI依据：{self.current.get('evidence_models') or '未提供'}　"
            f"质量问题：{self.current.get('quality_issue') or '未记录'}\n"
            f"当前规则建议：{self.current.get('ai_suggestion') or '请结合原图复核。'}"
        )
        self.ai_summary.setText(
            f"AI 辅助提示：{STATUS_LABELS.get(status, status)}\n"
            f"图像质量：{self.current.get('quality_issue') or '未记录'}\n"
            f"建议复核事项：{self.current.get('ai_suggestion') or '请结合原图复核。'}"
        )
        evidence_class_label = {
            "polyp": "息肉候选区域",
            "residue": "残渣、泡沫或遮挡区域",
        }.get(self.current.get("primary_class"), "未形成可验证的主类别证据")
        self.ai_summary.setText(
            "\n".join(
                (
                    f"AI 辅助提示：{STATUS_LABELS.get(status, status)}",
                    f"对应证据类别：{evidence_class_label}",
                    f"模型触发分数：{score_text}",
                    f"图像质量：{self.current.get('quality_issue') or '未记录明显质量问题'}",
                    f"建议复核事项：{self.current.get('ai_suggestion') or '请结合原图与检查资料复核。'}",
                )
            )
        )
        effective_context = self._context_for({**self.current, **saved})
        doctor_result = saved_value("doctor_result", self.current.get("doctor_result", ""))
        if doctor_result not in DOCTOR_RESULTS:
            doctor_result = ""
        self._apply_form_values(
            {
                "doctor_result": doctor_result,
                "use_for_training": saved_value(
                    "use_for_training", self.current.get("use_for_training", "no")
                ),
                "final_label": saved_value(
                    "final_label", self.current.get("final_label", "")
                ),
                "quality_issue": saved_value(
                    "quality_issue", self.current.get("quality_issue", "")
                ),
                "patient_id": effective_context["patient_id"],
                "exam_id": effective_context["exam_id"],
                "reviewer": effective_context["reviewer"],
                "exam_completeness": saved_value(
                    "exam_completeness", self.current.get("exam_completeness", "")
                ),
                "readability": saved_value(
                    "readability", self.current.get("readability", "")
                ),
                "lesion_site": saved_value(
                    "lesion_site", self.current.get("lesion_site", "")
                ),
                "lesion_count": saved_value(
                    "lesion_count", self.current.get("lesion_count", "")
                ),
                "lesion_max_diameter_mm": saved_value(
                    "lesion_max_diameter_mm",
                    self.current.get("lesion_max_diameter_mm", ""),
                ),
                "review_basis": saved_value(
                    "review_basis", self.current.get("review_basis", "")
                ),
                "lesion_description": saved_value(
                    "lesion_description", self.current.get("lesion_description", "")
                ),
                "management_record": saved_value(
                    "management_record", self.current.get("management_record", "")
                ),
                "followup_advice": saved_value(
                    "followup_advice", self.current.get("followup_advice", "")
                ),
                "doctor_note": saved_value(
                    "doctor_note", self.current.get("doctor_note", "")
                ),
            }
        )
        self._remember_context()
        self._form_snapshot = self._form_values()
        self._set_form_enabled(True)
        self._set_dirty(False)
        self._sync_database_state()
        if working_draft:
            self.page_status.setText("已恢复本地未保存复核草稿，请核对后手动保存或完成本地复核确认。")

    def _binding_keys_present(self) -> bool:
        required_exam = {"exam_id", "patient_id", "info_hash"}
        required_binding = {
            "exam_id",
            "exam_info_hash",
            "media_id",
            "ai_run_id",
            "source_hash",
            "result",
        }
        return bool(
            self.store
            and self.current
            and required_exam.issubset(self._trusted_exam)
            and required_binding.issubset(self._trusted_binding)
        )

    def _validated_binding(
        self,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        if self.store is None:
            raise ExamBindingError(
                "STORE_UNAVAILABLE", "检查数据库未启用，不能生成归档复核记录。"
            )
        if not self.current:
            raise ExamBindingError("REVIEW_EMPTY", "尚未选择待复核记录。")
        if not self._binding_keys_present():
            raise ExamBindingError(
                "EXAM_UNBOUND",
                "当前记录没有可信的检查和图像绑定；仅可保存兼容记录，不能生成归档复核记录。",
            )

        exam_id = str(self._trusted_exam.get("exam_id") or "")
        info_hash = str(self._trusted_exam.get("info_hash") or "")
        binding = self._trusted_binding
        if (
            str(binding.get("exam_id") or "") != exam_id
            or str(binding.get("exam_info_hash") or "") != info_hash
        ):
            raise ExamBindingError(
                "EXAM_MISMATCH", "图像结果与当前检查不一致，已阻止写入和本地复核确认。"
            )

        exam = self.store.get_exam(exam_id)
        run = self.store.get_ai_run(str(binding.get("ai_run_id") or ""))
        media = self.store.get_media(str(binding.get("media_id") or ""))
        if (
            exam.get("info_hash") != info_hash
            or run.get("exam_id") != exam_id
            or media.get("exam_id") != exam_id
            or run.get("media_id") != media.get("media_id")
        ):
            raise ExamBindingError(
                "EXAM_MISMATCH", "数据库中的检查、图像和AI运行关系不一致，已阻止写入。"
            )
        source_hash = str(binding.get("source_hash") or "")
        if (
            source_hash != str(media.get("source_hash") or "")
            or source_hash != str(run.get("source_hash") or "")
        ):
            raise ExamBindingError(
                "SOURCE_HASH_MISMATCH", "图像来源哈希不一致，已阻止写入和本地复核确认。"
            )
        result = binding.get("result")
        if not isinstance(result, Mapping) or hash_payload(dict(result)) != run.get(
            "result_hash"
        ):
            raise ExamBindingError(
                "AI_RUN_MISMATCH", "当前AI结果与数据库运行记录不一致，已阻止写入。"
            )
        current_image = str(self.current.get("image") or "")
        if not current_image or sha256_file(current_image) != source_hash:
            raise ExamBindingError(
                "SOURCE_HASH_MISMATCH", "当前复核原图与已绑定图像不同，已阻止写入。"
            )
        return exam, run, media

    def _latest_sqlite_review(self) -> dict[str, Any]:
        if self.store is None or not self._trusted_binding:
            return {}
        exam_id = str(self._trusted_exam.get("exam_id") or "")
        ai_run_id = str(self._trusted_binding.get("ai_run_id") or "")
        if not exam_id or not ai_run_id:
            return {}
        rows = self.store.list_reviews(exam_id, ai_run_id=ai_run_id)
        return max(
            rows,
            key=lambda item: (str(item.get("created_at") or ""), int(item.get("revision") or 0)),
            default={},
        )

    def _latest_report(self) -> dict[str, Any]:
        if self.store is None or not self._trusted_binding:
            return {}
        exam_id = str(self._trusted_exam.get("exam_id") or "")
        ai_run_id = str(self._trusted_binding.get("ai_run_id") or "")
        if not exam_id or not ai_run_id:
            return {}
        matched: list[dict[str, Any]] = []
        for row in self.store.list_reports(exam_id):
            try:
                content = json.loads(str(row.get("content_json") or "{}"))
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if str(content.get("ai_run_id") or "") == ai_run_id:
                matched.append(row)
        return max(
            matched,
            key=lambda item: (str(item.get("created_at") or ""), int(item.get("revision") or 0)),
            default={},
        )

    def _sync_database_state(self) -> None:
        try:
            self._validated_binding()
            review = self._latest_sqlite_review()
            report = self._latest_report()
            self._current_db_review_id = str(review.get("review_id") or "")
            self._current_report_id = str(report.get("report_id") or "")
        except ExamBindingError:
            self._current_db_review_id = ""
            self._current_report_id = ""
        self._update_formal_actions()

    def _update_formal_actions(self, *_args) -> None:
        if not hasattr(self, "draft_button"):
            return
        basic = self._binding_keys_present()
        has_reviewer = bool(self.reviewer.text().strip()) if hasattr(self, "reviewer") else False
        self.draft_button.setEnabled(basic and has_reviewer)
        report: dict[str, Any] = {}
        if basic and self.store is not None and self._current_report_id:
            try:
                report = self.store.get_report(self._current_report_id)
            except ExamBindingError:
                report = {}
        can_confirm = False
        if basic and has_reviewer and report.get("status") == "draft":
            try:
                self._validate_formal_signing(self._doctor_payload())
                can_confirm = True
            except ExamBindingError:
                can_confirm = False
        self.sign_button.setEnabled(can_confirm)
        self.sign_button.setToolTip(
            LOCAL_CONFIRMATION_LIMITATION
            if can_confirm
            else "请先补全本地复核确认所需的结论、质量、依据及结构化记录。"
        )
        report_path = Path()
        if report:
            try:
                report_content = json.loads(str(report.get("content_json") or "{}"))
                report_path = Path(str(report_content.get("html_path") or ""))
            except (TypeError, ValueError, json.JSONDecodeError):
                report_path = Path()
        self.open_report_button.setEnabled(bool(report and report_path.is_file()))
        if not self.current:
            text = "复核记录：请选择待复核记录"
        elif not basic:
            text = "复核记录：未建立可信检查绑定，仅可保存兼容复核记录"
        elif not has_reviewer:
            text = "复核记录：填写复核医生后可生成草稿"
        elif report:
            labels = {
                "draft": "复核草稿",
                "signed": "已本地复核确认",
                "corrected": "已更正",
                "archived": "已本地归档",
            }
            text = (
                f"复核记录：{labels.get(str(report.get('status')), report.get('status'))} "
                f"v{report.get('revision')}"
            )
        else:
            text = "复核记录：可信检查已绑定，可生成复核草稿"
        self.report_status.setText(text)

    def _doctor_payload(self) -> dict[str, Any]:
        result_code = str(self.result_combo.currentData() or "")
        if result_code not in DOCTOR_RESULTS:
            raise ExamBindingError("REVIEW_RESULT_MISSING", "请先选择医生判断。")
        conclusion = self.final_label.text().strip() or DOCTOR_RESULT_LABELS[result_code]
        review_basis = self.review_basis.toPlainText().strip()
        management_record = self.management_record.toPlainText().strip()
        followup_advice = self.followup_advice.toPlainText().strip()
        lesion_count = self.lesion_count.text().strip()
        lesion_size = self.lesion_max_diameter.text().strip()
        lesions: list[dict[str, str]] = []
        if result_code in POSITIVE_OR_UNCERTAIN_RESULTS and any(
            (
                self.lesion_site.text().strip(),
                lesion_count,
                lesion_size,
                self.lesion_description.toPlainText().strip(),
                management_record,
            )
        ):
            lesions.append(
                {
                    "location": self.lesion_site.text().strip(),
                    "count": lesion_count,
                    "max_diameter": lesion_size,
                    "description": self.lesion_description.toPlainText().strip(),
                    "size": (
                        f"数量 {lesion_count}；最大径 {lesion_size} mm"
                        if lesion_count or lesion_size
                        else ""
                    ),
                    "doctor_assessment": conclusion,
                    "handling": management_record,
                }
            )
        recommendations = [
            line.strip(" -\t")
            for line in followup_advice.splitlines()
            if line.strip(" -\t")
        ]
        return {
            "reviewer": self.reviewer.text().strip(),
            "final_conclusion": conclusion,
            "recommendations": recommendations,
            "review_note": self._legacy_doctor_note(),
            "review_basis": review_basis,
            "management_record": management_record,
            "followup_advice": followup_advice,
            "image_quality": self.quality_issue.text().strip(),
            "doctor_result": result_code,
            "exam_completeness": str(self.exam_completeness.currentData() or ""),
            "readability": str(self.readability.currentData() or ""),
            "lesion_site": self.lesion_site.text().strip(),
            "lesion_count": lesion_count,
            "lesion_max_diameter_mm": lesion_size,
            "lesion_description": self.lesion_description.toPlainText().strip(),
            "lesions": lesions,
            "electronic_signature": False,
            "confirmation_mode": "local_doctor_review_confirmation",
            "confirmation_limitation": LOCAL_CONFIRMATION_LIMITATION,
        }

    def _validate_formal_signing(self, doctor: Mapping[str, Any]) -> None:
        missing: list[str] = []
        if not self.final_label.text().strip():
            missing.append("医生复核结论")
        if not self.quality_issue.text().strip():
            missing.append("图像质量结论")
        if not self.review_basis.toPlainText().strip():
            missing.append("复核依据")
        result_code = str(doctor.get("doctor_result") or "")
        if result_code in POSITIVE_OR_UNCERTAIN_RESULTS:
            if not self.lesion_site.text().strip():
                missing.append("病灶部位")
            count = self.lesion_count.text().strip()
            if not re.fullmatch(r"[1-9]\d*", count):
                missing.append("病灶数量（正整数）")
            diameter = self.lesion_max_diameter.text().strip()
            if not re.fullmatch(r"(?:0|[1-9]\d*)(?:\.\d+)?", diameter) or float(
                diameter or 0
            ) <= 0:
                missing.append("最大径（mm，正数）")
            if not self.lesion_description.toPlainText().strip():
                missing.append("病灶形态/描述")
            if not self.management_record.toPlainText().strip():
                missing.append("处置记录")
        elif result_code in NEGATIVE_OR_NO_ABNORMALITY_RESULTS:
            if not str(self.exam_completeness.currentData() or ""):
                missing.append("检查完整性")
            if not str(self.readability.currentData() or ""):
                missing.append("可判读性")
        if missing:
            raise ExamBindingError(
                "FORMAL_REPORT_FIELDS_MISSING",
                "本地医生复核确认前必须明确填写：" + "、".join(missing) + "。",
            )
        if not str(doctor.get("reviewer") or "").strip():
            raise ExamBindingError("REVIEWER_MISSING", "本地医生复核确认前必须填写复核医生。")

    def _persist_sqlite_review(self, *, sign_status: str = "draft") -> dict[str, Any]:
        exam, run, media = self._validated_binding()
        doctor = self._doctor_payload()
        reviewer = str(doctor.get("reviewer") or "")
        if not reviewer:
            raise ExamBindingError(
                "REVIEWER_MISSING", "未填写复核医生；兼容记录可保存，但不能写入正式复核链。"
            )
        evidence = self._review_evidence(exam, run, media, doctor)
        latest = self._latest_sqlite_review()
        if latest:
            saved = self.store.create_review_revision(
                latest["review_id"],
                reviewer,
                doctor["final_conclusion"],
                evidence,
                sign_status=sign_status,
                actor=reviewer,
            )
        else:
            saved = self.store.create_review(
                exam["exam_id"],
                reviewer,
                doctor["final_conclusion"],
                evidence,
                ai_run_id=run["ai_run_id"],
                sign_status=sign_status,
                actor=reviewer,
            )
        self._current_db_review_id = str(saved["review_id"])
        return saved

    @staticmethod
    def _review_evidence(
        exam: Mapping[str, Any],
        run: Mapping[str, Any],
        media: Mapping[str, Any],
        doctor: Mapping[str, Any],
    ) -> dict[str, Any]:
        return {
            "exam_info_hash": exam["info_hash"],
            "media_id": media["media_id"],
            "ai_run_id": run["ai_run_id"],
            "source_hash": media["source_hash"],
            "doctor_result": doctor["doctor_result"],
            "quality_issue": doctor["image_quality"],
            "doctor_note": doctor["review_note"],
            "review_basis": doctor["review_basis"],
            "management_record": doctor["management_record"],
            "followup_advice": doctor["followup_advice"],
            "exam_completeness": doctor["exam_completeness"],
            "readability": doctor["readability"],
            "lesion_site": doctor["lesion_site"],
            "lesion_count": doctor["lesion_count"],
            "lesion_max_diameter_mm": doctor["lesion_max_diameter_mm"],
            "lesion_description": doctor["lesion_description"],
            "lesions": doctor["lesions"],
            "electronic_signature": False,
            "confirmation_mode": "local_doctor_review_confirmation",
            "confirmation_limitation": LOCAL_CONFIRMATION_LIMITATION,
        }

    def save_current(self, advance: bool = False) -> bool:
        if not self.current:
            return False
        reviewable, reason = reviewability(self.current)
        if not reviewable:
            QMessageBox.warning(self, "不可保存为复核记录", reason)
            return False
        doctor_result = str(self.result_combo.currentData() or "")
        if doctor_result not in DOCTOR_RESULTS:
            QMessageBox.warning(self, "无法保存", "请先选择医生判断。")
            return False
        record = {
            **self.current,
            "doctor_result": doctor_result,
            "doctor_note": self._legacy_doctor_note(),
            "use_for_training": self.training_combo.currentData(),
            "quality_issue": self.quality_issue.text().strip(),
            "final_label": self.final_label.text().strip(),
            "patient_id": self.patient_id.text().strip(),
            "exam_id": self.exam_id.text().strip(),
            "reviewer": self.reviewer.text().strip(),
            "exam_completeness": str(self.exam_completeness.currentData() or ""),
            "readability": str(self.readability.currentData() or ""),
            "lesion_site": self.lesion_site.text().strip(),
            "lesion_count": self.lesion_count.text().strip(),
            "lesion_max_diameter_mm": self.lesion_max_diameter.text().strip(),
            "review_basis": self.review_basis.toPlainText().strip(),
            "lesion_description": self.lesion_description.toPlainText().strip(),
            "management_record": self.management_record.toPlainText().strip(),
            "followup_advice": self.followup_advice.toPlainText().strip(),
        }
        if not self._binding_keys_present():
            message = "当前记录未绑定可信的检查、原始图像和图像分析记录，不能保存为业务复核。"
            self.page_status.setText(f"保存已阻止：{message}")
            self.page_status.setStyleSheet("color: #b42318; font-weight: 700;")
            QMessageBox.warning(self, "检查级记录未保存", message)
            return False
        try:
            database_review = self._persist_sqlite_review(sign_status="draft")
        except ExamBindingError as exc:
            self._current_db_review_id = ""
            self.page_status.setText(f"保存失败：{exc.user_message}")
            self.page_status.setStyleSheet("color: #b42318; font-weight: 700;")
            QMessageBox.warning(self, "检查级记录未保存", exc.user_message)
            return False
        except Exception as exc:
            log_exception(exc, "ReviewPage.save_current.sqlite")
            self._current_db_review_id = ""
            self.page_status.setText("保存失败：检查数据库写入失败，请查看错误日志。")
            self.page_status.setStyleSheet("color: #b42318; font-weight: 700;")
            QMessageBox.critical(
                self,
                "检查级记录未保存",
                "检查数据库写入失败，未显示为保存成功。请查看错误日志。",
            )
            return False
        try:
            path: Path | str | None = None
            compatibility_note = "业务复核已写入检查级数据库"
            latest = record
            previous_key = self.current.get("record_key", "")
            saved_key = stable_record_key(latest)
            self.current["record_key"] = saved_key
            self._saved_keys.update(key for key in (previous_key, saved_key) if key)
            self._latest_reviews[saved_key] = latest
            self._remember_context()
            self._form_snapshot = self._form_values()
            self._set_dirty(False)
            self._clear_working_draft()
            database_note = f"检查数据库已保存复核 v{database_review['revision']}"
            moved = self._advance_to_next() if advance else False
            if latest.get("conflict_flag") == "yes":
                message = "保存成功；结论与上一版本不同，已取消训练候选标记"
            elif moved:
                message = "上一条已保存，已进入下一条"
            elif advance:
                message = "保存成功，当前已是最后一条"
            else:
                message = "保存成功"
            self.page_status.setText(f"{message}；{database_note}；{compatibility_note}")
            self.page_status.setStyleSheet("color: #18724b; font-weight: 600;")
            self.page_status.setToolTip(str(path or ""))
            self._update_formal_actions()
            return True
        except Exception as exc:
            log_exception(exc, "ReviewPage.save_current")
            QMessageBox.critical(self, "保存失败", f"{exc}\n\n原记录未被覆盖。")
            return False

    @staticmethod
    def _safe_component(value: str) -> str:
        normalized = re.sub(r"[<>:\"/\\|?*\x00-\x1f]+", "_", str(value or ""))
        return normalized.strip(" ._")[:80] or "未编号"

    def _report_output_dir(self, exam_id: str, ai_run_id: str) -> Path:
        return (
            data_root()
            / "outputs"
            / "reports"
            / self._safe_component(exam_id)
            / self._safe_component(ai_run_id)
        )

    def _validated_ocr_fields(self) -> dict[str, Any]:
        self._validated_fusion_confirmation_id = ""
        if not self._trusted_ocr_context:
            return {}
        if self.store is None:
            raise ExamBindingError(
                "STORE_UNAVAILABLE", "检查数据库未启用，不能核对 OCR 报告来源。"
            )
        context = self._trusted_ocr_context
        result = context.get("result")
        if not isinstance(result, Mapping) or not result.get("ocr_success"):
            raise ExamBindingError(
                "OCR_RESULT_INVALID", "关联的 OCR 结果无有效文字，已阻止写入归档复核记录。"
            )
        exam_id = str(self._trusted_exam.get("exam_id") or "")
        info_hash = str(self._trusted_exam.get("info_hash") or "")
        document = self.store.get_ocr_document(
            str(context.get("ocr_document_id") or "")
        )
        if (
            str(context.get("exam_id") or "") != exam_id
            or str(context.get("exam_info_hash") or "") != info_hash
            or str(document.get("exam_id") or "") != exam_id
            or str(document.get("exam_info_hash") or "") != info_hash
            or str(document.get("source_hash") or "")
            != str(context.get("source_hash") or "")
        ):
            raise ExamBindingError(
                "EXAM_MISMATCH", "OCR 报告与当前检查不一致，已阻止写入归档复核记录。"
            )
        source_path = str(document.get("source_path") or "").strip()
        if source_path and sha256_file(source_path) != str(document.get("source_hash") or ""):
            raise ExamBindingError(
                "SOURCE_HASH_MISMATCH",
                "原始 OCR 报告文件在导入后发生变化，已阻止生成或本地复核确认归档记录。",
            )
        raw_text = str(result.get("raw_text") or "")
        text_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        if text_hash != str(document.get("extracted_text_hash") or ""):
            raise ExamBindingError(
                "OCR_TEXT_HASH_MISMATCH", "OCR 文字在关联后发生变化，请重新发送到复核。"
            )
        try:
            metadata = json.loads(str(document.get("metadata_json") or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ExamBindingError(
                "OCR_METADATA_INVALID", "OCR 记录元数据无法读取，已阻止写入归档复核记录。"
            ) from exc
        if str(metadata.get("result_hash") or "") != hash_payload(dict(result)):
            raise ExamBindingError(
                "OCR_RESULT_HASH_MISMATCH", "OCR 结构化结果与数据库记录不一致，请重新分析。"
            )
        binding = self._trusted_binding
        confirmation = self.store.validate_fusion_confirmation(
            exam_id,
            str(context.get("fusion_confirmation_id") or ""),
            media_id=str(binding.get("media_id") or ""),
            ai_run_id=str(binding.get("ai_run_id") or ""),
            ocr_document_id=str(context.get("ocr_document_id") or ""),
            exam_info_hash=info_hash,
            media_source_hash=str(binding.get("source_hash") or ""),
            document_source_hash=str(context.get("source_hash") or ""),
        )
        self._validated_fusion_confirmation_id = str(
            confirmation.get("confirmation_id") or ""
        )
        fields = result.get("fields")
        return dict(fields) if isinstance(fields, Mapping) else {}

    def _generate_clinical_artifact(
        self,
        *,
        signed: bool,
        requested_revision: int,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        exam, run, media = self._validated_binding()
        doctor = self._doctor_payload()
        try:
            ai_evidence = json.loads(str(run.get("result_json") or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ExamBindingError(
                "AI_RESULT_INVALID", "数据库中的AI结果无法读取，已阻止生成报告。"
            ) from exc
        exam_info = {
            **exam,
            "exam_number": exam["exam_id"],
            "exam_date": exam.get("exam_time") or "",
        }
        media_evidence = [
            {
                "media_id": media["media_id"],
                "source_path": media["source_path"],
                "source_hash": media["source_hash"],
                "media_type": media["media_type"],
            }
        ]
        signed_at = datetime.now(timezone.utc).isoformat(timespec="seconds") if signed else ""
        signature = {
            "signed": signed,
            "doctor_name": doctor["reviewer"],
            "signed_at": signed_at,
            "electronic_signature": False,
            "confirmation_mode": "local_doctor_review_confirmation",
            "confirmation_limitation": LOCAL_CONFIRMATION_LIMITATION,
        }
        ocr_fields = self._validated_ocr_fields()
        output_dir = self._report_output_dir(exam["exam_id"], run["ai_run_id"])
        artifact: dict[str, Any] | None = None
        for revision in range(max(1, requested_revision), max(1, requested_revision) + 100):
            try:
                artifact = generate_clinical_report(
                    output_dir,
                    exam_info,
                    media_evidence,
                    ai_evidence,
                    ocr_fields,
                    doctor,
                    signature,
                    revision=revision,
                )
                break
            except FileExistsError:
                continue
        if artifact is None:
            raise ExamBindingError(
                "REPORT_REVISION_EXHAUSTED", "报告修订号冲突过多，未生成新报告。"
            )
        return artifact, doctor

    def _database_report_content(
        self,
        artifact: Mapping[str, Any],
        doctor: Mapping[str, Any],
        review_id: str,
    ) -> dict[str, Any]:
        return {
            "exam_id": str(self._trusted_exam.get("exam_id") or ""),
            "exam_info_hash": str(self._trusted_exam.get("info_hash") or ""),
            "media_id": str(self._trusted_binding.get("media_id") or ""),
            "ai_run_id": str(self._trusted_binding.get("ai_run_id") or ""),
            "source_hash": str(self._trusted_binding.get("source_hash") or ""),
            "review_id": review_id,
            "ocr_document_id": str(
                self._trusted_ocr_context.get("ocr_document_id") or ""
            ),
            "ocr_source_hash": str(
                self._trusted_ocr_context.get("source_hash") or ""
            ),
            "fusion_confirmation_id": self._validated_fusion_confirmation_id,
            "html_path": str(artifact["html_path"]),
            "json_path": str(artifact["json_path"]),
            "txt_path": str(artifact["txt_path"]),
            "html_file_hash": str(artifact.get("html_file_hash") or ""),
            "json_file_hash": str(artifact.get("json_file_hash") or ""),
            "txt_file_hash": str(artifact.get("txt_file_hash") or ""),
            "clinical_content_hash": str(artifact["content_hash"]),
            "clinical_revision": int(artifact["revision"]),
            "report_status": str(artifact["report_status"]),
            "doctor_conclusion": str(doctor["final_conclusion"]),
            "doctor_recommendations": list(doctor["recommendations"]),
            "disclaimer": DISCLAIMER,
        }

    def _report_failure(self, title: str, exc: Exception) -> bool:
        if isinstance(exc, ExamBindingError):
            message = exc.user_message
        else:
            log_exception(exc, f"ReviewPage.{title}")
            message = "操作未完成，请查看错误日志后重试。"
        self.report_status.setText(f"复核记录：{message}")
        QMessageBox.warning(self, title, message)
        return False

    @staticmethod
    def _remove_unpersisted_artifact(artifact: Mapping[str, Any] | None) -> list[str]:
        """Remove uncommitted files and return any paths that still need manual isolation."""
        failed_paths: list[str] = []
        if not artifact:
            return failed_paths
        report_root = (data_root() / "outputs" / "reports").resolve()
        for key in ("html_path", "json_path", "txt_path"):
            value = str(artifact.get(key) or "").strip()
            if not value:
                continue
            candidate: Path | None = None
            try:
                candidate = Path(value).resolve()
                candidate.relative_to(report_root)
                if candidate.is_file():
                    candidate.unlink()
            except ValueError:
                # Never touch a path outside this application's report output root.
                continue
            except OSError:
                failed_paths.append(str(candidate or value))
                if candidate is None:
                    continue
                try:
                    candidate.rename(candidate.with_suffix(candidate.suffix + ".UNCOMMITTED"))
                except OSError:
                    pass
        return failed_paths

    def _handle_unpersisted_artifact_failure(
        self, title: str, exc: Exception, artifact: Mapping[str, Any] | None
    ) -> bool:
        failed_paths = self._remove_unpersisted_artifact(artifact)
        if not failed_paths:
            return self._report_failure(title, exc)
        cleanup_error = RuntimeError(
            "数据库事务未提交，且以下报告文件未能删除或隔离："
            + " | ".join(failed_paths)
        )
        log_exception(cleanup_error, f"ReviewPage.{title}.uncommitted_artifact")
        message = "复核确认/归档未完成，未提交报告文件清理失败，已记录安全事件；请勿打开该文件并联系管理员处理。"
        self.report_status.setText(f"复核记录：{message}")
        QMessageBox.critical(self, title, message)
        return False

    def generate_review_draft(self) -> bool:
        artifact: dict[str, Any] | None = None
        try:
            self._validated_binding()
            if self._dirty or not self._current_db_review_id:
                if not self.save_current():
                    return False
            if not self._current_db_review_id:
                raise ExamBindingError(
                    "REVIEW_UNBOUND", "医生复核尚未写入检查数据库，不能生成草稿。"
                )
            latest_report = self._latest_report()
            if latest_report and latest_report.get("status") != "draft":
                raise ExamBindingError(
                    "REPORT_ALREADY_SIGNED",
                    "该检查复核记录已经确认或归档，不能用草稿覆盖；请走更正流程。",
                )
            next_revision = int(latest_report.get("revision") or 0) + 1
            artifact, doctor = self._generate_clinical_artifact(
                signed=False,
                requested_revision=next_revision,
            )
            content = self._database_report_content(
                artifact, doctor, self._current_db_review_id
            )
            if latest_report:
                report = self.store.create_report_revision(
                    latest_report["report_id"],
                    content,
                    status="draft",
                    review_id=self._current_db_review_id,
                    fusion_confirmation_id=str(content.get("fusion_confirmation_id") or ""),
                    actor=doctor["reviewer"],
                )
            else:
                report = self.store.create_report(
                    str(self._trusted_exam["exam_id"]),
                    content,
                    status="draft",
                    review_id=self._current_db_review_id,
                    fusion_confirmation_id=str(content.get("fusion_confirmation_id") or ""),
                    actor=doctor["reviewer"],
                )
            self._current_report_id = str(report["report_id"])
            artifact = None
            self.report_status.setText(
                f"复核记录：复核草稿 v{report['revision']} 已生成，尚未完成本地复核确认"
            )
            self.report_saved.emit()
            self._update_formal_actions()
            return True
        except Exception as exc:
            return self._handle_unpersisted_artifact_failure("草稿生成失败", exc, artifact)

    def sign_and_archive(self) -> bool:
        artifact: dict[str, Any] | None = None
        try:
            self._validated_binding()
            doctor = self._doctor_payload()
            self._validate_formal_signing(doctor)
            latest_report = self._latest_report()
            if not latest_report or latest_report.get("status") != "draft":
                raise ExamBindingError(
                    "DRAFT_REQUIRED", "请先生成复核草稿，核对内容后再进行本地复核确认并归档。"
                )
            answer = QMessageBox.question(
                self,
                "确认本地复核并归档",
                f"复核医生：{doctor['reviewer']}\n检查号：{self._trusted_exam['exam_id']}\n\n"
                f"本次结论：{doctor['final_conclusion']}\n\n"
                "本系统未接入医院身份服务；本次操作仅记录本地医生复核确认，不构成正式电子签名。"
                "确认后原版本不可覆盖，只能新增更正版本。是否继续？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return False
            if self._dirty and not self.save_current():
                return False
            exam, run, media = self._validated_binding()
            self._validated_ocr_fields()
            draft_review = self._latest_sqlite_review()
            if (
                not draft_review
                or draft_review.get("sign_status") != "draft"
                or str(latest_report.get("review_id") or "")
                != str(draft_review.get("review_id") or "")
            ):
                raise ExamBindingError(
                    "REPORT_REVIEW_MISMATCH",
                    "报告草稿没有绑定当前最新医生复核草稿，请重新生成草稿。",
                )
            artifact, doctor = self._generate_clinical_artifact(
                signed=True,
                requested_revision=int(latest_report["revision"]) + 1,
            )
            content = self._database_report_content(artifact, doctor, "")
            evidence = self._review_evidence(exam, run, media, doctor)
            signed_review, report = self.store.sign_review_and_report_revision(
                str(draft_review["review_id"]),
                doctor["reviewer"],
                doctor["final_conclusion"],
                evidence,
                str(latest_report["report_id"]),
                content,
                signer=doctor["reviewer"],
                fusion_confirmation_id=str(content.get("fusion_confirmation_id") or ""),
                archive=True,
                actor=doctor["reviewer"],
            )
            self._current_db_review_id = str(signed_review["review_id"])
            self._current_report_id = str(report["report_id"])
            artifact = None
            self._form_snapshot = self._form_values()
            self._set_dirty(False)
            self.report_status.setText(
                f"复核记录：已由 {doctor['reviewer']} 完成本地复核确认并归档，v{report['revision']}"
            )
            self.report_saved.emit()
            self._update_formal_actions()
            return True
        except Exception as exc:
            return self._handle_unpersisted_artifact_failure("复核确认归档失败", exc, artifact)

    def open_current_report(self) -> None:
        report = self._latest_report()
        if not report:
            return
        try:
            content = json.loads(str(report.get("content_json") or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            return
        path = Path(str(content.get("html_path") or ""))
        expected_hash = str(content.get("html_file_hash") or "")
        if not path.is_file():
            QMessageBox.warning(self, "无法打开报告", "归档报告文件不存在，无法打开。")
            return
        if not expected_hash:
            QMessageBox.warning(
                self,
                "历史记录未校验",
                "该记录缺少文件校验链，不作为当前归档凭据，已阻止直接打开。",
            )
            return
        try:
            actual_hash = sha256_file(path)
        except OSError as exc:
            log_exception(exc, f"ReviewPage.open_current_report path={path}")
            QMessageBox.warning(self, "无法校验报告", "报告文件无法读取，已阻止打开。")
            return
        if actual_hash != expected_hash:
            QMessageBox.warning(
                self,
                "文件校验失败",
                "报告文件内容与归档记录不一致，已阻止打开。",
            )
            return
        open_local_path(path, self)

    def _advance_to_next(self) -> bool:
        selected = self.table.selectionModel().selectedRows()
        current_index = selected[0].row() if selected else -1
        if current_index < 0:
            current_key = self.current.get("record_key")
            current_index = next(
                (
                    index
                    for index, row in enumerate(self.filtered_rows)
                    if row.get("record_key") == current_key
                ),
                -1,
            )
        if not 0 <= current_index + 1 < len(self.filtered_rows):
            return False
        self.table.selectRow(current_index + 1)
        return True

    def generate_candidates(self) -> None:
        try:
            result = build_training_candidate_package()
            QMessageBox.information(
                self,
                "候选包已生成",
                f"共复制 {result['copied']} 个候选样本。\n\n{result['output_dir']}\n\n"
                "候选数据仍需脱敏、质控和标注，软件不会自动训练模型。",
            )
            open_local_path(result["output_dir"], self)
        except Exception as exc:
            log_exception(exc, "ReviewPage.generate_candidates")
            QMessageBox.warning(self, "生成失败", str(exc))

    def open_review_records(self) -> None:
        path = review_csv_path()
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("w", newline="", encoding="utf-8-sig") as stream:
                csv.DictWriter(stream, fieldnames=REVIEW_FIELDS).writeheader()
        open_local_path(path, self)
