<#
.SYNOPSIS
    Douyin Video Extractor - Windows PowerShell Local Launcher
.DESCRIPTION
    Creates .venv if missing, installs dependencies + Playwright Chromium, and launches the Web UI.
#>
param(
    [int]$Port = 8000,
    [string]$OutputDir = ".\downloads",
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $ProjectRoot

Write-Host "=== Douyin Video Extractor (Windows) ===" -ForegroundColor Cyan

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error "Python 3.11+ is required. Please install it from https://www.python.org/downloads/"
    exit 1
}

$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[1/3] Creating virtual environment (.venv)..." -ForegroundColor Yellow
    python -m venv .venv
}

Write-Host "[2/3] Installing package and Playwright Chromium..." -ForegroundColor Yellow
& $VenvPython -m pip install --upgrade pip | Out-Null
& $VenvPython -m pip install -e .
& $VenvPython -m playwright install chromium

$Url = "http://127.0.0.1:$Port"
Write-Host "[3/3] Starting Web UI on $Url (downloads -> $OutputDir)" -ForegroundColor Green

if (-not $NoBrowser) {
    Start-Process $Url
}

& $VenvPython -m douyin_extractor serve --host 127.0.0.1 --port $Port --output $OutputDir
