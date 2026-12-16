@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.13 -m venv .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
start "Polaris Desk" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0app.py"
exit /b 0

:failed
echo Installation failed. Install Python 3.13 x64 with the Python Launcher and retry.
pause
exit /b 1
