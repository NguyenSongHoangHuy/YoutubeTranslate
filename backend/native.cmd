@echo off
set HF_HUB_OFFLINE=1
"%~dp0.venv\Scripts\python.exe" -u "%~dp0native.py" "%~1"

