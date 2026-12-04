[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$EvidencePath = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)

$configPath = Join-Path $DesktopRoot "src-tauri\tauri.conf.json"
$cargoPath = Join-Path $DesktopRoot "src-tauri\Cargo.toml"
$mainPath = Join-Path $DesktopRoot "src-tauri\src\main.rs"
$internalBuildPath = Join-Path $DesktopRoot "scripts\build_internal_desktop.ps1"

foreach ($path in @($configPath, $cargoPath, $mainPath, $internalBuildPath)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Desktop release contract input is missing: $path"
    }
}

$config = Get-Content -LiteralPath $configPath -Encoding UTF8 -Raw | ConvertFrom-Json
$mainWindow = @($config.app.windows)[0]
if ($null -eq $mainWindow) { throw "Tauri main window is not defined." }
if (-not [bool]$mainWindow.visible) { throw "The production desktop window must be visible by default." }
if (-not [bool]$mainWindow.maximized) { throw "The workstation window must be maximized by default." }
if ([string]$config.build.frontendDist -ne "../dist") {
    throw "The production desktop must load bundled ../dist assets."
}

$cargo = Get-Content -LiteralPath $cargoPath -Encoding UTF8 -Raw
if ($cargo -notmatch '(?m)^custom-protocol\s*=\s*\["tauri/custom-protocol"\]\s*$') {
    throw "Cargo.toml is missing the Tauri custom-protocol feature."
}

$main = Get-Content -LiteralPath $mainPath -Encoding UTF8 -Raw
foreach ($marker in @(
    "SingleInstanceGuard",
    "focus_existing_window",
    "BackendState::launch",
    "RunEvent::Exit",
    "window.show()",
    "window.set_focus()"
)) {
    if (-not $main.Contains($marker)) {
        throw "Desktop startup chain marker is missing: $marker"
    }
}

$internalBuild = Get-Content -LiteralPath $internalBuildPath -Encoding UTF8 -Raw
if ($internalBuild -notmatch 'cargo(?:\.exe)?\s+build\s+--release\s+--features\s+custom-protocol') {
    throw "The internal build script does not require custom-protocol."
}
if ($internalBuild -match 'Start-Process.+medical-ai-workstation') {
    throw "The internal build script must not auto-launch the workstation."
}

$result = [ordered]@{
    schema_version = 1
    check = "desktop_release_mode_contract"
    status = "passed"
    frontend_dist = [string]$config.build.frontendDist
    window_visible = [bool]$mainWindow.visible
    window_maximized = [bool]$mainWindow.maximized
    custom_protocol_required = $true
    single_instance_required = $true
    checked_at = [DateTimeOffset]::Now.ToString("o")
}

if ($EvidencePath) {
    $fullEvidencePath = [IO.Path]::GetFullPath($EvidencePath)
    New-Item -ItemType Directory -Path (Split-Path -Parent $fullEvidencePath) -Force | Out-Null
    $result | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $fullEvidencePath -Encoding UTF8
}

$result | ConvertTo-Json -Depth 4
