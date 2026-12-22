@echo off
rem DiaCare AI - maintenance commands. Run it from a Command Prompt; on its own it lists the commands.
rem   scripts\manage.bat status
rem   scripts\manage.bat create-user --role admin --email you@example.org --name "Your Name"
rem   scripts\manage.bat reset-password --email you@example.org
rem   scripts\manage.bat remove-demo
setlocal EnableExtensions
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" goto :need_setup
".venv\Scripts\python.exe" manage.py %*
exit /b %errorlevel%

:need_setup
echo  DiaCare AI is not set up yet. Double-click start_pc_only.bat once first.
exit /b 1
