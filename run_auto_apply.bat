@echo off
setlocal
cd /d "%~dp0career-ops"
node auto_find_and_apply.mjs %*
pause
