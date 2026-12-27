@echo off
chcp 65001 >nul
setlocal
set PYTHONUTF8=1
"C:\AI-Studio\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -X utf8 "%~dp0..\tools\ltx25_setup.py" %*
if errorlevel 1 pause
