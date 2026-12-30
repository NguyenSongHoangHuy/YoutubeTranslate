@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Register.ps1" %1
pause
