[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$EvidenceFile,
    [Parameter(Mandatory = $true)][switch]$ConfirmRealExecution
)

$ErrorActionPreference = "Stop"
if (-not $ConfirmRealExecution) { throw "ConfirmRealExecution must be explicitly true after real execution and human review." }
$DesktopRoot = Split-Path -Parent $PSScriptRoot
$EvidenceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\evidence")).TrimEnd('\') + '\'
$AcceptanceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance")).TrimEnd('\') + '\'
$EvidenceFile = [IO.Path]::GetFullPath($EvidenceFile)
$OfficialEvidenceFile = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\evidence.json"))
if ($EvidenceFile -ne $OfficialEvidenceFile) { throw "Final release evidence must be sealed only at the official evidence.json path." }
if (-not (Test-Path -LiteralPath $EvidenceFile -PathType Leaf)) { throw "Release evidence file is missing: $EvidenceFile" }
if (-not $EvidenceFile.StartsWith($AcceptanceRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "EvidenceFile must remain inside the workstation acceptance directory."
}
foreach ($path in @($AcceptanceRoot.TrimEnd('\'), $EvidenceRoot.TrimEnd('\'), $EvidenceFile)) {
    $item = Get-Item -LiteralPath $path -Force
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "Release evidence must not use a symbolic link, junction, or other reparse point: $path" }
}

$evidence = Get-Content -LiteralPath $EvidenceFile -Encoding UTF8 -Raw | ConvertFrom-Json
$requested = @($evidence.checks.PSObject.Properties | ForEach-Object { [string]$_.Name } | Sort-Object)
if ($requested.Count -eq 0) { throw "Release evidence has no configured checks to finalize." }

function Assert-PathHasNoReparsePoints([string]$Path) {
    $relative = $Path.Substring($EvidenceRoot.Length).TrimStart('\')
    $current = $EvidenceRoot.TrimEnd('\')
    foreach ($segment in ($relative -split '[\\/]')) {
        if ([string]::IsNullOrWhiteSpace($segment)) { continue }
        $current = Join-Path $current $segment
        $item = Get-Item -LiteralPath $current -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Evidence paths must not traverse a symbolic link, junction, or other reparse point: $current"
        }
    }
}

function Invoke-RequiredPowerShellVerifier([string]$Name) {
    $verifier = Join-Path $PSScriptRoot $Name
    if (-not (Test-Path -LiteralPath $verifier -PathType Leaf)) { throw "Required release verifier is missing: $Name" }
    $global:LASTEXITCODE = 0
    & $verifier
    if ($LASTEXITCODE -ne 0) { throw "Required release verifier returned a non-zero exit code ($LASTEXITCODE): $Name" }
}

function Invoke-RequiredAstVerifier() {
    Push-Location -LiteralPath $DesktopRoot
    try {
        $global:LASTEXITCODE = 0
        & npm.cmd run contracts:phase2:ast
        if ($LASTEXITCODE -ne 0) { throw "Required AST contract verifier returned a non-zero exit code: $LASTEXITCODE" }
    }
    finally {
        Pop-Location
    }
}

foreach ($name in $requested) {
    $entry = $evidence.checks.$name
    if ($null -eq $entry) { throw "Unknown release evidence check: $name" }
    if ([string]$entry.status -notin @("pending", "passed")) { throw "Evidence check $name has an unsupported status: $($entry.status)" }
    $artifacts = @($entry.evidence)
    if ($artifacts.Count -eq 0) { throw "Evidence check $name has no configured evidence artifacts." }
    foreach ($artifact in $artifacts) {
        $relative = [string]$artifact.path
        if ([string]::IsNullOrWhiteSpace($relative) -or [IO.Path]::IsPathRooted($relative)) { throw "Evidence artifact path must be a relative path: $name" }
        $path = [IO.Path]::GetFullPath((Join-Path $DesktopRoot $relative))
        if (-not $path.StartsWith($EvidenceRoot, [StringComparison]::OrdinalIgnoreCase)) { throw "Evidence artifact escaped the dedicated evidence folder: $relative" }
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Real evidence is missing for ${name}: $relative" }
        Assert-PathHasNoReparsePoints $path
        if ((Get-Item -LiteralPath $path).Length -lt 16) { throw "Evidence artifact is implausibly small for ${name}: $relative" }
        $artifact.sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
    }
    $entry.status = "passed"
}

$evidence.tested_at = [DateTimeOffset]::Now.ToString("o")
$temporary = "$EvidenceFile.tmp"
if (Test-Path -LiteralPath $temporary) { throw "Refusing to overwrite existing temporary evidence file: $temporary" }
try {
    $evidence | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $temporary -Encoding UTF8
    Invoke-RequiredPowerShellVerifier "verify_phase1_source.ps1"
    Invoke-RequiredPowerShellVerifier "verify_phase2_source.ps1"
    Invoke-RequiredPowerShellVerifier "verify_powershell_compat.ps1"
    Invoke-RequiredAstVerifier
    $global:LASTEXITCODE = 0
    & (Join-Path $PSScriptRoot "verify_release_evidence.ps1") -DesktopRoot $DesktopRoot -EvidenceFile $temporary -AllowStagedEvidence
    if ($LASTEXITCODE -ne 0) { throw "Independent release evidence verifier returned a non-zero exit code: $LASTEXITCODE" }
    [IO.File]::Replace($temporary, $EvidenceFile, $null, $true)
}
finally {
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
}
Write-Host "All release evidence checks were independently verified and finalized." -ForegroundColor Green
