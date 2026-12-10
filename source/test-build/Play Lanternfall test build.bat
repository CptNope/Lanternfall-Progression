@echo off
rem Plays Lanternfall with the generated art and audio, on this PC only (http://localhost).
rem Nothing here changes the game repo. Close the window to stop the test server.
cd /d "%~dp0"
title Lanternfall test build
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0serve.ps1"
if errorlevel 1 pause
