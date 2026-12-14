@echo off
rem Keep this file ASCII-only: cmd reads it in the system code page.
rem H3 Panel plugin: llama.cpp on-demand proxy (OpenAI API on 127.0.0.1:1235, starts llama-server per request).
chcp 65001 >nul
title llama_on_demand
cd /d "%~dp0llama_on_demand"
set "PYEXE="
if exist "%~dp0..\python\python.exe" set PYEXE="%~dp0..\python\python.exe"
if not defined PYEXE if exist "%~dp0llama_on_demand\python_embeded\python.exe" set PYEXE="%~dp0llama_on_demand\python_embeded\python.exe"
if not defined PYEXE where py >nul 2>nul && set "PYEXE=py -3"
if not defined PYEXE set "PYEXE=python"
%PYEXE% "%~dp0llama_on_demand\llama_on_demand.py" %*
pause
