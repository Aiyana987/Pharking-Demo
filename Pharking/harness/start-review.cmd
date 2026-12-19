@echo off
setlocal
pushd "%~dp0.." || exit /b 1
set "REVIEW_PYTHON=python"
if exist "harness\runtime\reader-env\Scripts\python.exe" set "REVIEW_PYTHON=harness\runtime\reader-env\Scripts\python.exe"
if exist ".venv\Scripts\python.exe" set "REVIEW_PYTHON=.venv\Scripts\python.exe"
"%REVIEW_PYTHON%" -B -X utf8 -m harness.workbench --port 19434 --open
if errorlevel 1 pause
popd
endlocal
