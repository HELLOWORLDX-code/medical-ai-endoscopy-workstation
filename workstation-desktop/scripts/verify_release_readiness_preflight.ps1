[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$Python = "",
    [switch]$Refresh
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = [IO.Path]::GetFullPath((Split-Path -Parent $DesktopRoot))
$AcceptanceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance"))
$ReportPath = [IO.Path]::GetFullPath((Join-Path $AcceptanceRoot "release-readiness-current.json"))
$DeliveryRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "release\windows-installer"))

function Assert-NoReparsePoints([string]$Path, [string]$AllowedRoot, [string]$Label) {
    $root = [IO.Path]::GetFullPath($AllowedRoot).TrimEnd('\')
    $resolved = [IO.Path]::GetFullPath($Path)
    $rootPrefix = $root + '\'
    if ($resolved -ne $root -and -not $resolved.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "$Label escaped its approved directory: $resolved"
    }
    $relative = $resolved.Substring($root.Length).TrimStart('\')
    $current = $root
    foreach ($segment in @("") + @($relative -split '[\\/]')) {
        if (-not [string]::IsNullOrWhiteSpace($segment)) { $current = Join-Path $current $segment }
        if (-not (Test-Path -LiteralPath $current)) { break }
        $item = Get-Item -LiteralPath $current -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "$Label must not traverse a symbolic link, junction, or other reparse point: $current"
        }
    }
}

if ($Refresh) {
    $arguments = @(
        "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", (Join-Path $PSScriptRoot "get_release_readiness_preflight.ps1"),
        "-DesktopRoot", $DesktopRoot
    )
    if ($Python) { $arguments += @("-Python", $Python) }
    & powershell.exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "Fresh release readiness preflight did not pass." }
}

if (-not (Test-Path -LiteralPath $ReportPath -PathType Leaf)) {
    throw "Release readiness preflight report is missing."
}
Assert-NoReparsePoints $ReportPath $AcceptanceRoot "Release readiness preflight report"
$report = Get-Content -LiteralPath $ReportPath -Encoding UTF8 -Raw | ConvertFrom-Json
if ([int]$report.schema_version -ne 2) { throw "Release readiness preflight schema is not supported." }
if ([bool]$report.is_release_approval) { throw "A preflight report must never claim to be release approval." }
if ([string]$report.status -ne "ready" -or [int]$report.blocker_count -ne 0 -or @($report.blockers).Count -ne 0) {
    throw "Release readiness preflight is not ready."
}
try {
    $generatedAt = [DateTimeOffset]::Parse([string]$report.generated_at)
    $validUntil = [DateTimeOffset]::Parse([string]$report.valid_until)
}
catch {
    throw "Release readiness preflight timestamps are invalid."
}
if ($generatedAt -gt [DateTimeOffset]::Now.AddMinutes(5)) { throw "Release readiness preflight was generated in the future." }
if ($validUntil -le $generatedAt -or $validUntil -gt $generatedAt.AddMinutes(15).AddSeconds(5)) { throw "Release readiness validity window is invalid." }
if ([DateTimeOffset]::Now -gt $validUntil) { throw "Release readiness preflight has expired." }

$bindings = @($report.input_bindings)
if ($bindings.Count -eq 0 -or [int]$report.input_binding_count -ne $bindings.Count) {
    throw "Release readiness preflight has no complete input binding set."
}
$bindingPaths = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
foreach ($binding in $bindings) {
    $relativePath = [string]$binding.path
    if ([string]::IsNullOrWhiteSpace($relativePath) -or [IO.Path]::IsPathRooted($relativePath)) {
        throw "Release readiness input binding must use a relative workspace path."
    }
    $resolved = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot ($relativePath -replace '/', '\')))
    $workspaceBoundary = $WorkspaceRoot.TrimEnd('\') + '\'
    if (-not $resolved.StartsWith($workspaceBoundary, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Release readiness input binding escaped the workspace: $relativePath"
    }
    if (-not $bindingPaths.Add($resolved)) { throw "Release readiness input binding is duplicated: $relativePath" }
    if (-not (Test-Path -LiteralPath $resolved -PathType Leaf)) { throw "Release readiness input is missing: $relativePath" }
    Assert-NoReparsePoints $resolved $WorkspaceRoot "Release readiness bound input"
    $item = Get-Item -LiteralPath $resolved
    if ($item.Length -ne [long]$binding.bytes -or
        [string]$binding.sha256 -notmatch '^[0-9A-Fa-f]{64}$' -or
        (Get-FileHash -LiteralPath $resolved -Algorithm SHA256).Hash -ne [string]$binding.sha256) {
        throw "Release readiness input changed after preflight: $relativePath"
    }
}

$checkById = @{}
foreach ($check in @($report.checks)) {
    $id = [string]$check.id
    if ([string]::IsNullOrWhiteSpace($id) -or $checkById.ContainsKey($id)) { throw "Release readiness check IDs are invalid or duplicated." }
    $checkById[$id] = $check
    if ([string]$check.status -ne "passed") { throw "Release readiness check is not passed: $id" }
}
foreach ($requiredId in @(
    "clinical_gate",
    "dependency_approval",
    "clean_build_host",
    "dedicated_delivery",
    "release_candidate",
    "candidate_freshness",
    "clean_windows_evidence"
)) {
    if (-not $checkById.ContainsKey($requiredId)) { throw "Required release readiness check is missing: $requiredId" }
}

$contaminantPath = "C:\ProgramData\Synaptics\Synaptics.exe"
if ([bool]$checkById.clean_build_host.details.present -or (Test-Path -LiteralPath $contaminantPath -PathType Leaf)) {
    throw "Build-host contamination state changed or remains unsafe."
}

if (-not (Test-Path -LiteralPath $DeliveryRoot -PathType Container)) { throw "Dedicated delivery directory is missing." }
Assert-NoReparsePoints $DeliveryRoot $DesktopRoot "Dedicated delivery directory"
$actualInstallers = @(Get-ChildItem -LiteralPath $DeliveryRoot -File | Where-Object { $_.Extension -in @(".exe", ".msi") })
$expectedInstallers = @($checkById.dedicated_delivery.details.installers)
if ($actualInstallers.Count -ne 1 -or $expectedInstallers.Count -ne 1) {
    throw "Dedicated delivery directory membership changed after preflight."
}
$expectedInstaller = $expectedInstallers[0]
$actualInstaller = $actualInstallers[0]
Assert-NoReparsePoints $actualInstaller.FullName $DeliveryRoot "Delivered installer"
if ($actualInstaller.Name -ne [string]$expectedInstaller.name -or
    $actualInstaller.Length -ne [long]$expectedInstaller.bytes -or
    (Get-FileHash -LiteralPath $actualInstaller.FullName -Algorithm SHA256).Hash -ne [string]$expectedInstaller.sha256) {
    throw "Delivered installer changed after preflight."
}

$dependencyParameters = @{ DesktopRoot = $DesktopRoot }
if ($Python) { $dependencyParameters.Python = $Python }
& (Join-Path $PSScriptRoot "verify_dependency_lock_approval.ps1") @dependencyParameters
& (Join-Path $PSScriptRoot "test_release_candidate_freshness.ps1") `
    -DesktopRoot $DesktopRoot `
    -CandidateManifest (Join-Path $AcceptanceRoot "release-candidate.json") `
    -DeliveryRoot $DeliveryRoot `
    -CriticalOnly
& (Join-Path $PSScriptRoot "verify_release_evidence.ps1") -DesktopRoot $DesktopRoot

Write-Host "Release readiness preflight verification passed." -ForegroundColor Green

