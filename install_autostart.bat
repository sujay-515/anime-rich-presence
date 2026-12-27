@echo off
setlocal

set "DIR=%~dp0"
set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "VBS_PATH=%STARTUP_DIR%\AnimeRichPresence.vbs"

set "MODE=http"
set "UNINSTALL=0"

:parse_args
if "%~1"=="" goto done_args
if /i "%~1"=="--tray" (
    set "MODE=tray"
    shift
    goto parse_args
)
if /i "%~1"=="--uninstall" (
    set "UNINSTALL=1"
    shift
    goto parse_args
)
if /i "%~1"=="-h" goto show_help
if /i "%~1"=="--help" goto show_help
echo Unknown option: %~1
goto show_help

:show_help
echo Usage: %~nx0 [--tray] [--uninstall]
echo.
echo   (default)     Launch HTTP bridge silently at Windows login
echo   --tray        Launch system tray app silently at Windows login
echo   --uninstall   Remove the Startup launcher
exit /b 0

:done_args
if "%UNINSTALL%"=="1" (
    if exist "%VBS_PATH%" (
        del /f /q "%VBS_PATH%"
        echo Removed: %VBS_PATH%
    ) else (
        echo Nothing to remove at: %VBS_PATH%
    )
    exit /b 0
)

if /i "%MODE%"=="tray" (
    set "SCRIPT=%DIR%tray_app.py"
    if exist "%DIR%venv\Scripts\pythonw.exe" (
        set "PYTHON=%DIR%venv\Scripts\pythonw.exe"
    ) else (
        set "PYTHON=pythonw"
    )
) else (
    set "SCRIPT=%DIR%anime_rich_presence.py"
    if exist "%DIR%venv\Scripts\pythonw.exe" (
        set "PYTHON=%DIR%venv\Scripts\pythonw.exe"
    ) else if exist "%DIR%venv\Scripts\python.exe" (
        set "PYTHON=%DIR%venv\Scripts\python.exe"
    ) else (
        set "PYTHON=pythonw"
    )
)

> "%VBS_PATH%" echo Set WshShell = CreateObject("WScript.Shell")
>> "%VBS_PATH%" echo WshShell.CurrentDirectory = "%DIR%"
>> "%VBS_PATH%" echo WshShell.Run """%PYTHON%"" ""%SCRIPT%""", 0, False

echo Installed Windows login autostart (%MODE% mode):
echo   %VBS_PATH%
echo.
echo To remove it later: %~nx0 --uninstall
exit /b 0
