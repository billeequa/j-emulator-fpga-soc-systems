@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if %errorlevel%==0 (
    set "PY=python"
) else (
    where py >nul 2>nul
    if %errorlevel%==0 (
        set "PY=py -3"
    ) else (
        echo Python 3.11+ was not found on PATH.
        echo Install Python 3.11+ and retry.
        pause
        exit /b 1
    )
)

echo Starting J-Emulator web editor...
echo Press Ctrl+C in this window to stop the server.
echo.

if "%~1"=="" (
    %PY% -m jem serve --open
) else (
    %PY% -m jem serve %* --open
)

if errorlevel 1 (
    echo.
    echo J-Emulator exited with an error.
    pause
)
