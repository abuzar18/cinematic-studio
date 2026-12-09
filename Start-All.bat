@echo off
rem One double-click for everything: the Kinoloom engine, then
rem Cinematic Studio in your browser, each started only if it is not running yet.
rem VoiceStudio opens by itself when a dub needs it; add -WithVoice to open it now.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup\start-all.ps1" %*
