@echo off
setlocal
cd /d "%~dp0"
set "WHEELS=.local\wheels"
if exist "wheels\*.whl" set "WHEELS=wheels"
if not exist "%WHEELS%\*.whl" (
    if not exist "pypdf\__init__.py" goto fail
    if not exist "defusedxml\__init__.py" goto fail
    python -B -X utf8 -m unittest test_imports.Files.test_office test_imports.Files.test_pdf_blank_and_encrypted
    if errorlevel 1 goto fail
    echo Basic PDF and Office readers are bundled and verified. No download needed.
    echo Scans and images require optional OCR. See README.md.
    if not "%~1"=="--check" pause
    exit /b 0
)
set "PY=python"
python -B -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,13) and struct.calcsize('P')==8 else 1)" >nul 2>nul
if errorlevel 1 set "PY=py -3.13"
%PY% -B -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,13) and struct.calcsize('P')==8 else 1)" >nul 2>nul
if errorlevel 1 (
    echo CPython 3.13 x64 is required.
    goto fail
)
if not exist ".venv\Scripts\python.exe" (
    %PY% -m venv .venv
    if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -m pip --isolated install --disable-pip-version-check --no-index --find-links "%WHEELS%" --no-compile -r requirements-ocr.txt
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -B -X utf8 -m unittest test_imports.Files.test_local_scan
if errorlevel 1 goto fail
echo Local OCR is ready. Use start.cmd to open Pharking.
if not "%~1"=="--check" pause
exit /b 0
:fail
echo Setup failed. Use a short, writable folder and check Python and the package.
if not "%~1"=="--check" pause
exit /b 1
