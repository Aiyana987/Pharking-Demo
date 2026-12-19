@echo off
setlocal
cd /d "%~dp0"
if not exist ".local\trioenv\Scripts\python.exe" (
    echo R5 has not been prepared here. See SFT.md.
    pause
    exit /b 1
)
".local\trioenv\Scripts\python.exe" -B -X utf8 sft_console.py
if errorlevel 1 pause
