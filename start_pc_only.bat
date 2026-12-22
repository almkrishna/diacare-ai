@echo off
rem DiaCare AI on THIS COMPUTER ONLY. Double-click it.
rem It opens DiaCare in the browser of this computer. Phones and other computers cannot reach it.
rem To use DiaCare on a phone as well (Android app, QR code), start start_pc_and_phone.bat instead.
rem
rem The first time, it installs what is missing; after that it just starts DiaCare.
rem
rem   start_pc_only.bat                 start DiaCare and open the browser
rem   start_pc_only.bat --port 9000     use another port
rem   start_pc_only.bat --no-browser    do not open the browser
rem   start_pc_only.bat setup           install only, do not start
rem   start_pc_only.bat setup full      install only, including scikit-learn for retraining the model
rem
rem start_pc_and_phone.bat runs this same file with the --lan option, so both always behave alike.
rem Everything else (tests, retraining, accounts, offline bundle, building the Android app) is in
rem the scripts folder. HOW_TO_USE.md says when to use what.
setlocal EnableExtensions
cd /d "%~dp0"
title DiaCare AI

set "SETUP_ONLY="
set "FULL="
set "NOPAUSE="
set "RUNARGS="
:parse_args
if "%~1"=="" goto :args_done
if /i "%~1"=="setup" goto :arg_setup
if /i "%~1"=="full" goto :arg_full
if /i "%~1"=="nopause" goto :arg_nopause
set "RUNARGS=%RUNARGS% %1"
goto :arg_next
:arg_setup
set "SETUP_ONLY=1"
goto :arg_next
:arg_full
set "FULL=1"
goto :arg_next
:arg_nopause
set "NOPAUSE=1"
:arg_next
shift
goto :parse_args
:args_done

rem ---- 0. is the whole folder here? (not started from inside a .zip) -------
if not exist "run.py" goto :wrong_folder
if not exist "requirements.txt" goto :wrong_folder
if not exist "diacare\__init__.py" goto :wrong_folder

rem ---- 1. the private Python environment (.venv) ---------------------------
if not exist ".venv\Scripts\python.exe" goto :find_python
".venv\Scripts\python.exe" -c "import sys" >nul 2>nul
if not errorlevel 1 goto :venv_ready
echo  The .venv folder does not work on this computer. It was probably copied
echo  from another one. Rebuilding it ...
rmdir /s /q ".venv"

:find_python
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto :make_venv
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
if not defined PY goto :no_python
:make_venv
echo.
echo  Setting up DiaCare AI for the first time. This takes a few minutes.
echo.
echo  Creating a private Python environment in the .venv folder ...
%PY% -m venv ".venv"
if errorlevel 1 goto :venv_failed
:venv_ready
set "VPY=.venv\Scripts\python.exe"

rem A "wheels" folder, if present, is used instead of the internet.
set "PIPSRC="
if exist "wheels\*.whl" set "PIPSRC=--no-index --find-links wheels"

rem ---- 2. packages: installed when the list is new or has changed, or one is missing
fc /b "requirements.txt" ".venv\requirements.installed" >nul 2>nul
if errorlevel 1 goto :install_packages
"%VPY%" -c "import flask, waitress, pypdf, fpdf" >nul 2>nul
if not errorlevel 1 goto :packages_ready
:install_packages
if defined PIPSRC echo  Using the packages in the wheels folder: no internet connection needed.
echo  Installing the app's packages: Flask, waitress, pypdf, fpdf2 ...
"%VPY%" -m pip install --disable-pip-version-check --no-warn-script-location --prefer-binary %PIPSRC% -r requirements.txt
if errorlevel 1 goto :pip_failed
copy /y "requirements.txt" ".venv\requirements.installed" >nul
:packages_ready

rem ---- 3. scikit-learn, only when asked for with "full" --------------------
rem The app does not need it: it uses the trained model in ml\model\model.json.
if not defined FULL goto :ml_done
"%VPY%" -c "import sklearn" >nul 2>nul
if not errorlevel 1 goto :ml_done
echo  Installing scikit-learn for retraining the model ...
"%VPY%" -m pip install --disable-pip-version-check --no-warn-script-location --only-binary=:all: %PIPSRC% -r requirements-ml.txt
if not errorlevel 1 goto :ml_done
echo.
echo  [!] scikit-learn could not be installed. That is fine: DiaCare AI runs with
echo      the trained model that is already in ml\model. Only retraining will
echo      not work until it is installed.
:ml_done

rem ---- 4. database and demo data, when there is no database yet ------------
rem Skipped when the data folder has been moved with DIACARE_DATA_DIR.
if defined DIACARE_DATA_DIR goto :data_ready
if exist "instance\diacare.db" goto :data_ready
echo  Preparing the database and the demo data ...
"%VPY%" manage.py init
if errorlevel 1 goto :failed
"%VPY%" manage.py seed-demo
if errorlevel 1 goto :failed
echo.
:data_ready

if defined SETUP_ONLY goto :setup_done

rem ---- 5. start -------------------------------------------------------------
"%VPY%" run.py%RUNARGS%
if errorlevel 1 goto :failed
exit /b 0

:setup_done
echo.
echo  DiaCare AI is set up. To start it, double-click
echo    start_pc_only.bat        for this computer only, or
echo    start_pc_and_phone.bat   for this computer and phones on the same Wi-Fi.
echo.
if not defined NOPAUSE pause
exit /b 0

:no_python
echo  [X] Python 3.10 or newer was not found on this computer.
echo.
echo      1. Download it from https://www.python.org/downloads/
echo      2. In the installer, tick "Add python.exe to PATH".
echo      3. Start DiaCare AI again.
goto :failed

:wrong_folder
echo  [X] The DiaCare AI files were not found next to this file.
echo.
echo      If you opened the project from inside a .zip file, extract the whole
echo      folder first: right-click the .zip, choose "Extract All", then run
echo      DiaCare AI from the extracted folder.
goto :failed

:venv_failed
echo.
echo  [X] The Python environment could not be created.
echo      Check that this folder is not read-only and that there is free disk space.
goto :failed

:pip_failed
echo.
echo  [X] The packages could not be installed.
if defined PIPSRC goto :pip_failed_offline
echo      Check the internet connection and start again. For a computer without
echo      internet, see "No internet on the other computer" in HOW_TO_USE.md.
goto :failed

:pip_failed_offline
echo      The wheels folder does not match the Python on this computer. It has to
echo      be made by scripts\make_offline_bundle.bat with the same Python version.
echo      To download the packages from the internet instead, delete the wheels
echo      folder and start again.
goto :failed

:failed
echo.
echo  DiaCare AI did not start. The messages above say what went wrong.
echo.
if not defined NOPAUSE pause
exit /b 1
