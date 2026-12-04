@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title 新疆消化内镜AI工作站

set "UNIFIED_LAUNCHER=%~dp0EndoscopyAI_Software\启动软件.bat"
if exist "%UNIFIED_LAUNCHER%" (
    echo 正在打开统一桌面版...
    call "%UNIFIED_LAUNCHER%"
    exit /b %errorlevel%
)

echo.
echo 未找到统一桌面版启动器。
echo 当前目录的旧版程序已停用，不能再作为交付版本使用。
echo 请使用已通过完整验证的“新疆消化内镜AI工作站”安装版，或在干净环境中恢复 EndoscopyAI_Software 目录。
echo 详细说明：README_运行说明.txt
echo.
pause
exit /b 1
