@echo off
setlocal
cd /d "%~dp0"
python "%~dp0job_hub.py" sync
python "%~dp0job_hub.py" import-fresh
python "%~dp0job_hub.py" status
pause
