$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

Write-Host '=== Hardware Doctor: setup ===' -ForegroundColor Cyan
$python = Get-Command py -ErrorAction SilentlyContinue
if (-not $python) {
    throw 'Python Launcher (py) not found. Install Python 3.11+ from python.org and enable the launcher.'
}

py -3 -c "import sys; assert sys.version_info >= (3, 11), 'Python 3.11 or newer is required'"
if ($LASTEXITCODE -ne 0) { throw 'Python 3.11 or newer is required. Install a supported Python version and enable the Python Launcher.' }
py -3 -m venv .venv
if ($LASTEXITCODE -ne 0) { throw 'Failed to create virtual environment.' }

& .\.venv\Scripts\python.exe -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'pip upgrade failed.' }
& .\.venv\Scripts\python.exe -m pip install -e '.[dev,agent]'
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }

Write-Host ''
Write-Host 'Setup complete. ReAct dependencies installed. Run .\run.ps1 to launch Hardware Doctor.' -ForegroundColor Green
