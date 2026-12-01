@echo off
setlocal
title AI Vision Inspector - Installer
cd /d "%~dp0"
echo ==============================================================
echo    AI Vision Inspector  -  installer
echo ==============================================================
echo.
echo This installs everything into THIS folder (.venv) and creates
echo desktop shortcuts. Nothing else on the PC is changed, except
echo Python itself if it is missing.
echo.

rem ---------------------------------------------------------------- find Python 3.10 - 3.13
set "PYEXE="
for %%V in (3.11 3.12 3.10 3.13) do call :trypy %%V
if not defined PYEXE call :trydirect
if defined PYEXE goto havepy

rem ---------------------------------------------------------------- install Python 3.11
echo Python 3.10 - 3.13 (64-bit) was not found on this PC.
set "PYINST=%~dp0installers\python-3.11.9-amd64.exe"
if exist "%PYINST%" goto runpyinst
choice /M "Download and install Python 3.11 now (needs internet, about 25 MB)"
if errorlevel 2 goto nopython
set "PYINST=%TEMP%\python-3.11.9-amd64.exe"
echo Downloading Python 3.11.9 ...
curl -L --fail -o "%PYINST%" https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe
if errorlevel 1 goto nopython
:runpyinst
echo Installing Python 3.11 for this user (a progress window will appear) ...
"%PYINST%" /passive InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0 Include_tcltk=1
call :trydirect
if not defined PYEXE goto nopython

:havepy
echo Using Python: %PYEXE%
echo.

rem ---------------------------------------------------------------- virtual environment
if not exist ".venv\Scripts\python.exe" (
    echo Creating private Python environment in .venv ...
    "%PYEXE%" -m venv .venv
    if errorlevel 1 goto fail
)
set "VPY=%~dp0.venv\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip --disable-pip-version-check -q >nul 2>&1

if exist "%~dp0wheels\" (
    echo Installing libraries from the local "wheels" folder - offline ...
    "%VPY%" -m pip install --no-index --find-links "%~dp0wheels" -r requirements.txt --disable-pip-version-check
) else (
    echo Downloading and installing libraries - needs internet ...
    "%VPY%" -m pip install -r requirements.txt --disable-pip-version-check
)
if errorlevel 1 goto fail

echo.
echo Checking libraries ...
"%VPY%" -c "import tkinter, cv2, serial, onnxruntime, PIL, numpy; print('   OK  -  OpenCV', cv2.__version__, ' ONNX Runtime', onnxruntime.__version__)"
if errorlevel 1 goto fail

rem ---------------------------------------------------------------- shortcuts
echo.
set "AUTO="
choice /M "Start the inspector automatically when this user logs in"
if not errorlevel 2 set "AUTO=-Autostart"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0make_shortcuts.ps1" -AppDir "%~dp0." %AUTO%
if errorlevel 1 echo Shortcuts could not be created - use START_INSPECTOR.bat instead.

echo.
echo ==============================================================
echo    Installation complete.
echo.
echo    Desktop shortcuts (English + Espanol):
echo      AI Vision Inspector              - INSPECTOR, production (AUTO)
echo      AI Vision Inspector (DEMO)       - real turntable/camera/model, no PLC
echo      AI Vision Inspector (SIMULATOR)  - no hardware, choose 8 photos
echo.
echo    Settings: config.json  (created on first start)
echo ==============================================================
echo.
choice /M "Start the SIMULATOR now (no hardware needed)"
if not errorlevel 2 start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0run_inspector.py" --sim
exit /b 0

rem ---------------------------------------------------------------- helpers
:trypy
if defined PYEXE exit /b 0
for /f "delims=" %%P in ('py -%1-64 -c "import sys; print(sys.executable)" 2^>nul') do set "PYEXE=%%P"
exit /b 0

:trydirect
if defined PYEXE exit /b 0
for %%D in (Python311 Python312 Python310 Python313) do (
    if not defined PYEXE if exist "%LocalAppData%\Programs\Python\%%D\python.exe" set "PYEXE=%LocalAppData%\Programs\Python\%%D\python.exe"
    if not defined PYEXE if exist "%ProgramFiles%\%%D\python.exe" set "PYEXE=%ProgramFiles%\%%D\python.exe"
)
exit /b 0

:nopython
echo.
echo Python could not be installed automatically.
echo Install Python 3.11 (64-bit) from https://www.python.org/downloads/windows/
echo tick "Add python.exe to PATH", then run INSTALL.bat again.
pause
exit /b 1

:fail
echo.
echo *** Installation FAILED - see the messages above. ***
echo If this PC has no internet, run PREPARE_OFFLINE.bat on a PC that has,
echo then copy the whole folder (with "wheels" and "installers") here.
pause
exit /b 1
