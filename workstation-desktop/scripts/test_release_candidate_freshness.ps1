[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$CandidateManifest = "",
    [string]$OutputFile = "",
    [switch]$CriticalOnly,
    [switch]$AllowExternalManifestForTesting,
    [string]$DeliveryRoot = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = [IO.Path]::GetFullPath((Split-Path -Parent $DesktopRoot))
if (-not $CandidateManifest) { $CandidateManifest = Join-Path $DesktopRoot "acceptance\release-candidate.json" }
$CandidateManifest = [IO.Path]::GetFullPath($CandidateManifest)
$OfficialManifest = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\release-candidate.json"))
if (-not $CandidateManifest.Equals($OfficialManifest, [StringComparison]::OrdinalIgnoreCase) -and -not $AllowExternalManifestForTesting) {
    throw "Release candidate freshness verification only accepts the official workspace manifest."
}
if (-not $DeliveryRoot) { $DeliveryRoot = Join-Path $DesktopRoot "release\windows-installer" }
if (-not (Test-Path -LiteralPath $CandidateManifest -PathType Leaf)) { throw "Release candidate manifest is missing: $CandidateManifest" }

function Resolve-WorkspacePath([string]$RelativePath) {
    if ([IO.Path]::IsPathRooted($RelativePath)) { throw "Candidate contains an absolute source path: $RelativePath" }
    $resolved = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot ($RelativePath -replace '/', '\')))
    $prefix = $WorkspaceRoot.TrimEnd('\') + '\'
    if (-not $resolved.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { throw "Candidate source path escaped the workspace: $RelativePath" }
    return $resolved
}

function Get-TreeRecord([string]$Directory) {
    foreach ($entry in @(Get-ChildItem -LiteralPath $Directory -Force -Recurse)) {
        if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "Candidate source tree contains a symbolic link, junction, or other reparse point: $($entry.FullName)" }
    }
    $files = @(Get-ChildItem -LiteralPath $Directory -File -Recurse -Force |
        Where-Object { $_.Extension -ne ".pyc" -and $_.FullName -notmatch '[\\/](?:__pycache__|\.pytest_cache)[\\/]' } |
        Sort-Object FullName)
    $records = @()
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($WorkspaceRoot.Length).TrimStart('\').Replace('\', '/')
        $records += ,("{0}|{1}|{2}" -f $relative, (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash, $file.Length)
    }
    $canonical = $records -join "`n"
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $hash = ([BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($canonical)))).Replace("-", "") }
    finally { $hasher.Dispose() }
    return @{ file_count = $files.Count; tree_sha256 = $hash }
}

$candidate = Get-Content -LiteralPath $CandidateManifest -Encoding UTF8 -Raw | ConvertFrom-Json
& (Join-Path $PSScriptRoot "verify_unique_release_candidate.ps1") -ManifestPath $CandidateManifest -WorkspaceRoot $WorkspaceRoot -DeliveryRoot $DeliveryRoot -AllowExternalManifestForTesting:$AllowExternalManifestForTesting
if ($LASTEXITCODE -ne 0) { throw "Unique release candidate verification failed." }
if (-not $candidate.source) { throw "Release candidate has no source binding." }
$criticalTrees = @("backend_source_tree", "frontend_source_tree", "tauri_launcher_source_tree", "packaging_scripts_tree")
$mismatches = @()
$checked = @()
foreach ($property in @($candidate.source.PSObject.Properties)) {
    $name = [string]$property.Name
    $record = $property.Value
    $recordProperties = @($record.PSObject.Properties.Name)
    if ($recordProperties -contains "sha256") {
        $path = Resolve-WorkspacePath ([string]$record.path)
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { $mismatches += "$name is missing: $($record.path)"; continue }
        $actual = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
        $checked += $name
        if ($actual -ne [string]$record.sha256 -or (Get-Item -LiteralPath $path -Force).Length -ne [long]$record.bytes) { $mismatches += "$name content identity changed: $($record.path)" }
        continue
    }
    if ($recordProperties -contains "tree_sha256") {
        if ($CriticalOnly -and $criticalTrees -notcontains $name) { continue }
        $path = Resolve-WorkspacePath ([string]$record.path)
        if (-not (Test-Path -LiteralPath $path -PathType Container)) { $mismatches += "$name directory is missing: $($record.path)"; continue }
        $actual = Get-TreeRecord $path
        $checked += $name
        if ([int64]$actual.file_count -ne [int64]$record.file_count -or [string]$actual.tree_sha256 -ne [string]$record.tree_sha256) { $mismatches += "$name tree changed: $($record.path)" }
    }
}

$result = [ordered]@{
    schema_version = 1
    checked_at = [DateTimeOffset]::Now.ToString("o")
    candidate = [IO.Path]::GetFullPath($CandidateManifest)
    build_id = [string]$candidate.build_id
    release_channel = [string]$candidate.release_channel
    scope = if ($CriticalOnly) { "critical" } else { "full" }
    status = if ($mismatches.Count -eq 0) { "passed" } else { "failed" }
    checked_records = $checked
    mismatches = $mismatches
}
if ($OutputFile) {
    $parent = Split-Path -Parent ([IO.Path]::GetFullPath($OutputFile))
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent | Out-Null }
    $result | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $OutputFile -Encoding UTF8
}
if ($mismatches.Count -gt 0) { throw "Release candidate is stale and must not be accepted or distributed:`n - $($mismatches -join "`n - ")" }
Write-Host "Release candidate source binding is current ($($result.scope)): $($candidate.build_id)" -ForegroundColor Green
