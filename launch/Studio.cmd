@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Studio.ps1" %*
if errorlevel 1 (
  if /I not "%~1"=="-NoBrowser" pause
  exit /b 1
)
