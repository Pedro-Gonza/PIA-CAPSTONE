@echo off
rem Run this on a PC WITH internet. It downloads everything the operator PC needs
rem into "wheels" and "installers". Then copy this whole folder to the operator PC
rem (USB stick) and run INSTALL.bat there - no internet needed.
setlocal
cd /d "%~dp0"
if not exist installers mkdir installers
echo Downloading Python 3.11.9 installer ...
curl -L --fail -o "installers\python-3.11.9-amd64.exe" https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe
if errorlevel 1 goto fail
set "DL=python"
py -3.11 -c "import sys" >nul 2>&1 && set "DL=py -3.11"
echo Downloading libraries for Windows 64-bit / Python 3.11 ...
%DL% -m pip download -r requirements.txt -d wheels --only-binary=:all: --platform win_amd64 --python-version 3.11 --implementation cp
if errorlevel 1 goto fail
echo.
echo Done. Copy this whole folder to the operator PC and run INSTALL.bat.
pause
exit /b 0
:fail
echo FAILED - see messages above.
pause
exit /b 1
