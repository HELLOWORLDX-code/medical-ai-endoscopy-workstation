[CmdletBinding()]
param(
    [string]$ManifestPath = "",
    [string]$WorkspaceRoot = "",
    [string]$DeliveryRoot = "",
    [switch]$AllowExternalManifestForTesting
)

$ErrorActionPreference = "Stop"
if (-not $WorkspaceRoot) { $WorkspaceRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
$WorkspaceRoot = [IO.Path]::GetFullPath($WorkspaceRoot).TrimEnd('\')
$OfficialDeliveryRoot = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot "workstation-desktop\release\windows-installer")).TrimEnd('\')
if (-not $DeliveryRoot) { $DeliveryRoot = $OfficialDeliveryRoot }
$DeliveryRoot = [IO.Path]::GetFullPath($DeliveryRoot).TrimEnd('\')
$OfficialManifestPath = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot "workstation-desktop\acceptance\release-candidate.json"))
if (-not $ManifestPath) { $ManifestPath = $OfficialManifestPath }
$ManifestPath = [IO.Path]::GetFullPath($ManifestPath)
$isOfficialManifest = $ManifestPath.Equals($OfficialManifestPath, [StringComparison]::OrdinalIgnoreCase)
if (-not $isOfficialManifest -and -not $AllowExternalManifestForTesting) {
    throw "Unique release verification only accepts the official workspace manifest: $OfficialManifestPath"
}
if ($isOfficialManifest -and -not $DeliveryRoot.Equals($OfficialDeliveryRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Official release verification requires the dedicated installer delivery directory: $OfficialDeliveryRoot"
}

function Assert-Sha256([string]$Value, [string]$Label) {
    if ($Value -notmatch '^[0-9A-Fa-f]{64}$') { throw "$Label must contain an exact SHA-256 value." }
}

function Assert-NoReparseAbsolutePath([string]$Path, [string]$Label) {
    $resolved = [IO.Path]::GetFullPath($Path)
    $volumeRoot = [IO.Path]::GetPathRoot($resolved)
    $current = $volumeRoot
    foreach ($segment in ($resolved.Substring($volumeRoot.Length) -split '[\\/]')) {
        if ([string]::IsNullOrWhiteSpace($segment)) { continue }
        $current = Join-Path $current $segment
        if (-not (Test-Path -LiteralPath $current)) { throw "$Label is missing: $current" }
        $item = Get-Item -LiteralPath $current -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "$Label must not use a symbolic link, junction, or other reparse point: $current" }
    }
}

function Assert-NoReparseTraversal([string]$Path, [string]$Root, [string]$Label) {
    $rootPath = [IO.Path]::GetFullPath($Root).TrimEnd('\')
    $resolved = [IO.Path]::GetFullPath($Path)
    if ($resolved -ne $rootPath -and -not $resolved.StartsWith($rootPath + '\', [StringComparison]::OrdinalIgnoreCase)) { throw "$Label escaped its approved root." }
    Assert-NoReparseAbsolutePath $rootPath "$Label root"
    $current = $rootPath
    foreach ($segment in ($resolved.Substring($rootPath.Length).TrimStart('\') -split '[\\/]')) {
        if ([string]::IsNullOrWhiteSpace($segment)) { continue }
        $current = Join-Path $current $segment
        $item = Get-Item -LiteralPath $current -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "$Label must not traverse a symbolic link or junction: $current" }
    }
}

function Resolve-BoundedPath([string]$RelativePath, [string]$Label) {
    if ([string]::IsNullOrWhiteSpace($RelativePath) -or [IO.Path]::IsPathRooted($RelativePath)) { throw "$Label must use a relative workspace path." }
    $path = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot ($RelativePath -replace '/', '\')))
    if (-not $path.StartsWith($WorkspaceRoot + '\', [StringComparison]::OrdinalIgnoreCase)) { throw "$Label escaped the workspace." }
    return $path
}

function Assert-FileRecord([object]$Record, [string]$Label) {
    if ($null -eq $Record) { throw "$Label binding is missing." }
    Assert-Sha256 ([string]$Record.sha256) "$Label hash"
    $path = Resolve-BoundedPath ([string]$Record.path) $Label
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "$Label is missing: $path" }
    Assert-NoReparseTraversal $path $WorkspaceRoot $Label
    $item = Get-Item -LiteralPath $path -Force
    if ($item.Length -ne [long]$Record.bytes) { throw "$Label byte count does not match the manifest." }
    $actual = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
    if ($actual -ne [string]$Record.sha256) { throw "$Label hash does not match the manifest." }
    return $path
}

function Get-ActualTreeFiles([string]$Root, [string]$Label) {
    foreach ($entry in @(Get-ChildItem -LiteralPath $Root -Force -Recurse)) {
        if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "$Label tree contains a symbolic link, junction, or other reparse point: $($entry.FullName)" }
    }
    return @(Get-ChildItem -LiteralPath $Root -File -Recurse -Force |
        Where-Object { $_.Extension -ne '.pyc' -and $_.FullName -notmatch '[\\/](?:__pycache__|\.pytest_cache)[\\/]' } |
        Sort-Object FullName)
}

function Assert-TreeRecord([object]$Record, [string]$Label, [switch]$RequireFileList) {
    if ($null -eq $Record) { throw "$Label binding is missing." }
    Assert-Sha256 ([string]$Record.tree_sha256) "$Label tree hash"
    $root = Resolve-BoundedPath ([string]$Record.path) $Label
    if (-not (Test-Path -LiteralPath $root -PathType Container)) { throw "$Label is missing: $root" }
    Assert-NoReparseTraversal $root $WorkspaceRoot $Label
    $files = @(Get-ActualTreeFiles $root $Label)
    if ($RequireFileList) {
        $manifestFiles = @($Record.files)
        if ($manifestFiles.Count -ne [int]$Record.file_count) { throw "$Label manifest file list is incomplete." }
        $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::Ordinal)
        foreach ($fileRecord in $manifestFiles) {
            $filePath = Assert-FileRecord $fileRecord "$Label file"
            if ($filePath -ne $root -and -not $filePath.StartsWith($root.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { throw "$Label manifest lists a file outside its tree: $filePath" }
            if (-not $seen.Add([string]$fileRecord.path)) { throw "$Label manifest contains a duplicate file path: $($fileRecord.path)" }
        }
        $actualPaths = @($files | ForEach-Object { $_.FullName.Substring($WorkspaceRoot.Length).TrimStart('\').Replace('\', '/') })
        $manifestPaths = @($manifestFiles | ForEach-Object { [string]$_.path } | Sort-Object)
        if (($actualPaths -join "`n") -cne ($manifestPaths -join "`n")) { throw "$Label manifest file list does not exactly match the tree." }
    }
    $canonical = ($files | ForEach-Object {
        $relative = $_.FullName.Substring($WorkspaceRoot.Length).TrimStart('\').Replace('\', '/')
        "{0}|{1}|{2}" -f $relative, (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash, $_.Length
    }) -join "`n"
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $actual = ([BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($canonical)))).Replace('-', '') }
    finally { $hasher.Dispose() }
    if ($files.Count -ne [int]$Record.file_count -or $actual -ne [string]$Record.tree_sha256) { throw "$Label tree does not match the manifest." }
    return $root
}

if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) { throw "Release candidate manifest is missing: $ManifestPath" }
Assert-NoReparseAbsolutePath $ManifestPath "Release candidate manifest"
$manifest = Get-Content -LiteralPath $ManifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
if (-not $isOfficialManifest -and [string]$manifest.release_channel -eq 'production') { throw "Production verification rejects every external manifest, including explicit test-mode inputs." }
if ([int]$manifest.schema_version -ne 2) { throw "Unique release verification requires release candidate schema_version 2." }
if ([string]::IsNullOrWhiteSpace([string]$manifest.build_id)) { throw "Release candidate build_id is missing." }

$bindings = $manifest.release_bindings
Assert-TreeRecord $bindings.frontend_source "frontend source" | Out-Null
$fileBindings = @(
    [pscustomobject]@{ Record = $bindings.artifacts.desktop_executable; Label = 'desktop executable' }
    [pscustomobject]@{ Record = $bindings.artifacts.nsis_installer; Label = 'NSIS installer' }
    [pscustomobject]@{ Record = $bindings.artifacts.msi_installer; Label = 'MSI installer' }
    [pscustomobject]@{ Record = $bindings.artifacts.embedded_backend; Label = 'embedded backend' }
    [pscustomobject]@{ Record = $bindings.models.primary; Label = 'primary model' }
    [pscustomobject]@{ Record = $bindings.models.polyp_specialist; Label = 'polyp specialist model' }
    [pscustomobject]@{ Record = $bindings.models.obstruction; Label = 'obstruction model' }
    [pscustomobject]@{ Record = $bindings.rules_and_thresholds.clinical_rules; Label = 'clinical rules' }
    [pscustomobject]@{ Record = $bindings.rules_and_thresholds.medical_rules; Label = 'medical rules' }
    [pscustomobject]@{ Record = $bindings.rules_and_thresholds.threshold_config; Label = 'threshold configuration' }
)
foreach ($entry in $fileBindings) { Assert-FileRecord $entry.Record $entry.Label | Out-Null }

$backendRoot = Assert-TreeRecord $manifest.source.backend_tree "complete packaged backend" -RequireFileList
$embeddedBackendPath = Resolve-BoundedPath ([string]$bindings.artifacts.embedded_backend.path) "embedded backend"
if (-not $embeddedBackendPath.StartsWith($backendRoot.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { throw "Embedded backend is not inside the manifest-bound backend tree." }

$preservedSourceMap = [ordered]@{
    primary_model = 'primary_model'
    polyp_specialist_model = 'polyp_specialist_model'
    obstruction_model = 'obstruction_model'
    medical_rules = 'legacy_medical_rules'
    endoscopy_rules = 'clinical_rules'
    threshold_config = 'legacy_threshold_config'
    v24_runtime = 'v24_runtime'
    ocr_manifest = 'ocr_manifest'
}
$preservedProperties = @($manifest.packaged_preserved_resources.PSObject.Properties)
if ($preservedProperties.Count -ne $preservedSourceMap.Count) { throw "packaged_preserved_resources must contain exactly the reviewed preserved-resource set." }
foreach ($name in $preservedSourceMap.Keys) {
    $recordProperty = $manifest.packaged_preserved_resources.PSObject.Properties[$name]
    if ($null -eq $recordProperty) { throw "Packaged preserved resource binding is missing: $name" }
    $record = $recordProperty.Value
    $packagedPath = Assert-FileRecord $record "packaged preserved resource $name"
    if (-not $packagedPath.StartsWith($backendRoot.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { throw "Packaged preserved resource is outside backend_tree: $name" }
    $sourceRecord = $manifest.source.($preservedSourceMap[$name])
    if ($null -eq $sourceRecord) { throw "Reviewed source binding is missing for packaged preserved resource: $name" }
    $explicitSource = [pscustomobject]@{ path = [string]$record.source_path; sha256 = [string]$record.source_sha256; bytes = [long]$record.source_bytes }
    Assert-FileRecord $explicitSource "reviewed source for packaged preserved resource $name" | Out-Null
    if ([string]$explicitSource.path -ne [string]$sourceRecord.path -or [string]$explicitSource.sha256 -ne [string]$sourceRecord.sha256 -or [long]$explicitSource.bytes -ne [long]$sourceRecord.bytes) { throw "Packaged preserved resource source binding differs from manifest.source: $name" }
    if ([string]$record.sha256 -ne [string]$record.source_sha256 -or [long]$record.bytes -ne [long]$record.source_bytes) { throw "Packaged preserved resource differs from its reviewed source: $name" }
}

foreach ($pair in @(
    @($bindings.models.primary, $manifest.packaged_preserved_resources.primary_model, 'primary model'),
    @($bindings.models.polyp_specialist, $manifest.packaged_preserved_resources.polyp_specialist_model, 'polyp specialist model'),
    @($bindings.models.obstruction, $manifest.packaged_preserved_resources.obstruction_model, 'obstruction model'),
    @($bindings.rules_and_thresholds.clinical_rules, $manifest.packaged_preserved_resources.endoscopy_rules, 'endoscopy rules'),
    @($bindings.rules_and_thresholds.medical_rules, $manifest.packaged_preserved_resources.medical_rules, 'medical rules'),
    @($bindings.rules_and_thresholds.threshold_config, $manifest.packaged_preserved_resources.threshold_config, 'threshold configuration')
)) {
    if ([string]$pair[0].path -ne [string]$pair[1].source_path -or [string]$pair[0].sha256 -ne [string]$pair[1].source_sha256 -or [long]$pair[0].bytes -ne [long]$pair[1].source_bytes) { throw "Release binding is not explicitly tied to the packaged $($pair[2])." }
}

$nsisHash = [string]$bindings.artifacts.nsis_installer.sha256
$expectedBuildId = "{0}-{1}" -f $manifest.version, $nsisHash.Substring(0, 12).ToLowerInvariant()
if ([string]$manifest.build_id -ne $expectedBuildId) { throw "build_id is not derived from the version and NSIS hash: $expectedBuildId" }

$delivery = $manifest.root_delivery
if ($null -eq $delivery) { throw "root_delivery binding is missing." }
if ([IO.Path]::GetFileName([string]$delivery.file_name) -ne [string]$delivery.file_name -or [IO.Path]::GetExtension([string]$delivery.file_name).ToLowerInvariant() -ne '.exe') { throw "root_delivery.file_name must be one safe NSIS .exe file name." }
Assert-Sha256 ([string]$delivery.sha256) "root delivery hash"
if ([string]$delivery.sha256 -ne $nsisHash -or [long]$delivery.bytes -ne [long]$bindings.artifacts.nsis_installer.bytes -or [string]$delivery.source_path -ne [string]$bindings.artifacts.nsis_installer.path) { throw "root_delivery must identify the manifest-bound NSIS installer." }

if (-not (Test-Path -LiteralPath $DeliveryRoot -PathType Container)) { throw "Delivery root is missing: $DeliveryRoot" }
Assert-NoReparseAbsolutePath $DeliveryRoot "delivery root"
foreach ($entry in @(Get-ChildItem -LiteralPath $DeliveryRoot -Force -Recurse)) {
    if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "Delivery directory contains a symbolic link, junction, or other reparse point: $($entry.FullName)" }
}
$packages = @(Get-ChildItem -LiteralPath $DeliveryRoot -File -Recurse -Force | Where-Object { $_.Extension.ToLowerInvariant() -in @('.exe', '.msi') })
if ($packages.Count -ne 1) { throw "Delivery directory must recursively contain exactly one manifest-designated installer; found $($packages.Count)." }
$package = $packages[0]
Assert-NoReparseTraversal $package.FullName $DeliveryRoot "root delivery package"
if ((Split-Path -Parent $package.FullName) -ne $DeliveryRoot -or $package.Name -cne [string]$delivery.file_name) { throw "Root delivery package is not the manifest-designated top-level file: $($package.FullName)" }
if ($package.Length -ne [long]$delivery.bytes -or (Get-FileHash -LiteralPath $package.FullName -Algorithm SHA256).Hash -ne [string]$delivery.sha256) { throw "Root delivery package hash or byte count does not match the manifest." }

Write-Host "Unique release candidate verified: $($manifest.build_id)" -ForegroundColor Green
Write-Host "Root delivery: $($package.FullName)" -ForegroundColor Green
