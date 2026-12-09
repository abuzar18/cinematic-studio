@echo off
rem Cinematic Studio launcher. Double-click this file in File Explorer, or the
rem "Cinematic Studio" icon on your desktop. Opening it inside VS Code only shows
rem this text; it has to be run from Explorer or the desktop.
title Cinematic Studio
cd /d "%~dp0pipeline"
set PYTHONUTF8=1
set URL=http://127.0.0.1:8770/

rem Already running? Then just bring up the page.
powershell -NoProfile -Command "try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1', 8770); $c.Close(); exit 0 } catch { exit 1 }" >nul 2>&1
if %errorlevel%==0 (
  start "" "%URL%"
  exit /b 0
)

where python >nul 2>&1
if errorlevel 1 (
  echo Python was not found. Install Python 3.11+ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)

echo Starting Cinematic Studio... your browser opens in a few seconds.
echo Keep this window open (you can minimise it). Closing it never stops a film.
start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 3; Start-Process '%URL%'"
python -m kino ui --no-browser
echo.
echo Cinematic Studio stopped.
pause
