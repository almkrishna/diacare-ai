@echo off
rem DiaCare AI - build the Android app: dist\DiaCare_AI.apk
rem Optional: a built app is already in the dist folder. Use this after changing anything in the
rem android folder. The first time it offers to download the build tools (a Java kit and two Android
rem SDK packages, about 320 MB) into android\.tools. Nothing is installed system-wide.
rem No Android Studio and no Gradle are needed.
setlocal EnableExtensions
cd /d "%~dp0.."
title DiaCare AI - build the Android app

if not exist ".venv\Scripts\python.exe" goto :need_setup
".venv\Scripts\python.exe" android\build_apk.py %*
if errorlevel 1 goto :failed
echo.
echo  To put it on a phone: start start_pc_and_phone.bat, open the address it prints in the
echo  phone's browser, choose "Get the Android app" on the sign-in page. See HOW_TO_USE.md.
echo.
pause
exit /b 0

:need_setup
echo  DiaCare AI is not set up yet. Double-click start_pc_only.bat once first.
:failed
echo.
echo  The Android app was not rebuilt. An existing dist\DiaCare_AI.apk is unchanged.
echo.
pause
exit /b 1
