@echo off
rem DiaCare AI on THIS COMPUTER AND ON PHONES. Double-click it.
rem It opens DiaCare in the browser of this computer, and phones and other computers on the same
rem Wi-Fi can use it too. Use this one for the Android app and for the QR code on the sign-in page.
rem For this computer only, start start_pc_only.bat instead.
rem
rem The address for the phone is printed when DiaCare starts, and the sign-in page shows a QR code.
rem Windows asks once whether to allow Python through the firewall: allow it.
rem The connection is plain http on your local network, and anyone on that network can open the
rem sign-in page: use it for demonstrations, not with real patient data.
rem
rem   start_pc_and_phone.bat                 start DiaCare and open the browser
rem   start_pc_and_phone.bat --port 9000     use another port
rem   start_pc_and_phone.bat --no-browser    do not open the browser
rem
rem This file runs start_pc_only.bat with the --lan option, so both always behave alike.
call "%~dp0start_pc_only.bat" --lan %*
exit /b %errorlevel%