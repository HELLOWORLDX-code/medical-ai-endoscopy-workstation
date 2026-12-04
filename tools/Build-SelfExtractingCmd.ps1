$ErrorActionPreference = "Stop"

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

$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$release = Join-Path $root "release"
New-Item -ItemType Directory -Force -Path $release | Out-Null

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$buildRoot = Join-Path $release "_build_self_extracting_cmd_$stamp"
$payloadRoot = Join-Path $buildRoot "payload"
$payloadZip = Join-Path $buildRoot "payload.zip"
$setupCmd = Join-Path $release "Xinjiang_Endoscopy_AI_Workstation_OneClick_Setup_$stamp.cmd"

New-Item -ItemType Directory -Force -Path $payloadRoot | Out-Null

$excludedNames = @(".git", ".agents", ".codex", ".venv", ".pytest_cache", "__pycache__", "release", "runtime", "tests", "work", "outputs")
foreach ($item in Get-ChildItem -LiteralPath $root -Force) {
    if ($excludedNames -contains $item.Name) {
        continue
    }
    Copy-Item -LiteralPath $item.FullName -Destination $payloadRoot -Recurse -Force
}
Clean-Payload $payloadRoot
Get-ChildItem -LiteralPath $payloadRoot -Recurse -Force -File | Where-Object {
    $_.Extension -eq ".cmd" -or $_.Extension -eq ".bat"
} | ForEach-Object {
    Convert-TextFileToCrlf $_.FullName
}

$payloadFileCount = (Get-ChildItem -LiteralPath $payloadRoot -Recurse -File -Force | Measure-Object).Count
if ($payloadFileCount -eq 0) {
    throw "Payload copy produced 0 files."
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($payloadRoot, $payloadZip, [System.IO.Compression.CompressionLevel]::Optimal, $false)

$header = @'
@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Xinjiang Endoscopy AI Workstation - One Click Setup

set "WORK_DIR=%TEMP%\Xinjiang_Endoscopy_AI_Setup_%RANDOM%%RANDOM%"
set "B64_FILE=%WORK_DIR%\payload.b64"
set "ZIP_FILE=%WORK_DIR%\payload.zip"
set "APP_DIR=%WORK_DIR%\app"

mkdir "%WORK_DIR%" >nul 2>nul
if errorlevel 1 (
    echo Failed to create temp folder.
    pause
    exit /b 1
)

echo Preparing installer package...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$self='%~f0'; $marker='-----BEGIN PAYLOAD BASE64-----'; $text=[IO.File]::ReadAllText($self,[Text.Encoding]::UTF8); $idx=$text.LastIndexOf($marker); if($idx -lt 0){exit 2}; $b64=$text.Substring($idx + $marker.Length) -replace '[^A-Za-z0-9+/=]',''; [IO.File]::WriteAllBytes($env:ZIP_FILE,[Convert]::FromBase64String($b64))"
if errorlevel 1 (
    echo Failed to restore embedded package.
    pause
    exit /b 1
)

echo Extracting software files...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath $env:ZIP_FILE -DestinationPath $env:APP_DIR -Force"
if errorlevel 1 (
    echo Failed to extract software files.
    pause
    exit /b 1
)

echo Starting one-click installer...
call "%APP_DIR%\00_INSTALL_ONE_CLICK.cmd"
set "INSTALL_EXIT=%ERRORLEVEL%"
exit /b %INSTALL_EXIT%

-----BEGIN PAYLOAD BASE64-----
'@

$base64 = [Convert]::ToBase64String([System.IO.File]::ReadAllBytes($payloadZip))
$wrapped = ($base64 -split "(.{1,76})" | Where-Object { $_ -ne "" }) -join "`r`n"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($setupCmd, (($header -replace "`n", "`r`n") + $wrapped + "`r`n"), $utf8NoBom)

$item = Get-Item -LiteralPath $setupCmd
Write-Host "Done."
Write-Host "Installer: $($item.FullName)"
Write-Host "Size: $([math]::Round($item.Length / 1MB, 2)) MB"
Write-Host "Payload files: $payloadFileCount"
