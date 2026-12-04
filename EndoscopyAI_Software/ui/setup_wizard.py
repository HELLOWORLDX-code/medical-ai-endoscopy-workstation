from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.safety_guard import app_root, log_exception, log_message


PRODUCT_NAME = "新疆消化内镜AI工作站"
PRODUCT_SUBTITLE = "AI图片分析 · 报告单文字识别 · 医生复核闭环"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _local_app_data() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base)
    return Path.home() / ".endoscopy_ai"


def install_state_path() -> Path:
    return _local_app_data() / "EndoscopyAI_Software" / "install_state.json"


def default_install_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "Programs" / PRODUCT_NAME
    return Path.home() / PRODUCT_NAME


def should_show_setup(arguments: list[str]) -> bool:
    if "--verify-runtime" in arguments:
        return False
    if "--setup" in arguments or "--install" in arguments:
        return True
    if "--no-setup" in arguments:
        return False
    if not getattr(sys, "frozen", False):
        return False
    return not install_state_path().is_file()


def _desktop_dir() -> Path:
    if os.name == "nt":
        desktop = os.environ.get("USERPROFILE")
        if desktop:
            return Path(desktop) / "Desktop"
    return Path.home() / "Desktop"


def _ps_literal(value: Path | str) -> str:
    return str(value).replace("'", "''")


def create_desktop_shortcut(exe_path: Path, work_dir: Path) -> Path:
    shortcut = _desktop_dir() / f"{PRODUCT_NAME}.lnk"
    if os.name == "nt":
        script = (
            "$shell=New-Object -ComObject WScript.Shell; "
            f"$shortcut=$shell.CreateShortcut('{_ps_literal(shortcut)}'); "
            f"$shortcut.TargetPath='{_ps_literal(exe_path)}'; "
            f"$shortcut.WorkingDirectory='{_ps_literal(work_dir)}'; "
            f"$shortcut.IconLocation='{_ps_literal(exe_path)},0'; "
            f"$shortcut.Description='{PRODUCT_NAME}'; "
            "$shortcut.Save()"
        )
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            check=True,
            creationflags=CREATE_NO_WINDOW,
        )
    else:
        shortcut.write_text(
            "[Desktop Entry]\n"
            f"Name={PRODUCT_NAME}\n"
            f"Exec={exe_path}\n"
            "Type=Application\n",
            encoding="utf-8",
        )
    return shortcut


class SetupWizard(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{PRODUCT_NAME} - 图形化安装向导")
        self.setMinimumSize(720, 460)
        self.exit_after_install = False
        self.install_dir = default_install_dir()
        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            """
            QDialog { background: #eef4f7; font-family: "Microsoft YaHei"; font-size: 15px; color: #172033; }
            QLabel#title { color: #123b5d; font-size: 26px; font-weight: 700; }
            QLabel#subtitle { color: #49677b; font-size: 14px; }
            QLabel#section { color: #274b67; font-size: 16px; font-weight: 700; }
            QLineEdit { background: white; border: 1px solid #b9c7d3; border-radius: 4px; padding: 8px; }
            QPushButton { background: #176b93; color: white; border: none; border-radius: 5px; padding: 10px 18px; font-weight: 700; }
            QPushButton:hover { background: #125a7d; }
            QPushButton[secondary="true"] { background: white; color: #195a7b; border: 1px solid #8fb4c8; }
            QPushButton[secondary="true"]:hover { background: #edf6fa; }
            QProgressBar { border: 1px solid #aebdca; border-radius: 4px; background: white; text-align: center; min-height: 22px; }
            QProgressBar::chunk { background: #2388b5; }
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 20)
        layout.setSpacing(14)

        title = QLabel(PRODUCT_NAME)
        title.setObjectName("title")
        layout.addWidget(title)
        subtitle = QLabel(PRODUCT_SUBTITLE)
        subtitle.setObjectName("subtitle")
        layout.addWidget(subtitle)

        intro = QLabel(
            "推荐点击“推荐安装到电脑”，这样以后可以从桌面快捷方式直接打开。"
            "如果只是临时看一下，也可以选择“临时试用，不安装”。"
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        section = QLabel("安装位置")
        section.setObjectName("section")
        layout.addWidget(section)
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(str(self.install_dir))
        browse = QPushButton("选择位置")
        browse.setProperty("secondary", True)
        browse.clicked.connect(self._browse_install_dir)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse)
        layout.addLayout(path_row)

        self.shortcut_check = QCheckBox("创建桌面快捷方式")
        self.shortcut_check.setChecked(True)
        layout.addWidget(self.shortcut_check)
        self.launch_check = QCheckBox("安装完成后启动工作站")
        self.launch_check.setChecked(True)
        layout.addWidget(self.launch_check)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.status = QLabel("准备就绪")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        button_row = QHBoxLayout()
        self.install_button = QPushButton("推荐安装到电脑")
        self.install_button.clicked.connect(self._install)
        direct_button = QPushButton("临时试用，不安装")
        direct_button.setProperty("secondary", True)
        direct_button.clicked.connect(self.accept)
        button_row.addWidget(self.install_button)
        button_row.addWidget(direct_button)
        button_row.addStretch(1)
        layout.addLayout(button_row)

        notice = QLabel("AI结果仅供医生复核参考，不作为独立诊断结论。")
        notice.setWordWrap(True)
        notice.setStyleSheet("color:#694c11; font-weight:700;")
        layout.addWidget(notice)

    def _browse_install_dir(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "选择安装位置",
            str(self.install_dir.parent),
        )
        if selected:
            self.path_edit.setText(str(Path(selected) / PRODUCT_NAME))

    def _set_status(self, text: str, value: int) -> None:
        self.status.setText(text)
        self.progress.setValue(value)
        self.repaint()

    def _install(self) -> None:
        source = app_root()
        target = Path(self.path_edit.text()).expanduser().resolve()
        try:
            self.install_button.setEnabled(False)
            self._set_status("正在检查安装目录...", 8)
            target.mkdir(parents=True, exist_ok=True)
            if source.resolve() != target.resolve():
                self._set_status("正在复制软件文件，模型较大，请耐心等待...", 28)
                shutil.copytree(
                    source,
                    target,
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("logs", "outputs", "*.log", "__pycache__"),
                )
            else:
                self._set_status("当前已经在安装目录中，无需重复复制。", 58)

            exe_candidates = [
                target / f"{PRODUCT_NAME}.exe",
                target / "EndoscopyAI.exe",
            ]
            exe = next((candidate for candidate in exe_candidates if candidate.is_file()), None)
            if exe is None and source.resolve() == target.resolve() and sys.executable:
                exe = Path(sys.executable).resolve()
            if exe is None or not exe.is_file():
                raise FileNotFoundError("未找到工作站启动程序，请重新解压安装包后再试。")
            if self.shortcut_check.isChecked():
                self._set_status("正在创建桌面快捷方式...", 76)
                create_desktop_shortcut(exe, target)

            state_file = install_state_path()
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(
                json.dumps(
                    {
                        "product": PRODUCT_NAME,
                        "install_dir": str(target),
                        "exe": str(exe),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            self._set_status("安装完成。", 100)
            log_message(f"setup_completed install_dir={target}")
            QMessageBox.information(self, "安装完成", f"{PRODUCT_NAME} 已安装完成。")
            if self.launch_check.isChecked() and exe.is_file() and exe.resolve() != Path(sys.executable).resolve():
                subprocess.Popen(
                    [str(exe), "--no-setup"],
                    cwd=str(target),
                    creationflags=CREATE_NO_WINDOW,
                )
                self.exit_after_install = True
            self.accept()
        except Exception as exc:
            log_exception(exc, "setup_wizard_install")
            self.install_button.setEnabled(True)
            self._set_status("安装未完成，请查看错误提示或日志。", 0)
            QMessageBox.warning(self, "安装失败", f"安装没有完成：\n{exc}")


def run_setup_if_needed(arguments: list[str], parent: QWidget | None = None) -> bool:
    if not should_show_setup(arguments):
        return False
    dialog = SetupWizard(parent)
    dialog.exec_()
    return dialog.exit_after_install
