@echo off
rem Starts the eye tracker with the Python venv from README.md.
rem Double-click it, or pass options: run-tracker.bat --port COM40 --no-mirror
set "VENV=%USERPROFILE%\.venvs\eye-tracker"
if not exist "%VENV%\Scripts\python.exe" (
  echo Python venv not found at %VENV%. See README.md, step 1.
  pause
  exit /b 1
)
"%VENV%\Scripts\python.exe" "%~dp0tracker.py" %*
if errorlevel 1 pause
