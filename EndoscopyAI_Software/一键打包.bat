@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
echo.
echo [安全提示] 仅可在已确认干净的 Windows 电脑或隔离虚拟机中打包。
echo [安全提示] 构建脚本检测到异常进程、文件或产物被改写时会立即停止。
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_exe.ps1"
if errorlevel 1 (
  echo.
  echo 打包失败，请查看上方信息。
  pause
  exit /b 1
)
echo.
echo EXE 目录已通过自检，正在生成中文安装程序...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_installer.ps1"
if errorlevel 1 (
  echo.
  echo 安装程序生成失败，请查看上方信息。
  pause
  exit /b 1
)
echo.
echo 安装程序已生成。请仅在安装器验证脚本全部通过后再交付：
echo release\新疆消化内镜AI工作站_安装程序.exe
pause
