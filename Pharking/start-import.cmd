@echo off
setlocal
cd /d "%~dp0"
set "PHARKING_PORT=19428"
set "PHARKING_DB=%CD%\.local\import-acceptance.sqlite3"
call start.cmd
