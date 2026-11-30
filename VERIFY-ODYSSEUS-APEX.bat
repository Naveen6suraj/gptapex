@echo off
setlocal
cd /d "%~dp0"
title Odysseus APEX - Release Candidate Verification
if not exist "venv\Scripts\python.exe" (
  echo ERROR: The project virtual environment was not found.
  echo Run START-ODYSSEUS-APEX.bat once to install declared dependencies.
  pause
  exit /b 1
)
echo Running APEX regression, compilation, JavaScript and startup checks...
"%~dp0venv\Scripts\python.exe" scripts\apex-release-check.py --json-out apex-release-check.json
set RESULT=%ERRORLEVEL%
echo.
if not "%RESULT%"=="0" (
  echo VERIFICATION BLOCKED. Read the report in apex-release-check.json.
) else (
  echo RELEASE-CANDIDATE CHECKS PASSED.
  echo Windows browser and real Ollama checks still require manual verification.
)
pause
exit /b %RESULT%
