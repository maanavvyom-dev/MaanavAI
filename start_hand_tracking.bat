@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo Maanav's Python environment was not found at .venv\Scripts\pythonw.exe
    pause
    exit /b 1
)
start "Maanav Hand Tracking Studio" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0hand_tracking_studio.pyw"
