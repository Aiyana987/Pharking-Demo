@echo off
cd /d "%~dp0"
chcp 65001 >nul
python -B -X utf8 serve_chat.py --bf16
if errorlevel 1 pause
