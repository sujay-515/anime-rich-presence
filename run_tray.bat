@echo off
setlocal

set "DIR=%~dp0"
cd /d "%DIR%"

if exist "%DIR%venv\Scripts\pythonw.exe" (
    set "PYTHON=%DIR%venv\Scripts\pythonw.exe"
) else if exist "%DIR%venv\Scripts\python.exe" (
    set "PYTHON=%DIR%venv\Scripts\python.exe"
) else (
    set "PYTHON=pythonw"
)

start "" "%PYTHON%" "%DIR%tray_app.py" %*
