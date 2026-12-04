[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$EvidenceFile = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
if (-not $EvidenceFile) { $EvidenceFile = Join-Path $DesktopRoot "acceptance\evidence.json" }
if (-not (Test-Path -LiteralPath $EvidenceFile -PathType Leaf)) { throw "Release evidence record is missing: $EvidenceFile" }
$evidence = Get-Content -LiteralPath $EvidenceFile -Encoding UTF8 -Raw | ConvertFrom-Json
$allowedEvidenceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\evidence")).TrimEnd('\') + '\'
foreach ($checkProperty in @($evidence.checks.PSObject.Properties)) {
    foreach ($artifact in @($checkProperty.Value.evidence)) {
        $relative = [string]$artifact.path
        if ([string]::IsNullOrWhiteSpace($relative) -or [IO.Path]::IsPathRooted($relative)) { throw "Evidence path must remain relative: $relative" }
        $path = [IO.Path]::GetFullPath((Join-Path $DesktopRoot $relative))
        if (-not $path.StartsWith($allowedEvidenceRoot, [StringComparison]::OrdinalIgnoreCase)) { throw "Evidence path escaped the dedicated evidence directory: $relative" }
        if (Test-Path -LiteralPath $path -PathType Leaf) { $artifact.sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash }
    }
}
$temporary = "$EvidenceFile.tmp"
$evidence | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $temporary -Encoding UTF8
Move-Item -LiteralPath $temporary -Destination $EvidenceFile -Force
Write-Host "Existing evidence hashes refreshed; check statuses were not changed." -ForegroundColor Green
