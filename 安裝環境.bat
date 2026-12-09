@echo off
rem H3 Panel setup. Keep this file ASCII-only: cmd reads it in the system code page.
rem All checks and messages live in python_env_setup.py.
chcp 65001 >nul
cd /d "%~dp0"
title H3 Panel setup

set "PY="
if exist "%~dp0python\python.exe" set PY="%~dp0python\python.exe"
if not defined PY (
    py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
)
if not defined PY (
    python -c "import sys" >nul 2>nul && set "PY=python"
)

if not defined PY (
    echo No Python found. Downloading Python 3.12.8 into "%~dp0python" ...
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\get_python.ps1" -Target "%~dp0python"
    if exist "%~dp0python\python.exe" set PY="%~dp0python\python.exe"
)
if not defined PY (
    echo.
    echo [ERROR] Could not install Python. Install Python 3.10+ from https://www.python.org/ with tcl/tk, then run this again.
    pause
    exit /b 1
)

%PY% -X utf8 "%~dp0python_env_setup.py"
echo.
pause
