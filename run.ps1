$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path '.\.venv\Scripts\python.exe')) {
    throw 'Environment not found. First run: .\setup.ps1'
}
& .\.venv\Scripts\python.exe -m hardware_doctor.main
