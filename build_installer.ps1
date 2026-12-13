$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if ($env:OS -ne 'Windows_NT') {
    throw 'Сборка установщика Windows должна выполняться в Windows.'
}

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    throw 'Не найдена .venv. Сначала один раз выполните .\setup.ps1'
}

$running = Get-Process -Name 'HardwareDoctor' -ErrorAction SilentlyContinue
if ($running) {
    throw 'Сначала полностью закройте Hardware Doctor, затем повторите сборку.'
}

$version = '1.3.0'
Write-Host "=== Hardware Doctor ${version}: Windows Installer Build ===" -ForegroundColor Cyan

& $python -m PyInstaller --version *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Устанавливаем PyInstaller...' -ForegroundColor Yellow
    & $python -m pip install 'pyinstaller>=6.0'
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось установить PyInstaller.' }
}

# Find Inno Setup 6 compiler from PATH, standard folders, or uninstall registry.
$iscc = $null
$command = Get-Command 'ISCC.exe' -ErrorAction SilentlyContinue
if ($command) { $iscc = $command.Source }

if (-not $iscc) {
    $programFilesX86 = [Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    $isccCandidates = @(
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe'),
        (Join-Path $programFilesX86 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
    )
    foreach ($candidate in $isccCandidates) {
        if ($candidate -and (Test-Path $candidate -PathType Leaf)) { $iscc = $candidate; break }
    }
}

if (-not $iscc) {
    $registryRoots = @(
        'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'
    )
    foreach ($registryRoot in $registryRoots) {
        if (-not (Test-Path $registryRoot)) { continue }
        $entry = Get-ChildItem $registryRoot -ErrorAction SilentlyContinue |
            Get-ItemProperty -ErrorAction SilentlyContinue |
            Where-Object { $_.DisplayName -like 'Inno Setup 6*' -and $_.InstallLocation } |
            Select-Object -First 1
        if ($entry) {
            $candidate = Join-Path $entry.InstallLocation 'ISCC.exe'
            if (Test-Path $candidate -PathType Leaf) { $iscc = $candidate; break }
        }
    }
}

if (-not $iscc) {
    Write-Host ''
    Write-Host 'Не найден Inno Setup 6 Compiler (ISCC.exe).' -ForegroundColor Yellow
    Write-Host 'Установи Inno Setup 6: https://jrsoftware.org/isdl.php' -ForegroundColor Cyan
    throw 'Для создания Setup.exe требуется Inno Setup 6.'
}

Write-Host 'Проверяем синтаксис Python...' -ForegroundColor Cyan
& $python -m compileall -q src
if ($LASTEXITCODE -ne 0) { throw 'compileall завершился ошибкой.' }

Write-Host 'Запускаем автоматические тесты...' -ForegroundColor Cyan
& $python -m pytest -q
if ($LASTEXITCODE -ne 0) { throw 'Тесты не прошли. Установщик не будет собран.' }

$sourceRoot = Join-Path $PSScriptRoot 'src'
$resourcesRoot = Join-Path $PSScriptRoot 'resources'
$entryPoint = Join-Path $sourceRoot 'hardware_doctor\main.py'
if (-not (Test-Path $resourcesRoot -PathType Container)) { throw "Не найдены ресурсы: $resourcesRoot" }
if (-not (Test-Path $entryPoint -PathType Leaf)) { throw "Не найден main.py: $entryPoint" }

$stageRoot = Join-Path $PSScriptRoot '.installer_build'
$stageDist = Join-Path $stageRoot 'dist'
$stageWork = Join-Path $stageRoot 'work'
$stageSpec = Join-Path $stageRoot 'spec'
if (Test-Path $stageRoot) { Remove-Item $stageRoot -Recurse -Force }
New-Item -ItemType Directory -Path $stageDist -Force | Out-Null
New-Item -ItemType Directory -Path $stageWork -Force | Out-Null
New-Item -ItemType Directory -Path $stageSpec -Force | Out-Null

Write-Host 'Собираем приложение...' -ForegroundColor Cyan
$pyInstallerArgs = @(
    '-m', 'PyInstaller',
    '--noconfirm',
    '--clean',
    '--onedir',
    '--windowed',
    '--name', 'HardwareDoctor',
    '--distpath', $stageDist,
    '--workpath', $stageWork,
    '--specpath', $stageSpec,
    '--paths', $sourceRoot,
    '--collect-all', 'langchain',
    '--add-data', ($resourcesRoot + ';resources'),
    '--collect-all', 'langchain_core',
    '--collect-all', 'langchain_ollama',
    '--collect-all', 'langgraph',
    '--collect-all', 'ollama',
    '--collect-all', 'pypdf',
    '--collect-all', 'docx',
    $entryPoint
)
& $python @pyInstallerArgs
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller завершился с ошибкой.' }

$builtFolder = Join-Path $stageDist 'HardwareDoctor'
$builtExe = Join-Path $builtFolder 'HardwareDoctor.exe'
if (-not (Test-Path $builtExe)) { throw 'PyInstaller не создал HardwareDoctor.exe.' }

# Merge previous user data into the new per-user data root. Existing destination
# files win, so an update never overwrites newer reports or the active database.
function Copy-MissingTree([string]$Source, [string]$Destination) {
    if (-not (Test-Path -LiteralPath $Source -PathType Container)) { return }
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    Get-ChildItem -LiteralPath $Source -Force | ForEach-Object {
        $target = Join-Path $Destination $_.Name
        if ($_.PSIsContainer) {
            Copy-MissingTree -Source $_.FullName -Destination $target
        }
        elseif (-not (Test-Path -LiteralPath $target)) {
            Copy-Item -LiteralPath $_.FullName -Destination $target -Force
        }
    }
}

$dataRoot = Join-Path $env:LOCALAPPDATA 'HardwareDoctor'
New-Item -ItemType Directory -Path $dataRoot -Force | Out-Null
foreach ($folder in @('data', 'reports', 'logs')) {
    $target = Join-Path $dataRoot $folder
    $legacySources = @(
        (Join-Path $PSScriptRoot "dist\HardwareDoctor\$folder"),
        (Join-Path $PSScriptRoot $folder)
    )
    foreach ($legacy in $legacySources) {
        if ((Test-Path -LiteralPath $legacy -PathType Container) -and
            ((Resolve-Path $legacy).Path -ne (Resolve-Path $target -ErrorAction SilentlyContinue).Path)) {
            Copy-MissingTree -Source $legacy -Destination $target
        }
    }
}

$releaseDir = Join-Path $PSScriptRoot 'release'
New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null
$issFile = Join-Path $PSScriptRoot 'installer\HardwareDoctor.iss'

Write-Host 'Компилируем установщик...' -ForegroundColor Cyan
& $iscc "/DAppVersion=$version" "/DSourceDir=$builtFolder" "/DOutputDir=$releaseDir" $issFile
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup завершился с ошибкой.' }

$setupExe = Join-Path $releaseDir "HardwareDoctor_Setup_$version.exe"
if (-not (Test-Path $setupExe)) { throw "Установщик не найден: $setupExe" }

Remove-Item $stageRoot -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ''
Write-Host 'УСТАНОВЩИК СОБРАН УСПЕШНО!' -ForegroundColor Green
Write-Host "Файл: $setupExe" -ForegroundColor Green
Write-Host "Пользовательские данные: $dataRoot" -ForegroundColor Green
Write-Host 'Установщик создаёт ярлыки и сохраняет data/reports/logs при удалении программы.' -ForegroundColor Green
