@echo off
rem SlotRecorder APK hub (run on the intranet PC; keep this window open, or install it as a service)
chcp 65001 >nul
cd /d "%~dp0"
python serve_apk.py 8790
pause
