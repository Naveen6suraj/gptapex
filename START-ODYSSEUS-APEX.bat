@echo off
setlocal
cd /d "%~dp0"
title Odysseus APEX Launcher
if not exist "launch-windows.ps1" (
  echo ERROR: launch-windows.ps1 was not found.
  echo Extract the complete ZIP archive before running this file.
  pause
  exit /b 1
)
echo Starting Odysseus APEX setup and local server...
echo This window must remain open while you use the application.
echo.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0launch-windows.ps1" -Port 7000 -BindHost 127.0.0.1
if errorlevel 1 (
  echo.
  echo Odysseus APEX stopped or could not start. Read the error above.
  pause
)
endlocal
