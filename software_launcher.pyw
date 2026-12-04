from __future__ import annotations

import os
import json
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk


ROOT = Path(__file__).resolve().parent
APP = ROOT / "app.py"
ICON = ROOT / "assets" / "gerd_icon.ico"
LOG_DIR = ROOT / "runtime"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / "launcher.log"
PORT = 8501
URL = f"http://localhost:{PORT}"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("新疆消化内镜AI辅助诊疗工作站")
        self.geometry("760x520")
        self.minsize(700, 480)
        self.configure(bg="#061820")
        if ICON.exists():
            try:
                self.iconbitmap(str(ICON))
            except Exception:
                pass
        self.server_proc = None
        self.auto_closing = False
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build_ui()
        self.after(500, self.start_background)

    def _build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        header = tk.Frame(self, bg="#08242e", padx=26, pady=22)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        try:
            self.logo_img = tk.PhotoImage(file=str(ROOT / "assets" / "gerd_icon.png")).subsample(8, 8)
            tk.Label(header, image=self.logo_img, bg="#08242e").grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 18))
        except Exception:
            pass
        tk.Label(header, text="新疆消化内镜AI辅助诊疗工作站", font=("Microsoft YaHei UI", 22, "bold"), bg="#08242e", fg="#eefcfb").grid(row=0, column=1, sticky="w")
        tk.Label(header, text="食管三维重建、内镜图像分析、学习进化与报告建议", font=("Microsoft YaHei UI", 12), bg="#08242e", fg="#aee8e3").grid(row=1, column=1, sticky="w", pady=(4, 0))

        status_frame = tk.Frame(self, bg="#061820", padx=26, pady=18)
        status_frame.grid(row=1, column=0, sticky="ew")
        status_frame.columnconfigure(0, weight=1)
        self.status_var = tk.StringVar(value="正在准备本地运行环境...")
        tk.Label(status_frame, textvariable=self.status_var, font=("Microsoft YaHei UI", 13, "bold"), bg="#061820", fg="#eefcfb").grid(row=0, column=0, sticky="w")
        self.progress_var = tk.DoubleVar(value=0)
        self.progress = ttk.Progressbar(status_frame, mode="determinate", maximum=100, variable=self.progress_var)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        self.percent_var = tk.StringVar(value="0%")
        tk.Label(status_frame, textvariable=self.percent_var, font=("Microsoft YaHei UI", 10), bg="#061820", fg="#aee8e3").grid(row=2, column=0, sticky="e", pady=(4, 0))

        info = tk.Frame(self, bg="#092832", padx=26, pady=14)
        info.grid(row=2, column=0, sticky="ew", padx=26)
        tags = ["本地运行", "自动检查依赖", "浏览器界面", "关闭窗口停止服务"]
        for i, text in enumerate(tags):
            tk.Label(info, text="  " + text + "  ", font=("Microsoft YaHei UI", 10), bg="#0e3b46", fg="#dffdfb", padx=10, pady=6).grid(row=0, column=i, padx=(0, 10), sticky="w")

        log_wrap = tk.Frame(self, bg="#061820", padx=26, pady=18)
        log_wrap.grid(row=3, column=0, sticky="nsew")
        log_wrap.columnconfigure(0, weight=1)
        log_wrap.rowconfigure(0, weight=1)
        self.log_text = tk.Text(log_wrap, height=12, bg="#041018", fg="#c9f6f2", insertbackground="#c9f6f2", relief="flat", font=("Consolas", 10), padx=14, pady=12)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_wrap, command=self.log_text.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scrollbar.set)

        footer = tk.Frame(self, bg="#061820", padx=26, pady=12)
        footer.grid(row=4, column=0, sticky="ew")
        tk.Button(footer, text="打开系统界面", command=lambda: webbrowser.open(URL), bg="#14b8a6", fg="white", activebackground="#0f766e", activeforeground="white", relief="flat", padx=18, pady=10, font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
        tk.Button(footer, text="退出", command=self.on_close, bg="#14333d", fg="#e8fbfa", activebackground="#1d4f5b", activeforeground="white", relief="flat", padx=18, pady=10, font=("Microsoft YaHei UI", 10)).pack(side="right")

    def log(self, message: str):
        stamp = time.strftime("%H:%M:%S")
        line = f"[{stamp}] {message}\n"
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line)
        self.log_text.insert("end", line)
        self.log_text.see("end")
        self.update_idletasks()

    def set_status(self, msg: str):
        self.status_var.set(msg)
        self.log(msg)

    def set_progress(self, value: float):
        value = max(0, min(100, float(value)))
        self.progress_var.set(value)
        self.percent_var.set(f"{int(round(value))}%")
        self.update_idletasks()

    def start_background(self):
        threading.Thread(target=self._launch, daemon=True).start()

    def _run(self, cmd, cwd=None, check=True):
        self.log("$ " + " ".join(map(str, cmd)))
        proc = subprocess.Popen(
            cmd,
            cwd=cwd or ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip():
                self.log(line.rstrip())
        code = proc.wait()
        if check and code != 0:
            raise RuntimeError(f"命令执行失败，退出码 {code}: {' '.join(map(str, cmd))}")
        return code

    def _venv_python(self) -> Path:
        if os.name == "nt":
            return ROOT / ".venv" / "Scripts" / "python.exe"
        return ROOT / ".venv" / "bin" / "python"

    def _preflight_summary(self, py: Path) -> dict:
        try:
            result = subprocess.run(
                [str(py), "-m", "src.preflight", "--json", "--root", str(ROOT)],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=CREATE_NO_WINDOW,
            )
            if result.stdout.strip():
                return json.loads(result.stdout)
            if result.stderr.strip():
                self.log(result.stderr.strip())
        except Exception as exc:
            self.log(f"核心组件预检暂不可用：{exc}")
        return {"ok": False, "missing_core": [], "rows": [], "summary": "核心组件预检暂不可用"}

    def _log_preflight_summary(self, summary: dict):
        self.log(summary.get("summary", "核心组件状态未知"))
        missing = summary.get("missing_core", [])
        if missing:
            names = "、".join(str(row.get("名称", row.get("id", ""))) for row in missing)
            self.log(f"缺少核心AI组件：{names}")
            for row in missing:
                self.log(f"- {row.get('名称', '')}：{row.get('修复建议', '')}")

    def _packages_ready(self, py: Path) -> bool:
        summary = self._preflight_summary(py)
        self._log_preflight_summary(summary)
        return bool(summary.get("ok"))

    def _port_open(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.4)
            return s.connect_ex(("127.0.0.1", PORT)) == 0

    def _launch(self):
        try:
            LOG_FILE.write_text("", encoding="utf-8")
            self.set_progress(5)
            if not APP.exists():
                raise FileNotFoundError("找不到 app.py。请保持软件文件完整，不要只复制单个启动文件。")
            self.set_progress(10)

            py = self._venv_python()
            if not py.exists():
                self.set_status("首次运行：正在创建本地运行环境...")
                self.set_progress(18)
                self._run([sys.executable, "-m", "venv", str(ROOT / ".venv")])
                self.set_progress(30)

            if not self._packages_ready(py):
                self.set_status("正在安装AI运行组件，首次运行可能需要几分钟...")
                self.set_progress(38)
                self._run([str(py), "-m", "pip", "install", "--upgrade", "pip"])
                self.set_progress(52)
                self._run([str(py), "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])
                self.set_progress(72)
                post_install_summary = self._preflight_summary(py)
                self._log_preflight_summary(post_install_summary)
                if not post_install_summary.get("ok"):
                    raise RuntimeError("核心AI组件安装后仍未就绪，请查看上方缺失清单和网络/权限设置。")
            else:
                self.set_status("运行组件检查通过。")
                self.set_progress(72)

            self.set_status("正在启动系统界面...")
            self.set_progress(82)
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            env["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
            log_out = open(LOG_DIR / "server.log", "a", encoding="utf-8")
            self.server_proc = subprocess.Popen(
                [
                    str(py),
                    "-m",
                    "streamlit",
                    "run",
                    str(APP),
                    "--server.port",
                    str(PORT),
                    "--server.headless",
                    "true",
                    "--browser.gatherUsageStats",
                    "false",
                    "--client.showErrorDetails",
                    "none",
                ],
                cwd=ROOT,
                stdout=log_out,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=CREATE_NO_WINDOW,
            )
            for _ in range(120):
                if self._port_open():
                    break
                time.sleep(0.2)
            self.set_progress(96)
            webbrowser.open(URL)
            self.set_progress(100)
            self.set_status("系统已启动，正在打开页面并关闭启动窗口。")
            self.auto_closing = True
            self.after(900, self.destroy)
        except Exception as exc:
            self.set_progress(0)
            self.set_status("启动失败。请查看 runtime\\launcher.log，或截图发给开发者。")
            self.log("ERROR: " + repr(exc))
            messagebox.showerror("启动失败", f"软件启动失败：\n{exc}\n\n请查看 runtime\\launcher.log。")

    def on_close(self):
        try:
            if not self.auto_closing and self.server_proc and self.server_proc.poll() is None:
                self.server_proc.terminate()
                try:
                    self.server_proc.wait(timeout=3)
                except Exception:
                    self.server_proc.kill()
        finally:
            self.destroy()


if __name__ == "__main__":
    Launcher().mainloop()
