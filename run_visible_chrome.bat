@echo off
setlocal
cd /d "%~dp0career-ops"
echo Launching visible Chrome on CDP port 9222 and opening Dashboard...
node launch_visible_browser.mjs --port 9222 --url http://127.0.0.1:8787/
pause
