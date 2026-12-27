@echo off
setlocal

set "DIR=%~dp0"
cd /d "%DIR%"

echo Starting Anime Rich Presence...

if exist "%DIR%venv\Scripts\python.exe" (
    set "PYTHON=%DIR%venv\Scripts\python.exe"
) else (
    set "PYTHON=python"
)

echo Using Python: %PYTHON%
"%PYTHON%" "%DIR%anime_rich_presence.py" %*
