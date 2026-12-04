@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title 创建桌面快捷方式
set "GERD_SHORTCUT_NAME=新疆消化内镜AI辅助诊疗工作站.lnk"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\Create-DesktopShortcut.ps1"
if errorlevel 1 (
    echo.
    echo 创建桌面快捷方式失败。你仍然可以直接双击 00_RUN_SOFTWARE.cmd 启动。
    pause
    exit /b 1
)
echo.
echo 桌面快捷方式已创建：新疆消化内镜AI辅助诊疗工作站
echo 以后可以像普通软件一样双击桌面图标启动。
pause
