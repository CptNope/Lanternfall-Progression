@echo off
rem Opens the Lanternfall art editor (and the test game) on this PC only: http://localhost:8765/editor.html
rem Fixed pictures are saved to ..\batch\edits and used in place of the generated ones. Close the window to stop.
cd /d "%~dp0"
title Lanternfall art editor
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0serve.ps1" -Page editor.html
if errorlevel 1 pause
