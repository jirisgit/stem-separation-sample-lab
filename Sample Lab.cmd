@echo off
rem Opens Sample Lab in your browser. Close this window to stop it.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto setup
".venv\Scripts\python.exe" -c "import scipy, send2trash, flask, soundfile, torch" 2>nul || goto setup
goto run
:setup
powershell -ExecutionPolicy Bypass -File setup.ps1 || (pause & exit /b 1)
:run
".venv\Scripts\python.exe" -m samplelab
pause
