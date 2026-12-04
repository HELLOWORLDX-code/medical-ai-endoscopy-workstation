$ErrorActionPreference = "Stop"

function Resolve-FullPath($Path) {
    $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
}

function Remove-PathSafe($Path, $AllowedRoot) {
    if (!(Test-Path -LiteralPath $Path)) {
        return
    }
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    $allowed = (Resolve-Path -LiteralPath $AllowedRoot).Path
    if (-not $resolved.StartsWith($allowed, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Unsafe cleanup path: $resolved"
    }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}

function Convert-TextFileToCrlf($Path) {
    $text = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    $text = $text -replace "`r`n", "`n"
    $text = $text -replace "`r", "`n"
    $text = $text -replace "`n", "`r`n"
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $text, $utf8NoBom)
}

function Clean-Payload($Path) {
    Get-ChildItem -LiteralPath $Path -Recurse -Force -Directory | Where-Object {
        $_.Name -eq "__pycache__" -or $_.Name -eq ".pytest_cache"
    } | Remove-Item -Recurse -Force
    Get-ChildItem -LiteralPath $Path -Recurse -Force -File | Where-Object {
        $_.Extension -eq ".pyc" -or $_.Extension -eq ".pyo" -or $_.Name -like "*.bak_*"
    } | Remove-Item -Force
    $datasetsRoot = Join-Path $Path "datasets"
    if (Test-Path -LiteralPath $datasetsRoot) {
        $dataExts = @(".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".csv", ".json", ".jsonl")
        Get-ChildItem -LiteralPath $datasetsRoot -Recurse -Force -File | Where-Object {
            $dataExts -contains $_.Extension.ToLowerInvariant()
        } | Remove-Item -Force
    }
    $datasetRoot = Join-Path $Path "datasets\endoscopy_multiclass"
    foreach ($split in @("train", "val", "test")) {
        $splitPath = Join-Path $datasetRoot $split
        if (Test-Path -LiteralPath $splitPath) {
            Get-ChildItem -LiteralPath $splitPath -Force | Remove-Item -Recurse -Force
            New-Item -ItemType File -Force -Path (Join-Path $splitPath ".gitkeep") | Out-Null
        }
    }
    $manifest = Join-Path $datasetRoot "pilot_manifest.csv"
    if (Test-Path -LiteralPath $manifest) { Remove-Item -LiteralPath $manifest -Force }
}

$root = Resolve-FullPath (Join-Path $PSScriptRoot "..")
$release = Join-Path $root "release"
New-Item -ItemType Directory -Force -Path $release | Out-Null

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$buildRoot = Join-Path $release "_build_windows_installer_$stamp"
$buildRootForSed = $buildRoot.TrimEnd([char]92) + "\"
$payloadRoot = Join-Path $buildRoot "payload"
$payloadZip = Join-Path $buildRoot "payload.zip"
$bootstrapCmd = Join-Path $buildRoot "setup.cmd"
$sedPath = Join-Path $buildRoot "iexpress.sed"
$exePath = Join-Path $release "Xinjiang_Endoscopy_AI_Workstation_Setup_$stamp.exe"

New-Item -ItemType Directory -Force -Path $payloadRoot | Out-Null

Write-Host "Copying application files..."
Write-Host "Source: $root"
Write-Host "Payload: $payloadRoot"
$robocopyArgs = @(
    $root,
    $payloadRoot,
    "/E",
    "/XD", ".git", ".agents", ".codex", ".venv", ".pytest_cache", "__pycache__", "release", "runtime", "tests", "work", "outputs",
    "/XF", "*.pyc", "*.pyo",
    "/NFL", "/NDL", "/NJH", "/NJS", "/NP"
)
& robocopy @robocopyArgs | Out-Null
if ($LASTEXITCODE -gt 7) {
    throw "robocopy failed with exit code: $LASTEXITCODE"
}

Clean-Payload $payloadRoot
Get-ChildItem -LiteralPath $payloadRoot -Recurse -Force -File -Include "*.cmd", "*.bat" | ForEach-Object {
    Convert-TextFileToCrlf $_.FullName
}
$payloadFileCount = (Get-ChildItem -LiteralPath $payloadRoot -Recurse -File -Force | Measure-Object).Count
if ($payloadFileCount -eq 0) {
    Write-Host "Robocopy copied 0 files. Trying PowerShell copy fallback..."
    $excludedNames = @(".git", ".agents", ".codex", ".venv", ".pytest_cache", "__pycache__", "release", "runtime", "tests", "work", "outputs")
    $rootItems = Get-ChildItem -LiteralPath $root -Force
    Write-Host "Root items: $($rootItems.Count)"
    foreach ($item in $rootItems) {
        if ($excludedNames -contains $item.Name) {
            continue
        }
        Copy-Item -LiteralPath $item.FullName -Destination $payloadRoot -Recurse -Force
    }
    Clean-Payload $payloadRoot
    Get-ChildItem -LiteralPath $payloadRoot -Recurse -Force -File -Include "*.cmd", "*.bat" | ForEach-Object {
        Convert-TextFileToCrlf $_.FullName
    }
    $payloadFileCount = (Get-ChildItem -LiteralPath $payloadRoot -Recurse -File -Force | Measure-Object).Count
}
if ($payloadFileCount -eq 0) {
    throw "Payload copy produced 0 files. Installer build stopped."
}
Write-Host "Payload files: $payloadFileCount"

Write-Host "Creating payload zip..."
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($payloadRoot, $payloadZip, [System.IO.Compression.CompressionLevel]::Optimal, $false)

$bootstrap = @'
@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Xinjiang Endoscopy AI Workstation Setup

set "SETUP_TEMP=%TEMP%\Xinjiang_Endoscopy_AI_Setup_%RANDOM%%RANDOM%"
mkdir "%SETUP_TEMP%" >nul 2>nul
if errorlevel 1 (
    echo Failed to create temp folder.
    pause
    exit /b 1
)

echo Extracting setup files...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath '%~dp0payload.zip' -DestinationPath '%SETUP_TEMP%' -Force"
if errorlevel 1 (
    echo Failed to extract setup files.
    pause
    exit /b 1
)

echo Starting one-click installer...
call "%SETUP_TEMP%\00_INSTALL_ONE_CLICK.cmd"
set "INSTALL_EXIT=%ERRORLEVEL%"

exit /b %INSTALL_EXIT%
'@
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($bootstrapCmd, ($bootstrap -replace "`n", "`r`n"), $utf8NoBom)

$sed = @"
[Version]
Class=IEXPRESS
SEDVersion=3

[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=1
HideExtractAnimation=0
UseLongFileName=1
InsideCompressed=1
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=%InstallPrompt%
DisplayLicense=%DisplayLicense%
FinishMessage=%FinishMessage%
TargetName=%TargetName%
FriendlyName=%FriendlyName%
AppLaunched=%AppLaunched%
PostInstallCmd=%PostInstallCmd%
AdminQuietInstCmd=%AdminQuietInstCmd%
UserQuietInstCmd=%UserQuietInstCmd%
SourceFiles=SourceFiles

[Strings]
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName=$exePath
FriendlyName=Xinjiang Endoscopy AI Workstation Setup
AppLaunched=setup.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
FILE0=payload.zip
FILE1=setup.cmd

[SourceFiles]
SourceFiles0=$buildRootForSed

[SourceFiles0]
%FILE0%=
%FILE1%=
"@
[System.IO.File]::WriteAllText($sedPath, $sed, $utf8NoBom)

$iexpress = Join-Path $env:WINDIR "System32\iexpress.exe"
if (!(Test-Path -LiteralPath $iexpress)) {
    throw "iexpress.exe was not found on this Windows system."
}

Write-Host "Building single EXE installer..."
& $iexpress /N /Q $sedPath
if ($LASTEXITCODE -ne 0) {
    throw "IExpress failed with exit code: $LASTEXITCODE"
}
if (!(Test-Path -LiteralPath $exePath)) {
    throw "Installer EXE was not created: $exePath"
}

$fileCount = (Get-ChildItem -LiteralPath $payloadRoot -Recurse -File -Force | Measure-Object).Count
$exeItem = Get-Item -LiteralPath $exePath
Write-Host ""
Write-Host "Done."
Write-Host "Installer: $($exeItem.FullName)"
Write-Host "Size: $([math]::Round($exeItem.Length / 1MB, 2)) MB"
Write-Host "Payload files: $fileCount"
