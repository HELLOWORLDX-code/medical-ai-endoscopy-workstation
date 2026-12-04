@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PYTHON_EXE="
set "PYTHONW_EXE="
if exist ".venv\Scripts\python.exe" set "PYTHON_EXE=.venv\Scripts\python.exe"
if exist ".venv\Scripts\pythonw.exe" set "PYTHONW_EXE=.venv\Scripts\pythonw.exe"

if not defined PYTHON_EXE (
  where python >nul 2>nul
  if not errorlevel 1 set "PYTHON_EXE=python"
)
if not defined PYTHONW_EXE (
  where pythonw >nul 2>nul
  if not errorlevel 1 set "PYTHONW_EXE=pythonw"
)

if not defined PYTHON_EXE goto :missing
"%PYTHON_EXE%" -c "import torch,cv2,ultralytics,PyQt5" >nul 2>nul
if errorlevel 1 goto :missing

if defined PYTHONW_EXE (
  start "" "%PYTHONW_EXE%" "main.py"
  exit /b 0
)
"%PYTHON_EXE%" "main.py"
exit /b %errorlevel%

:missing
echo 未找到完整的软件运行环境。
echo 请执行“一键打包.bat”准备环境，或直接使用打包后的“新疆消化内镜AI工作站.exe”。
pause
