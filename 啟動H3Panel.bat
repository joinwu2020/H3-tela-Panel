@echo off
rem Keep this file ASCII-only: cmd reads it in the system code page.
cd /d "%~dp0"
set "PYW="
if exist "%~dp0python\pythonw.exe" set PYW="%~dp0python\pythonw.exe"
if not defined PYW (
    py -3 -c "import tkinter" >nul 2>nul && set "PYW=pyw -3"
)
if not defined PYW (
    python -c "import tkinter" >nul 2>nul && set "PYW=pythonw"
)
if not defined PYW (
    echo Python with tkinter not found. Run the setup .bat in this folder first.
    pause
    exit /b 1
)
start "" %PYW% "%~dp0H3Panel.pyw"
