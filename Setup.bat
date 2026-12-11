@echo off
rem One-time setup. Add  -AddToStartup  after setup.ps1 below to launch the recorder at login.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
pause
