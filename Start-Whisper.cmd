@echo off
cd /d "%~dp0backend"
set HF_HUB_OFFLINE=1
.venv\Scripts\python.exe listen.py
pause
