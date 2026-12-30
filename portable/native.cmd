@echo off
set HF_HUB_OFFLINE=1
"%~dp0..\runtime\python.exe" -B -u "%~dp0native.py" "%~1"
