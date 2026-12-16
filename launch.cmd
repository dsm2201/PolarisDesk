@echo off
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    call "%~dp0install.cmd"
    exit /b
)
start "Polaris Desk" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0app.py"
