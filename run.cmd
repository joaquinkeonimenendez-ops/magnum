@echo off
rem one-command launcher for Windows: run [command]
setlocal
cd /d "%~dp0"

where uv >nul 2>nul
if %errorlevel%==0 (
    uv run magnum %*
    exit /b %errorlevel%
)

where python >nul 2>nul
if not %errorlevel%==0 (
    echo Magnum needs Python 3.11 or newer: https://www.python.org/downloads/
    exit /b 1
)

if not exist .venv\Scripts\magnum.exe (
    echo First run: installing Magnum into .venv ^(about a minute^)...
    python -m venv .venv || exit /b 1
    .venv\Scripts\python -m pip install --quiet --upgrade pip
    .venv\Scripts\python -m pip install --quiet -e . || exit /b 1
)
.venv\Scripts\magnum %*
