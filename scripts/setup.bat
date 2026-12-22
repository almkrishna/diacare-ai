@echo off
rem DiaCare AI - install without starting the app.
rem You do not normally need this: start_pc_only.bat installs by itself the first time.
rem Use it to prepare a computer in advance, for example before a demonstration.
rem
rem   scripts\setup.bat         install what the app needs (about 12 MB of packages)
rem   scripts\setup.bat full    also install scikit-learn for retraining (about 60 MB more)
call "%~dp0..\start_pc_only.bat" setup %*
exit /b %errorlevel%
