@echo off
rem Starts the tray app with no console window. Look for the grey dot in the system tray.
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0recorder.py"
