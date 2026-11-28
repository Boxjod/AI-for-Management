@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-feishu.ps1" %*
pause
