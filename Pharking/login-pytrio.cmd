@echo off
setlocal
cd /d "%~dp0"
if not exist ".local\trioenv\Scripts\trio.exe" (
  echo The local PyTRIO virtual environment is missing. See SFT.md.
  pause
  exit /b 1
)
echo Only signs in to PyTRIO. No training or sampling.
".local\trioenv\Scripts\trio.exe" login
if errorlevel 1 (
  echo Login did not finish.
) else (
  echo Login completed. No training has started.
)
pause
