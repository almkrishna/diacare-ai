@echo off
rem DiaCare AI - retrain the screening model from ml\data\pima_diabetes.csv.
rem Optional: the app ships with a trained model. Use it to show the training in a demonstration,
rem or after changing ml\train.py. Takes about two minutes.
rem Extra arguments go to the training script, for example:  scripts\train_model.bat --jobs 4
setlocal EnableExtensions
cd /d "%~dp0.."
title DiaCare AI - train the model

if not exist ".venv\Scripts\python.exe" goto :need_setup
".venv\Scripts\python.exe" -c "import sklearn" >nul 2>nul
if not errorlevel 1 goto :train

echo  scikit-learn is not installed yet. Installing it (about 60 MB) ...
set "PIPSRC="
if exist "wheels\*.whl" set "PIPSRC=--no-index --find-links wheels"
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --no-warn-script-location --only-binary=:all: %PIPSRC% -r requirements-ml.txt
if errorlevel 1 goto :failed

:train
echo.
echo  Comparing five model families with nested cross-validation.
echo  This takes about two minutes ...
echo.
".venv\Scripts\python.exe" -W ignore -m ml.train %*
if errorlevel 1 goto :failed
echo.
echo  Done. The running app uses the new model from the next screening on.
echo  The report for your project is in ml\model\EVALUATION.md
echo.
pause
exit /b 0

:need_setup
echo  DiaCare AI is not set up yet. Double-click start_pc_only.bat once first.
:failed
echo.
echo  The model was not retrained. The existing model is unchanged.
echo.
pause
exit /b 1
