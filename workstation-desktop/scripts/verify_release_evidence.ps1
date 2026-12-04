[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$EvidenceFile = "",
    [string]$ScreenshotRoot = "",
    [string]$BundleRoot = "",
    [switch]$AllowStagedEvidence
)

$ErrorActionPreference = "Stop"
$OfficialDesktopRoot = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
if (-not $DesktopRoot) { $DesktopRoot = $OfficialDesktopRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
if ($DesktopRoot -ne $OfficialDesktopRoot) { throw "Release evidence must be verified from the official workstation desktop root." }
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
if (-not $EvidenceFile) { $EvidenceFile = Join-Path $DesktopRoot "acceptance\evidence.json" }
if (-not $ScreenshotRoot) { $ScreenshotRoot = Join-Path $DesktopRoot "acceptance\screenshots" }
if (-not $BundleRoot) { $BundleRoot = Join-Path $DesktopRoot "src-tauri\target\release\bundle" }
$EvidenceRoot = Join-Path $DesktopRoot "acceptance\evidence"

foreach ($required in @((Join-Path $DesktopRoot "package-lock.json"), (Join-Path $DesktopRoot "src-tauri\Cargo.lock"), $EvidenceFile)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "Release evidence is incomplete: missing $required" }
}
if (-not (Test-Path -LiteralPath $EvidenceRoot -PathType Container)) { throw "The dedicated release evidence directory is missing: $EvidenceRoot" }
$AcceptanceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance")).TrimEnd('\')
$EvidenceFile = [IO.Path]::GetFullPath($EvidenceFile)
$OfficialEvidenceFile = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\evidence.json"))
$StagedEvidenceFile = $OfficialEvidenceFile + ".tmp"
$OfficialScreenshotRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\screenshots"))
$ScreenshotRoot = [IO.Path]::GetFullPath($ScreenshotRoot)
$OfficialBundleRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "src-tauri\target\release\bundle"))
$BundleRoot = [IO.Path]::GetFullPath($BundleRoot)
if ($EvidenceFile -ne $OfficialEvidenceFile -and (-not $AllowStagedEvidence -or $EvidenceFile -ne $StagedEvidenceFile)) {
    throw "Release evidence verification only accepts the official evidence.json record or the finalizer's exact staged sibling."
}
if ($ScreenshotRoot -ne $OfficialScreenshotRoot) { throw "Release UI screenshots must be read only from the official acceptance screenshots directory." }
if ($BundleRoot -ne $OfficialBundleRoot) { throw "Release installer artifacts must be read only from the official bundle directory." }
$AcceptancePrefix = $AcceptanceRoot + '\'
if (-not $EvidenceFile.StartsWith($AcceptancePrefix, [StringComparison]::OrdinalIgnoreCase)) { throw "Release evidence record escaped the workstation acceptance directory: $EvidenceFile" }
$EvidenceRecordRelative = $EvidenceFile.Substring($AcceptanceRoot.Length).TrimStart('\')
$EvidenceRecordPath = $AcceptanceRoot
foreach ($candidate in @($AcceptanceRoot)) {
    $item = Get-Item -LiteralPath $candidate -Force
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "Release evidence record must not use a symbolic link, junction, or other reparse point: $candidate" }
}
foreach ($segment in ($EvidenceRecordRelative -split '[\\/]')) {
    if ([string]::IsNullOrWhiteSpace($segment)) { continue }
    $EvidenceRecordPath = Join-Path $EvidenceRecordPath $segment
    $item = Get-Item -LiteralPath $EvidenceRecordPath -Force
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "Release evidence record must not traverse a symbolic link, junction, or other reparse point: $EvidenceRecordPath" }
}

function Assert-Sha256([string]$Value, [string]$Label) {
    if ($Value -notmatch "^[0-9A-Fa-f]{64}$") { throw "$Label must be an exact SHA-256 value." }
}

function Assert-NoReparsePoints([string]$Path, [string]$AllowedRoot, [string]$Label) {
    $root = [IO.Path]::GetFullPath($AllowedRoot).TrimEnd('\')
    $resolved = [IO.Path]::GetFullPath($Path)
    $rootPrefix = $root + '\'
    if ($resolved -ne $root -and -not $resolved.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) { throw "$Label escaped its approved directory: $resolved" }
    foreach ($candidate in @($root, $resolved)) {
        $item = Get-Item -LiteralPath $candidate -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "$Label must not use a symbolic link, junction, or other reparse point: $candidate" }
    }
    $relative = $resolved.Substring($root.Length).TrimStart('\')
    $current = $root
    foreach ($segment in ($relative -split '[\\/]')) {
        if ([string]::IsNullOrWhiteSpace($segment)) { continue }
        $current = Join-Path $current $segment
        $item = Get-Item -LiteralPath $current -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "$Label must not traverse a symbolic link, junction, or other reparse point: $current" }
    }
}

Assert-NoReparsePoints $AcceptanceRoot $DesktopRoot "Acceptance directory"
Assert-NoReparsePoints $EvidenceRoot $DesktopRoot "Dedicated evidence directory"
Assert-NoReparsePoints $EvidenceFile $DesktopRoot "Release evidence record"
Assert-NoReparsePoints $ScreenshotRoot $DesktopRoot "Official screenshot directory"
Assert-NoReparsePoints $BundleRoot $DesktopRoot "Official installer bundle directory"

$evidence = Get-Content -LiteralPath $EvidenceFile -Encoding UTF8 -Raw | ConvertFrom-Json
foreach ($field in @("machine", "windows_version", "windows_install_date", "tested_at", "tester")) {
    $value = [string]$evidence.$field
    if ([string]::IsNullOrWhiteSpace($value) -or $value -match "^(clean-|Windows 10/11|YYYY-|tester name)") { throw "Release evidence field is still a placeholder: $field" }
}
$config = Get-Content -LiteralPath (Join-Path $DesktopRoot "src-tauri\tauri.conf.json") -Encoding UTF8 -Raw | ConvertFrom-Json
$release = $evidence.release
if ([string]$release.version -ne [string]$config.version) { throw "Evidence release version does not match tauri.conf.json." }
if ([string]$release.identifier -ne [string]$config.identifier) { throw "Evidence release identifier does not match tauri.conf.json." }
if ([string]$release.architecture -ne "x64") { throw "Only the audited x64 Windows release is accepted by this gate." }

function Resolve-BoundedLeaf([string]$RelativePath, [string]$AllowedRoot, [string]$Label) {
    if ([string]::IsNullOrWhiteSpace($RelativePath) -or [IO.Path]::IsPathRooted($RelativePath)) { throw "$Label must use a relative path." }
    Assert-NoReparsePoints $AllowedRoot $DesktopRoot "$Label approved directory"
    $root = [IO.Path]::GetFullPath($AllowedRoot).TrimEnd('\') + '\'
    $resolved = [IO.Path]::GetFullPath((Join-Path $DesktopRoot $RelativePath))
    if (-not $resolved.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { throw "$Label escaped its approved directory: $resolved" }
    if (-not (Test-Path -LiteralPath $resolved -PathType Leaf)) { throw "$Label does not exist: $resolved" }
    Assert-NoReparsePoints $resolved $AllowedRoot $Label
    return $resolved
}

function Resolve-WorkspaceLeaf([string]$RelativePath, [string]$AllowedRoot, [string]$Label) {
    if ([string]::IsNullOrWhiteSpace($RelativePath) -or [IO.Path]::IsPathRooted($RelativePath)) { throw "$Label must use a relative path." }
    Assert-NoReparsePoints $AllowedRoot $WorkspaceRoot "$Label approved directory"
    $root = [IO.Path]::GetFullPath($AllowedRoot).TrimEnd('\') + '\'
    $resolved = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot $RelativePath))
    if (-not $resolved.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { throw "$Label escaped its approved directory: $resolved" }
    if (-not (Test-Path -LiteralPath $resolved -PathType Leaf)) { throw "$Label does not exist: $resolved" }
    Assert-NoReparsePoints $resolved $AllowedRoot $Label
    return $resolved
}

function Resolve-WorkspaceContainer([string]$RelativePath, [string]$AllowedRoot, [string]$Label) {
    if ([string]::IsNullOrWhiteSpace($RelativePath) -or [IO.Path]::IsPathRooted($RelativePath)) { throw "$Label must use a relative path." }
    Assert-NoReparsePoints $AllowedRoot $WorkspaceRoot "$Label approved directory"
    $root = [IO.Path]::GetFullPath($AllowedRoot).TrimEnd('\') + '\'
    $resolved = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot $RelativePath))
    if (-not $resolved.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { throw "$Label escaped its approved directory: $resolved" }
    if (-not (Test-Path -LiteralPath $resolved -PathType Container)) { throw "$Label does not exist: $resolved" }
    Assert-NoReparsePoints $resolved $AllowedRoot $Label
    return $resolved
}

function Current-TreeRecord([string]$Path) {
    foreach ($entry in @(Get-ChildItem -LiteralPath $Path -Force -Recurse)) {
        if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "Candidate-bound directory must not contain a symbolic link, junction, or other reparse point: $($entry.FullName)" }
    }
    $files = @(Get-ChildItem -LiteralPath $Path -File -Recurse -Force |
        Where-Object { $_.Extension -ne ".pyc" -and $_.FullName -notmatch '[\\/](?:__pycache__|\.pytest_cache)[\\/]' } |
        Sort-Object FullName)
    if ($files.Count -eq 0) { throw "Candidate-bound directory is empty: $Path" }
    $canonical = ($files | ForEach-Object {
        $relative = $_.FullName.Substring($WorkspaceRoot.Length).TrimStart('\').Replace('\', '/')
        "{0}|{1}|{2}" -f $relative, (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash, $_.Length
    }) -join "`n"
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $treeHash = ([BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($canonical)))).Replace("-", "") }
    finally { $hasher.Dispose() }
    return [ordered]@{ file_count = $files.Count; tree_sha256 = $treeHash }
}

function Assert-Artifact([object]$Artifact, [string]$AllowedRoot, [string]$Extension, [string]$Label) {
    $path = Resolve-BoundedLeaf ([string]$Artifact.path) $AllowedRoot $Label
    if ([IO.Path]::GetExtension($path).ToLowerInvariant() -ne $Extension) { throw "$Label has the wrong extension." }
    $expected = [string]$Artifact.sha256
    Assert-Sha256 $expected "$Label hash"
    $actual = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
    if ($actual -ne $expected) { throw "$Label hash does not match the recorded release." }
    return @{ Path = $path; Hash = $actual }
}

$nsisArtifact = Assert-Artifact $release.nsis_installer (Join-Path $BundleRoot "nsis") ".exe" "NSIS installer"
$msiArtifact = Assert-Artifact $release.msi_installer (Join-Path $BundleRoot "msi") ".msi" "MSI installer"
$candidateManifestArtifact = Assert-Artifact $release.candidate_manifest (Join-Path $DesktopRoot "acceptance") ".json" "release candidate manifest"
$OfficialCandidateManifest = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\release-candidate.json"))
if (-not $candidateManifestArtifact.Path.Equals($OfficialCandidateManifest, [StringComparison]::OrdinalIgnoreCase)) { throw "Release evidence must bind the official workspace release-candidate.json manifest." }
$expectedReleaseId = "{0}-{1}" -f $config.version, $nsisArtifact.Hash.Substring(0, 12).ToLowerInvariant()
if ([string]$release.release_id -ne $expectedReleaseId) { throw "release_id must bind the version to the NSIS installer hash: $expectedReleaseId" }
foreach ($artifact in @($nsisArtifact, $msiArtifact)) {
    if ((Get-Item -LiteralPath $artifact.Path).Length -lt 100MB) { throw "Offline Windows installer is unexpectedly small: $($artifact.Path)" }
}
$candidate = Get-Content -LiteralPath $candidateManifestArtifact.Path -Encoding UTF8 -Raw | ConvertFrom-Json
& (Join-Path $PSScriptRoot "test_release_candidate_freshness.ps1") -DesktopRoot $DesktopRoot -CandidateManifest $candidateManifestArtifact.Path
if ($LASTEXITCODE -ne 0) { throw "Release evidence is bound to a stale candidate." }
if ([int]$candidate.schema_version -ne 2 -or [string]$candidate.build_id -ne $expectedReleaseId -or [string]$candidate.identifier -ne [string]$config.identifier -or [string]$candidate.version -ne [string]$config.version) {
    throw "Release candidate manifest identity does not match this acceptance run."
}
if ([string]$candidate.release_channel -ne "production") { throw "Final release evidence requires a production release candidate." }
foreach ($installerName in @("nsis", "msi")) {
    $installerRecord = $candidate.installers.$installerName
    $installerPath = Resolve-WorkspaceLeaf ([string]$installerRecord.path) $WorkspaceRoot "candidate $installerName installer"
    $signature = Get-AuthenticodeSignature -FilePath $installerPath
    if ([string]$signature.Status -ne "Valid" -or $null -eq $signature.SignerCertificate) { throw "Production $installerName installer does not have a currently valid Authenticode signature." }
    if ($null -eq $signature.TimeStamperCertificate) { throw "Production $installerName installer does not have an Authenticode timestamp." }
    if ([string]$installerRecord.signature_status -ne "Valid" -or [string]$installerRecord.signer_subject -ne [string]$signature.SignerCertificate.Subject -or [string]$installerRecord.signer_thumbprint -ne [string]$signature.SignerCertificate.Thumbprint) { throw "Production $installerName signer identity differs from the candidate manifest." }
    if ([string]$installerRecord.timestamp_subject -ne [string]$signature.TimeStamperCertificate.Subject -or [string]$installerRecord.timestamp_thumbprint -ne [string]$signature.TimeStamperCertificate.Thumbprint) { throw "Production $installerName timestamp identity differs from the candidate manifest." }
}
foreach ($property in @($candidate.source.PSObject.Properties)) {
    $record = $property.Value
    if ($null -ne $record.PSObject.Properties["tree_sha256"]) {
        $directory = Resolve-WorkspaceContainer ([string]$record.path) $WorkspaceRoot "candidate source tree $($property.Name)"
        $actualTree = Current-TreeRecord $directory
        if ([string]$record.tree_sha256 -ne [string]$actualTree.tree_sha256 -or [int]$record.file_count -ne [int]$actualTree.file_count) { throw "Candidate source tree changed after manifest creation: $($property.Name)" }
    } else {
        $leaf = Resolve-WorkspaceLeaf ([string]$record.path) $WorkspaceRoot "candidate source file $($property.Name)"
        if ((Get-FileHash -LiteralPath $leaf -Algorithm SHA256).Hash -ne [string]$record.sha256 -or (Get-Item -LiteralPath $leaf).Length -ne [long]$record.bytes) { throw "Candidate source file changed after manifest creation: $($property.Name)" }
    }
}
foreach ($property in @($candidate.packaged_preserved_resources.PSObject.Properties)) {
    $record = $property.Value
    $leaf = Resolve-WorkspaceLeaf ([string]$record.path) (Join-Path $DesktopRoot "src-tauri\resources\backend") "packaged preserved resource $($property.Name)"
    if ((Get-FileHash -LiteralPath $leaf -Algorithm SHA256).Hash -ne [string]$record.sha256 -or (Get-Item -LiteralPath $leaf).Length -ne [long]$record.bytes) { throw "Packaged preserved resource changed after manifest creation: $($property.Name)" }
}
$generatedNsisPath = Resolve-WorkspaceLeaf ([string]$candidate.source.generated_nsis.path) (Join-Path $DesktopRoot "src-tauri\target\release") "candidate installer.nsi"
$transcriptPath = Resolve-BoundedLeaf ([string]$candidate.build_transcript.path) (Join-Path $DesktopRoot "acceptance\build-logs") "candidate build transcript"
if ((Get-FileHash -LiteralPath $transcriptPath -Algorithm SHA256).Hash -ne [string]$candidate.build_transcript.sha256 -or (Get-Item -LiteralPath $transcriptPath).Length -ne [long]$candidate.build_transcript.bytes) { throw "Candidate build transcript hash or size does not match." }
if ([string]::IsNullOrWhiteSpace([string]$candidate.build_session_id) -or $null -eq $candidate.build_environment) { throw "Candidate build-session evidence is missing." }
foreach ($binding in @(
    @($candidate.installers.nsis.sha256, $nsisArtifact.Hash, "NSIS"),
    @($candidate.installers.msi.sha256, $msiArtifact.Hash, "MSI"),
    @($candidate.source.package_lock.sha256, (Get-FileHash -LiteralPath (Join-Path $DesktopRoot "package-lock.json") -Algorithm SHA256).Hash, "package-lock"),
    @($candidate.source.cargo_lock.sha256, (Get-FileHash -LiteralPath (Join-Path $DesktopRoot "src-tauri\Cargo.lock") -Algorithm SHA256).Hash, "Cargo.lock"),
    @($candidate.source.tauri_config.sha256, (Get-FileHash -LiteralPath (Join-Path $DesktopRoot "src-tauri\tauri.conf.json") -Algorithm SHA256).Hash, "tauri.conf.json"),
    @($candidate.source.generated_nsis.sha256, (Get-FileHash -LiteralPath $generatedNsisPath -Algorithm SHA256).Hash, "installer.nsi")
)) {
    Assert-Sha256 ([string]$binding[0]) "$($binding[2]) candidate hash"
    if ([string]$binding[0] -ne [string]$binding[1]) { throw "Release candidate manifest is not bound to current $($binding[2])." }
}

function Assert-EvidenceFile([string]$Path) {
    $extension = [IO.Path]::GetExtension($Path).ToLowerInvariant()
    $header = @(Get-Content -LiteralPath $Path -Encoding Byte -TotalCount 8)
    if ($extension -eq ".png" -and ($header.Count -lt 8 -or $header[0] -ne 137 -or $header[1] -ne 80 -or $header[2] -ne 78 -or $header[3] -ne 71)) { throw "PNG evidence has an invalid signature: $Path" }
    if ($extension -eq ".pdf" -and ($header.Count -lt 5 -or [Text.Encoding]::ASCII.GetString($header[0..4]) -ne "%PDF-")) { throw "PDF evidence has an invalid signature: $Path" }
    if ($extension -eq ".docx" -and ($header.Count -lt 2 -or $header[0] -ne 80 -or $header[1] -ne 75)) { throw "DOCX evidence is not a ZIP-based document: $Path" }
    if ($extension -eq ".json") { try { [void](Get-Content -LiteralPath $Path -Encoding UTF8 -Raw | ConvertFrom-Json) } catch { throw "JSON evidence cannot be parsed: $Path" } }
    if ($extension -eq ".png") {
        Add-Type -AssemblyName System.Drawing
        try {
            $image = [Drawing.Image]::FromFile($Path)
            try { if ($image.Width -lt 100 -or $image.Height -lt 100) { throw "PNG evidence dimensions are implausibly small: $Path" } } finally { $image.Dispose() }
        }
        catch { throw "PNG evidence cannot be decoded: $Path" }
    }
}

$evidenceRequirements = @{
    react_build = @(".log"); tauri_startup = @(".log"); visual_workstation = @(".png", ".png", ".png", ".png"); backend_idle_no_model_load = @(".log")
    image_inference = @(".json", ".png"); ocr_image = @(".json", ".png"); ocr_pdf = @(".json", ".png")
    doctor_review_sqlite = @(".json"); pdf_export = @(".pdf", ".sha256", ".png"); docx_export = @(".docx", ".sha256", ".png")
    video_keyframe_review = @(".json", ".png"); privacy_offline = @(".log"); cloud_ai_optional_service = @(".log"); windows_scaling = @(".png", ".png", ".png", ".png")
    msi_install = @(".log"); nsis_install = @(".log"); nsis_backend_tree = @(".log"); msi_backend_tree = @(".log"); nsis_custom_install_location = @(".log"); offline_webview_install = @(".log")
    desktop_shortcut = @(".log"); no_python_node_rust_required = @(".log"); legacy_pyqt_models_untouched = @(".json")
    uninstall_preserves_data_choice = @(".log"); uninstall_deletes_data_choice = @(".log")
}
$usedEvidence = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
$resolvedEvidenceByCheck = @{}
foreach ($name in $evidenceRequirements.Keys) {
    $check = $evidence.checks.$name
    if ($null -eq $check -or [string]$check.status -ne "passed") { throw "Release acceptance check has not passed: $name" }
    $proofs = @($check.evidence)
    if ($proofs.Count -ne $evidenceRequirements[$name].Count) { throw "Release acceptance check ${name} has an unexpected number of evidence files." }
    $resolvedProofs = @()
    foreach ($proofItem in $proofs) {
        if ($proofItem -is [string]) { throw "Evidence must record both path and SHA-256: $name" }
        $proofPath = Resolve-BoundedLeaf ([string]$proofItem.path) $EvidenceRoot "Evidence for $name"
        if (-not ([IO.Path]::GetFileName($proofPath).StartsWith("$name--", [StringComparison]::OrdinalIgnoreCase))) { throw "Evidence filename is not bound to check ${name}: $proofPath" }
        if (-not $usedEvidence.Add($proofPath)) { throw "One evidence file was reused for multiple acceptance checks: $proofPath" }
        Assert-Sha256 ([string]$proofItem.sha256) "Evidence hash for $name"
        if ((Get-FileHash -LiteralPath $proofPath -Algorithm SHA256).Hash -ne [string]$proofItem.sha256) { throw "Evidence hash mismatch for ${name}: $proofPath" }
        if ((Get-Item -LiteralPath $proofPath).Length -lt 16) { throw "Release acceptance evidence file is unexpectedly small: $proofPath" }
        Assert-EvidenceFile $proofPath
        if ([IO.Path]::GetExtension($proofPath).ToLowerInvariant() -eq ".log") {
            $log = Get-Content -LiteralPath $proofPath -Encoding UTF8 -Raw
            $markers = @("CHECK_ID=$name", "STATUS=PASSED", "RELEASE_ID=$($release.release_id)", "NSIS_SHA256=$($nsisArtifact.Hash)", "COMMAND_EXIT_CODE=0", "OBSERVED_AT=")
            if ($name -eq "no_python_node_rust_required") { $markers += @("PYTHON=NOT_FOUND", "NODE=NOT_FOUND", "RUSTC=NOT_FOUND", "CARGO=NOT_FOUND", "APP_EXIT_CODE=0") }
            if ($name -eq "offline_webview_install") { $markers += @("NETWORK=DISCONNECTED", "WEBVIEW2_BEFORE=NOT_INSTALLED", "INSTALL_EXIT_CODE=0", "APP_EXIT_CODE=0") }
            if ($name -eq "desktop_shortcut") { $markers += @("SHORTCUT_TARGET_EXISTS=true", "SHORTCUT_TARGET_SHA256=") }
            if ($name -in @("msi_install", "nsis_install", "nsis_custom_install_location")) { $markers += @("INSTALL_EXIT_CODE=0", "INSTALLED_IDENTIFIER=$($config.identifier)") }
            if ($name -in @("nsis_backend_tree", "msi_backend_tree")) { $markers += @("BACKEND_TREE_SHA256=$($candidate.source.backend_tree.tree_sha256)", "INSTALLED_FILE_COUNT=") }
            if ($name -eq "nsis_backend_tree") { $markers += "INSTALLER_KIND=nsis" }
            if ($name -eq "msi_backend_tree") { $markers += "INSTALLER_KIND=msi" }
            if ($name -eq "uninstall_preserves_data_choice") { $markers += @("UNINSTALL_EXIT_CODE=0", "APP_DATA_EXISTS_AFTER=true") }
            if ($name -eq "uninstall_deletes_data_choice") { $markers += @("UNINSTALL_EXIT_CODE=0", "APP_DATA_EXISTS_AFTER=false") }
            foreach ($marker in $markers) {
                if (-not $log.Contains($marker)) { throw "Acceptance log for $name is missing binding marker: $marker" }
            }
        }
        $resolvedProofs += $proofPath
    }
    $actualExtensions = @($resolvedProofs | ForEach-Object { [IO.Path]::GetExtension($_).ToLowerInvariant() })
    foreach ($group in @($evidenceRequirements[$name] | Group-Object)) {
        if (@($actualExtensions | Where-Object { $_ -eq $group.Name }).Count -ne $group.Count) { throw "Release acceptance check ${name} requires $($group.Count) $($group.Name) file(s)." }
    }
    $resolvedEvidenceByCheck[$name] = $resolvedProofs
    if ($name -in @("pdf_export", "docx_export")) {
        $document = $resolvedProofs | Where-Object { [IO.Path]::GetExtension($_) -in @(".pdf", ".docx") } | Select-Object -First 1
        $hashFile = $resolvedProofs | Where-Object { [IO.Path]::GetExtension($_) -eq ".sha256" } | Select-Object -First 1
        $recorded = (Get-Content -LiteralPath $hashFile -Encoding UTF8 -Raw).Trim()
        if ($recorded -ne (Get-FileHash -LiteralPath $document -Algorithm SHA256).Hash) { throw "Export hash file does not match $document" }
    }
}

$mandatoryNotice = "AI结果仅供医生复核参考，不作为独立诊断结论。"
function Evidence-JsonPath([string]$CheckId) {
    $matches = @($resolvedEvidenceByCheck[$CheckId] | Where-Object { [IO.Path]::GetExtension($_).ToLowerInvariant() -eq ".json" })
    if ($matches.Count -ne 1) { throw "Acceptance check must bind exactly one JSON evidence file: $CheckId" }
    return $matches[0]
}

function Normalized-SuggestionSignature([object[]]$Suggestions) {
    $normalized = @($Suggestions | ForEach-Object { ([string]$_).ToLowerInvariant() -replace '[\p{P}\p{Z}\s]+', '' } | Where-Object { $_ } | Sort-Object -Unique)
    return $normalized | ConvertTo-Json -Compress
}

function Assert-NoPrivateEvidenceValue([object]$Value, [string]$Location = "evidence") {
    if ($null -eq $Value) { return }
    if ($Value -is [string]) {
        if ($Value -match '(?i)(?:[A-Z]:[\\/]|\\\\[^\\]+\\|/Users/|/home/)') { throw "Acceptance evidence exposed an absolute local path at $Location." }
        return
    }
    if ($Value -is [System.Collections.IDictionary]) {
        foreach ($key in $Value.Keys) {
            if ([string]$key -match '(?i)(?:^|_)(?:token|grant_id|source_path|annotated_image_path)(?:$|_)') { throw "Acceptance evidence exposed a private field at $Location.$key" }
            Assert-NoPrivateEvidenceValue $Value[$key] "$Location.$key"
        }
        return
    }
    if ($Value -is [System.Collections.IEnumerable]) { $index = 0; foreach ($item in $Value) { Assert-NoPrivateEvidenceValue $item "$Location[$index]"; $index += 1 }; return }
    foreach ($property in @($Value.PSObject.Properties)) {
        if ([string]$property.Name -match '(?i)(?:^|_)(?:token|grant_id|source_path|annotated_image_path)(?:$|_)') { throw "Acceptance evidence exposed a private field at $Location.$($property.Name)" }
        Assert-NoPrivateEvidenceValue $property.Value "$Location.$($property.Name)"
    }
}

$imageAcceptance = Get-Content -LiteralPath (Evidence-JsonPath "image_inference") -Encoding UTF8 -Raw | ConvertFrom-Json
if ([string]$imageAcceptance.check_id -ne "image_inference" -or [string]$imageAcceptance.release_id -ne [string]$release.release_id -or [string]$imageAcceptance.status -ne "passed") { throw "Image-inference evidence is not bound to this release." }
$acceptedModelNames = @($imageAcceptance.result.model_versions | ForEach-Object { [string]$_.name })
if ([string]$imageAcceptance.result.notice -ne $mandatoryNotice -or [string]$imageAcceptance.result.status -notin @("completed", "no_clear_finding") -or $acceptedModelNames.Count -ne 3) { throw "Image-inference evidence lacks the exact three-model result or medical notice." }
foreach ($requiredModel in @("current_best", "polyp_specialist_v23", "v15_residue_specialist")) { if ($acceptedModelNames -notcontains $requiredModel) { throw "Image-inference evidence omitted required model: $requiredModel" } }
foreach ($model in @($imageAcceptance.result.model_versions)) { if (-not [bool]$model.ready -or [string]::IsNullOrWhiteSpace([string]$model.version)) { throw "Image-inference evidence contains a model that is not ready or has no version." } }
$ocrImageAcceptance = Get-Content -LiteralPath (Evidence-JsonPath "ocr_image") -Encoding UTF8 -Raw | ConvertFrom-Json
$ocrPdfAcceptance = Get-Content -LiteralPath (Evidence-JsonPath "ocr_pdf") -Encoding UTF8 -Raw | ConvertFrom-Json
foreach ($pair in @(@("ocr_image", $ocrImageAcceptance), @("ocr_pdf", $ocrPdfAcceptance))) {
    $name = [string]$pair[0]
    $record = $pair[1]
    if ([string]$record.check_id -ne $name -or [string]$record.release_id -ne [string]$release.release_id -or [string]$record.status -ne "passed") { throw "OCR evidence is not bound to this release: $name" }
    if ([string]$record.task_id -notmatch '^task_[a-f0-9]{32}$' -or [string]$record.sample.sha256 -notmatch '^[0-9A-Fa-f]{64}$' -or [long]$record.sample.bytes -le 0) { throw "AI/OCR evidence lacks a bound task or sample digest: $name" }
    if ([string]::IsNullOrWhiteSpace([string]$record.expected_rule) -or @($record.result.matched_rules) -notcontains [string]$record.expected_rule) { throw "OCR evidence did not hit its exact expected rule: $name" }
    if ([string]$record.result.notice -ne $mandatoryNotice -or ([string]$record.result.raw_text).Trim().Length -lt 5 -or @($record.result.matched_rules).Count -lt 1 -or @($record.result.suggestions).Count -lt 1) { throw "OCR evidence lacks usable text, a matched rule, a suggestion, or the medical notice: $name" }
}
if ([string]$imageAcceptance.sample.sha256 -notmatch '^[0-9A-Fa-f]{64}$' -or [long]$imageAcceptance.sample.bytes -le 0 -or [string]$imageAcceptance.task_id -notmatch '^task_[a-f0-9]{32}$') { throw "Image-inference evidence lacks a bound task or sample digest." }
$acceptedImageExtensions = @(".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")
if ($acceptedImageExtensions -notcontains [string]$imageAcceptance.sample.extension -or $acceptedImageExtensions -notcontains [string]$ocrImageAcceptance.sample.extension -or [string]$ocrPdfAcceptance.sample.extension -ne ".pdf") { throw "AI/OCR acceptance evidence did not distinguish endoscopy image, report image and PDF inputs." }
if ([string]$ocrImageAcceptance.expected_rule -eq [string]$ocrPdfAcceptance.expected_rule) { throw "OCR acceptance reports must use different expected rules." }
$sampleHashes = @([string]$imageAcceptance.sample.sha256, [string]$ocrImageAcceptance.sample.sha256, [string]$ocrPdfAcceptance.sample.sha256) | Sort-Object -Unique
if ($sampleHashes.Count -ne 3) { throw "AI/OCR acceptance must use three distinct deidentified samples." }
if ((Normalized-SuggestionSignature @($ocrImageAcceptance.result.suggestions)) -eq (Normalized-SuggestionSignature @($ocrPdfAcceptance.result.suggestions))) { throw "Different OCR acceptance reports produced semantically identical suggestion lists." }
foreach ($record in @($imageAcceptance, $ocrImageAcceptance, $ocrPdfAcceptance)) { Assert-NoPrivateEvidenceValue $record }

$legacyComparison = Get-Content -LiteralPath (Join-Path $EvidenceRoot "legacy_pyqt_models_untouched--comparison.json") -Encoding UTF8 -Raw | ConvertFrom-Json
if ([string]$legacyComparison.check_id -ne "legacy_pyqt_models_untouched" -or [string]$legacyComparison.release_id -ne [string]$release.release_id) { throw "Legacy comparison is not bound to this release check." }
$requiredLegacyRoots = @("legacy_pyqt", "model_primary", "model_polyp_specialist", "model_obstruction", "model_backups")
foreach ($rootName in $requiredLegacyRoots) { if (@($legacyComparison.roots.logical_name) -notcontains $rootName) { throw "Legacy comparison omitted required root: $rootName" } }
$requiredStages = @("before_install", "after_install", "after_keep_data_uninstall", "after_delete_data_uninstall")
$baseline = $null
foreach ($stageName in $requiredStages) {
    $stage = @($legacyComparison.stages | Where-Object { $_.name -eq $stageName })
    if ($stage.Count -ne 1) { throw "Legacy comparison must contain exactly one stage: $stageName" }
    if ([string]$stage[0].tree_hash -notmatch "^[0-9A-Fa-f]{64}$" -or [int64]$stage[0].file_count -le 0 -or [int64]$stage[0].total_bytes -le 0) { throw "Legacy comparison stage is incomplete: $stageName" }
    $signature = "{0}|{1}|{2}" -f $stage[0].tree_hash, $stage[0].file_count, $stage[0].total_bytes
    if ($null -eq $baseline) { $baseline = $signature } elseif ($signature -ne $baseline) { throw "Legacy PyQt/model tree changed at stage: $stageName" }
}

Add-Type -AssemblyName System.Drawing
Assert-NoReparsePoints $ScreenshotRoot $AcceptanceRoot "UI screenshot directory"
foreach ($resolution in @("1366x768", "1920x1080", "2560x1440")) {
    $screenshot = Join-Path $ScreenshotRoot ($resolution + ".png")
    Assert-NoReparsePoints $screenshot $AcceptanceRoot "UI screenshot file"
    if (-not (Test-Path -LiteralPath $screenshot -PathType Leaf) -or (Get-Item -LiteralPath $screenshot).Length -lt 10240) { throw "Required UI screenshot is missing or unexpectedly small: $screenshot" }
    $parts = $resolution.Split("x"); $bitmap = [Drawing.Image]::FromFile($screenshot)
    try { if ($bitmap.Width -ne [int]$parts[0] -or $bitmap.Height -ne [int]$parts[1]) { throw "Required UI screenshot has the wrong pixel dimensions: $screenshot" } } finally { $bitmap.Dispose() }
}

$global:LASTEXITCODE = 0
& (Join-Path $DesktopRoot "scripts\verify_windows_installer_contract.ps1") -RequireGeneratedNsis
if ($LASTEXITCODE -ne 0) { throw "Windows installer contract verifier returned a non-zero exit code: $LASTEXITCODE" }
Write-Host "Release evidence gate passed for $($release.release_id). This confirms recorded evidence, not medical efficacy." -ForegroundColor Green
