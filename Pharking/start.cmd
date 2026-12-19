@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" set "PATH=%CD%\.venv\Scripts;%PATH%"
if not defined PHARKING_PORT set "PHARKING_PORT=19426"
where python >nul 2>nul
if errorlevel 1 (
    py -3 -B -X utf8 server.py --port %PHARKING_PORT% --open
) else (
    python -B -X utf8 server.py --port %PHARKING_PORT% --open
)
if errorlevel 1 pause
