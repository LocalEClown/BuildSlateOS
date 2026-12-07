@echo off
setlocal enabledelayedexpansion
title BuildSlateOS v0.6.0 Tech Demo (Windowed)

cd /d "%~dp0"

echo ===================================================
echo   BuildSlateOS v0.6.0 — Windows Tech Demo Runner
echo ===================================================
echo.

rem Check for Python installation (python or py launcher)
set "PY_CMD="
where python >nul 2>nul
if %errorlevel% equ 0 (
    set "PY_CMD=python"
) else (
    where py >nul 2>nul
    if %errorlevel% equ 0 (
        set "PY_CMD=py -3"
    )
)

if "%PY_CMD%"=="" (
    echo [ERROR] Python 3 was not found in your system PATH.
    echo.
    echo To run this tech demo:
    echo 1. Download Python 3.10+ from https://www.python.org/downloads/
    echo 2. Check the box "Add Python to PATH" during installation.
    echo 3. Re-run this launcher.
    echo.
    pause
    exit /b 1
)

echo Checking dependencies...
%PY_CMD% -c "import PySide6" >nul 2>nul
if %errorlevel% neq 0 (
    echo [INFO] PySide6 GUI framework not found. Installing via pip...
    echo (This is a one-time automatic setup for this tech demo)
    echo.
    %PY_CMD% -m pip install --upgrade pip >nul 2>nul
    %PY_CMD% -m pip install PySide6
    if %errorlevel% neq 0 (
        echo [ERROR] Failed to install PySide6. Please run: pip install PySide6
        pause
        exit /b 1
    )
    echo [OK] PySide6 installed successfully.
    echo.
)

echo Starting BuildSlateOS in windowed mode...
echo (Press Guide or Select+Start for Quick Guide drawer)
echo (Press F11 to toggle fullscreen at any time)
echo.
%PY_CMD% "%~dp0buildui\app.py" --windowed

if %errorlevel% neq 0 (
    echo.
    echo BuildSlateOS exited with code %errorlevel%.
    pause
)
