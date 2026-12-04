@echo off
setlocal
set "SCRIPT=%~dp0unzip_shim.py"
py -3 "%SCRIPT%" %*
if %ERRORLEVEL% EQU 0 exit /b 0
python "%SCRIPT%" %*
if %ERRORLEVEL% EQU 0 exit /b 0
python3 "%SCRIPT%" %*
exit /b %ERRORLEVEL%
