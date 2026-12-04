@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title 新疆消化内镜AI辅助诊疗工作站 - 环境检查
echo ============================================================
echo   新疆消化内镜AI辅助诊疗工作站 - 环境检查
echo ============================================================
echo.
echo Python 检测结果：
where py
where python
where pyw
where pythonw
echo.
echo 当前软件文件夹：
echo %cd%
echo.
echo 推荐启动文件：
echo 00_RUN_SOFTWARE.cmd
echo.
echo 如果没有 Python，请双击：
echo 00_一键安装软件.cmd
echo.
pause
