[CmdletBinding()]
param([string]$KitRoot = "")

$ErrorActionPreference = "Stop"
if (-not $KitRoot) { $KitRoot = Split-Path -Parent $PSScriptRoot }
$KitRoot = [IO.Path]::GetFullPath($KitRoot)
$manifestPath = Join-Path $KitRoot "kit-manifest.json"
if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) { throw "Acceptance kit manifest is missing: $manifestPath" }
$manifest = Get-Content -LiteralPath $manifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
$prefix = $KitRoot.TrimEnd('\') + '\'
foreach ($record in @($manifest.files)) {
    $relative = [string]$record.path
    if ([IO.Path]::IsPathRooted($relative)) { throw "Kit manifest contains an absolute path: $relative" }
    $path = [IO.Path]::GetFullPath((Join-Path $KitRoot ($relative -replace '/', '\')))
    if (-not $path.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { throw "Kit file escaped the kit root: $relative" }
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Kit file is missing: $relative" }
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne [string]$record.sha256) { throw "Kit file hash mismatch: $relative" }
}
Write-Host "Acceptance kit integrity passed: $($manifest.build_id)" -ForegroundColor Green

