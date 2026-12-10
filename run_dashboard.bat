@echo off
setlocal
cd /d "%~dp0"
echo Launching visible Chrome on CDP port 9222...
start "Career-Ops Visible Chrome" /D "%~dp0career-ops" cmd /c node launch_visible_browser.mjs --port 9222 --url http://127.0.0.1:8787/
timeout /t 2 /nobreak >nul
netstat -ano | findstr ":8787 " | findstr "LISTENING" >nul
if errorlevel 1 (
  echo Starting dashboard server on http://127.0.0.1:8787/ ...
  python "%~dp0job_dashboard.py" --serve --port 8787
) else (
  echo Dashboard server already running at http://127.0.0.1:8787/
)
pause
