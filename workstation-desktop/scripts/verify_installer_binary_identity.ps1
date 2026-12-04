[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$InstallerPath,
    [string]$DesktopRoot = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$configPath = Join-Path $DesktopRoot "src-tauri\tauri.conf.json"
foreach ($path in @($InstallerPath, $configPath)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Installer identity input is missing: $path" }
}

$config = Get-Content -LiteralPath $configPath -Encoding UTF8 -Raw | ConvertFrom-Json
$file = Get-Item -LiteralPath $InstallerPath
$version = $file.VersionInfo
if ([string]$version.ProductName -ne [string]$config.productName) { throw "Installer ProductName does not match the reviewed Tauri configuration." }
if ([string]$version.FileDescription -ne [string]$config.productName) { throw "Installer FileDescription does not match the reviewed Tauri configuration." }
if (-not ([string]$version.ProductVersion).StartsWith([string]$config.version, [StringComparison]::Ordinal)) { throw "Installer ProductVersion does not match the reviewed Tauri configuration." }

Write-Host "Installer binary identity passed: $($file.FullName)" -ForegroundColor Green
