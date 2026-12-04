from __future__ import annotations

from typing import Any, Mapping

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QTabWidget, QVBoxLayout, QWidget


class ExamWorkspacePage(QWidget):
    """Group the existing acquisition pages without creating duplicate instances."""

    SINGLE_IMAGE_TAB = 0
    BATCH_IMAGE_TAB = 1
    OCR_REPORT_TAB = 2

    def __init__(
        self,
        image_page: QWidget,
        batch_page: QWidget,
        ocr_page: QWidget,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._exam_context: dict[str, Any] = {}
        self._progress_step = 0

        workflow = QFrame()
        workflow.setObjectName("examWorkflowBar")
        workflow_layout = QVBoxLayout(workflow)
        workflow_layout.setContentsMargins(26, 15, 26, 13)
        workflow_layout.setSpacing(8)
        header = QHBoxLayout()
        header.setSpacing(10)
        header.addWidget(QLabel("资料工作台", objectName="workflowTitle"))
        header.addStretch(1)
        self.workflow_state = QLabel("尚未建立检查")
        self.workflow_state.setObjectName("workflowState")
        header.addWidget(self.workflow_state)
        workflow_layout.addLayout(header)
        steps = QHBoxLayout()
        self.step_labels: list[QLabel] = []
        for text in ("1  建立检查", "2  导入资料", "3  医生复核"):
            label = QLabel(text)
            label.setObjectName("workflowStep")
            self.step_labels.append(label)
            steps.addWidget(label)
        steps.addStretch(1)
        workflow_layout.addLayout(steps)
        self.context_label = QLabel("当前未建立检查：请先在左侧填写检查信息并点击“启用 / 切换检查”。")
        self.context_label.setObjectName("workflowContext")
        self.context_label.setWordWrap(True)
        workflow_layout.addWidget(self.context_label)
        layout.addWidget(workflow)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("examWorkspaceTabs")
        self.tabs.setDocumentMode(True)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideRight)
        self.tabs.setTabPosition(QTabWidget.North)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.addTab(image_page, "单张分析")
        self.tabs.addTab(batch_page, "批量分析")
        self.tabs.addTab(ocr_page, "报告识别")
        self.tabs.setTabToolTip(self.SINGLE_IMAGE_TAB, "分析一张内镜图像并生成辅助复核结果")
        self.tabs.setTabToolTip(self.BATCH_IMAGE_TAB, "选择文件夹进行批量筛查和汇总")
        self.tabs.setTabToolTip(self.OCR_REPORT_TAB, "识别报告图片或 PDF，并生成结构化建议")
        layout.addWidget(self.tabs, 1)


    def set_exam_context(self, exam: Mapping[str, Any] | None) -> None:
        previous_exam_id = str(self._exam_context.get("exam_id") or "")
        self._exam_context = dict(exam or {})
        exam_id = str(self._exam_context.get("exam_id") or "").strip()
        if exam_id != previous_exam_id:
            self._progress_step = 0
        self._render_workflow()

    def set_progress(self, step: int) -> None:
        if not self._exam_context.get("exam_id"):
            return
        self._progress_step = max(0, min(2, int(step)))
        self._render_workflow()

    def _render_workflow(self) -> None:
        exam_id = str(self._exam_context.get("exam_id") or "").strip()
        exam_type = str(self._exam_context.get("exam_type") or "").strip()
        exam_time = str(self._exam_context.get("exam_time") or "").strip()
        if exam_id:
            type_label = {
                "upper_gi_endoscopy": "胃镜",
                "colonoscopy": "结肠镜",
                "other_endoscopy": "消化内镜",
            }.get(exam_type, "检查类型未记录")
            descriptions = (
                "检查已建立：请导入内镜图像或报告单。",
                "资料已导入：请核对结果，必要时确认图文属于同一次检查。",
                "资料已准备进入复核：请到“待复核”记录医生结论。",
            )
            self.context_label.setText(
                f"当前检查：{exam_id}　{type_label}　{exam_time or '日期未记录'}。{descriptions[self._progress_step]}"
            )
            self.workflow_state.setText("当前检查已启用")
            active_index = self._progress_step
        else:
            self.context_label.setText(
                "当前未建立检查：可临时查看 OCR 文字，但不能生成正式复核报告或进行图文融合。"
            )
            self.workflow_state.setText("尚未建立检查")
            active_index = 0
        for index, label in enumerate(self.step_labels):
            label.setProperty("active", index == active_index)
            label.style().unpolish(label)
            label.style().polish(label)

    def show_single_image(self) -> None:
        self.tabs.setCurrentIndex(self.SINGLE_IMAGE_TAB)

    def show_batch_images(self) -> None:
        self.tabs.setCurrentIndex(self.BATCH_IMAGE_TAB)

    def show_ocr_report(self) -> None:
        self.tabs.setCurrentIndex(self.OCR_REPORT_TAB)
