@echo off
setlocal
cd /d "%~dp0"
python "%~dp0scan_startups_india.py" %*
python "%~dp0scan_startups_france.py" %*
python "%~dp0scan_station_f.py" %*
python "%~dp0job_hub.py" import-fresh
pause
