@echo off
rem Opens the app in your browser. Close this window to stop it.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto setup
if not exist "models\mvsep_mega_53.ckpt" goto setup
goto run
:setup
powershell -ExecutionPolicy Bypass -File setup.ps1 || (pause & exit /b 1)
:run
".venv\Scripts\python.exe" -m stemsplit app
pause
