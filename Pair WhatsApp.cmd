@echo off
title Ultron - pair WhatsApp
set "HERMES_HOME=%LOCALAPPDATA%\hermes"
set "HERMES=%LOCALAPPDATA%\hermes\hermes-agent\venv\Scripts\hermes.exe"
"%HERMES%" whatsapp
echo.
echo Restarting Ultron so WhatsApp goes live...
"%HERMES%" gateway stop
echo Done. The tray brings Ultron back within 20 seconds.
pause
