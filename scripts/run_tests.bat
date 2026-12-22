@echo off
rem DiaCare AI - run the automated tests (Python's built-in unittest; nothing extra to install).
rem Tests use their own temporary database and never touch your data. Takes a little over a minute.
rem Extra arguments go to unittest, for example:  scripts\run_tests.bat -v
setlocal EnableExtensions
cd /d "%~dp0.."
title DiaCare AI - tests

if not exist ".venv\Scripts\python.exe" goto :need_setup
".venv\Scripts\python.exe" -m unittest discover -s tests -t . %*
set "RESULT=%errorlevel%"
echo.
if "%RESULT%"=="0" echo  All tests passed.
if not "%RESULT%"=="0" echo  Some tests failed. See above.
echo.
pause
exit /b %RESULT%

:need_setup
echo  DiaCare AI is not set up yet. Double-click start_pc_only.bat once first.
pause
exit /b 1
