@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

echo ===================================================
echo   Douyin Video Extractor - Windows Local Launcher
echo ===================================================

cd /d "%~dp0\.."

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.11+ not found in PATH.
    echo Please install Python 3.11+ from https://www.python.org/downloads/
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating virtual environment .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"

echo [2/3] Installing dependencies and Playwright Chromium ...
python -m pip install --upgrade pip >nul
pip install -e .
if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
)

playwright install chromium
if errorlevel 1 (
    echo [ERROR] Failed to install Playwright Chromium.
    pause
    exit /b 1
)

if not defined DOUYIN_PORT set DOUYIN_PORT=8000

echo [3/3] Starting Web UI at http://127.0.0.1:%DOUYIN_PORT% ...
start "" "http://127.0.0.1:%DOUYIN_PORT%"
douyin-extract serve --host 127.0.0.1 --port %DOUYIN_PORT%

pause
