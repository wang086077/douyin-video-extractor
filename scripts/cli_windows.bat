@echo off
chcp 65001 >nul
cd /d "%~dp0\.."

if not exist ".venv\Scripts\douyin-extract.exe" (
    echo [INFO] Virtual environment not initialized yet. Run scripts\start_windows.bat first.
    exit /b 1
)

".venv\Scripts\douyin-extract.exe" %*
