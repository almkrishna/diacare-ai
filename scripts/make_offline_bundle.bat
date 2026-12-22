@echo off
rem DiaCare AI - download every package into a "wheels" folder, so that DiaCare AI can later be
rem installed on a computer WITHOUT internet. Run this once on a computer that has internet, then
rem copy the whole DiaCare folder (including wheels) to the other computer and double-click
rem start_pc_only.bat there. The other computer needs the same Python version (for example 3.13).
setlocal EnableExtensions
cd /d "%~dp0.."
title DiaCare AI - offline bundle

if not exist ".venv\Scripts\python.exe" goto :need_setup
echo  Downloading packages into the wheels folder (about 70 MB) ...
".venv\Scripts\python.exe" -m pip download --disable-pip-version-check --only-binary=:all: -d wheels -r requirements.txt -r requirements-ml.txt
if errorlevel 1 goto :failed
echo.
".venv\Scripts\python.exe" -c "import sys, struct; print('  Done. The bundle is for Python %%d.%%d on %%d-bit Windows.' %% (sys.version_info[0], sys.version_info[1], struct.calcsize('P') * 8))"
echo  Copy this whole folder to the other computer and double-click start_pc_only.bat there.
echo.
pause
exit /b 0

:need_setup
echo  DiaCare AI is not set up yet. Double-click start_pc_only.bat once first.
:failed
echo.
echo  The offline bundle was not created.
echo.
pause
exit /b 1
