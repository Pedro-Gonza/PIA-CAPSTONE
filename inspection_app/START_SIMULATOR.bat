@echo off
rem No hardware needed: START INSPECTION asks for 8 photos; turntable, light, camera, PLC and cobot are simulated.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Not installed yet - run INSTALL.bat first.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0run_inspector.py" --sim
