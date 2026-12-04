[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$BootstrapPython = "python",
    [ValidateSet("internal", "production")][string]$ReleaseChannel = "internal",
    [string]$SignToolPath = "",
    [string]$SigningCertificateThumbprint = "",
    [string]$TimestampServer = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
$approvalPath = Join-Path $DesktopRoot "acceptance\lock-approval.json"
$packageLock = Join-Path $DesktopRoot "package-lock.json"
$cargoLock = Join-Path $DesktopRoot "src-tauri\Cargo.lock"
$requirements = Join-Path $WorkspaceRoot "backend_api\requirements-windows-build.txt"
$wheelhouseRoot = Join-Path $DesktopRoot "acceptance\dependency-wheelhouse"
$wheelhouseManifest = Join-Path $DesktopRoot "acceptance\python-wheelhouse-manifest.json"
$backendBundle = Join-Path $DesktopRoot "src-tauri\resources\backend\medical-ai-local-backend"
$generatedNsisArchive = Join-Path $DesktopRoot "acceptance\generated-installer.nsi"
$buildRoot = Join-Path $DesktopRoot ".build\isolated-release"
$deliveryParent = Join-Path $DesktopRoot "release"
$DeliveryRoot = Join-Path $deliveryParent "windows-installer"
$venvRoot = Join-Path $buildRoot "python310"
$venvPython = Join-Path $venvRoot "Scripts\python.exe"
$logRoot = Join-Path $DesktopRoot "acceptance\build-logs"
New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
$transcriptPath = Join-Path $logRoot ("clean-release-build-" + (Get-Date -Format "yyyyMMdd-HHmmss-fff") + "-" + [Guid]::NewGuid().ToString("N") + ".log")
if (Test-Path -LiteralPath $transcriptPath) { throw "Refusing to overwrite an existing build transcript: $transcriptPath" }
Start-Transcript -LiteralPath $transcriptPath | Out-Null

try {
if (-not [Environment]::Is64BitOperatingSystem) { throw "Only 64-bit Windows clean builders are supported." }
foreach ($command in @("node.exe", "npm.cmd", "cargo.exe", "rustc.exe")) { if (-not (Get-Command $command -ErrorAction SilentlyContinue)) { throw "Clean build tool is missing: $command" } }
foreach ($name in @("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CFLAGS", "CXXFLAGS", "NODE_OPTIONS")) {
    if (-not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name, "Process"))) { throw "Unreviewed build flag is set in the process environment: $name" }
}
$nodeVersion = [Version]((& node.exe -p "process.versions.node" | Out-String).Trim())
$rustVersionText = (& rustc.exe --version | Out-String).Trim()
if ($nodeVersion.Major -lt 20) { throw "Node.js 20 or newer is required; observed: $nodeVersion" }
if ($rustVersionText -notmatch '^rustc\s+([0-9]+\.[0-9]+\.[0-9]+)') { throw "Unable to determine rustc version: $rustVersionText" }
$rustVersion = [Version]$Matches[1]
if ($rustVersion -lt [Version]"1.77.2") { throw "rustc 1.77.2 or newer is required; observed: $rustVersion" }
foreach ($path in @($approvalPath, $packageLock, $cargoLock, $requirements, $wheelhouseManifest)) { if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Clean release input is missing: $path" } }
if (-not (Test-Path -LiteralPath $wheelhouseRoot -PathType Container)) { throw "Approved Python wheelhouse is missing: $wheelhouseRoot" }
& (Join-Path $PSScriptRoot "verify_dependency_lock_approval.ps1") -DesktopRoot $DesktopRoot -Python $BootstrapPython
if ($LASTEXITCODE -ne 0) { throw "Dependency lock approval failed." }
if ($ReleaseChannel -eq "production") {
    & (Join-Path $PSScriptRoot "verify_build_environment_integrity.ps1") -RequireProtectedHost
} else {
    & (Join-Path $PSScriptRoot "verify_build_environment_integrity.ps1")
    $profiles = @(Get-NetFirewallProfile -ErrorAction Stop)
    foreach ($requiredName in @("Domain", "Private", "Public")) {
        $profile = @($profiles | Where-Object { $_.Name -eq $requiredName })
        if ($profile.Count -ne 1 -or -not [bool]$profile[0].Enabled) { throw "Windows Firewall profile is not enabled: $requiredName" }
    }
    Write-Warning "Internal package: real-time antivirus and Authenticode signing remain production release gates."
}
if ($LASTEXITCODE -ne 0) { throw "Protected build environment verification failed." }
if (Test-Path -LiteralPath $backendBundle) { throw "A previous backend bundle exists. Use a fresh source copy for each release candidate." }
if (Test-Path -LiteralPath $buildRoot) { throw "A previous isolated release workspace exists. Use a fresh source copy for each release candidate." }
$releaseOutput = Join-Path $DesktopRoot "src-tauri\target\release"
if (Test-Path -LiteralPath $releaseOutput) { throw "A previous Tauri release output exists. Use a fresh source copy for each release candidate." }
if (Test-Path -LiteralPath $DeliveryRoot) { throw "A previous dedicated Windows installer delivery exists. Use a fresh source copy for each release candidate: $DeliveryRoot" }

$pythonProbe = & $BootstrapPython -c "import platform,sys; print(f'{sys.version_info.major}.{sys.version_info.minor}|{platform.architecture()[0]}')"
if ($LASTEXITCODE -ne 0 -or [string]$pythonProbe -ne "3.10|64bit") { throw "BootstrapPython must be 64-bit Python 3.10; observed: $pythonProbe" }

# Source bytecode is generated state, not a release input. Remove it before
# tests and PyInstaller analysis so stale timestamp-based .pyc files can never
# override the reviewed UTF-8 source text.
foreach ($sourceRoot in @((Join-Path $WorkspaceRoot "backend_api"), (Join-Path $WorkspaceRoot "EndoscopyAI_Software"))) {
    if (-not (Test-Path -LiteralPath $sourceRoot -PathType Container)) { continue }
    $resolvedSource = [IO.Path]::GetFullPath($sourceRoot).TrimEnd('\') + '\'
    $cacheDirectories = @(Get-ChildItem -LiteralPath $sourceRoot -Directory -Filter "__pycache__" -Recurse -Force -ErrorAction SilentlyContinue)
    foreach ($cacheDirectory in $cacheDirectories) {
        $resolvedCache = [IO.Path]::GetFullPath($cacheDirectory.FullName)
        if (-not $resolvedCache.StartsWith($resolvedSource, [StringComparison]::OrdinalIgnoreCase) -or $cacheDirectory.Name -ne "__pycache__") {
            throw "Refusing to remove an unexpected source cache path: $resolvedCache"
        }
        Remove-Item -LiteralPath $resolvedCache -Recurse -Force
    }
}

New-Item -ItemType Directory -Path $buildRoot -Force | Out-Null
$isolatedCargoHome = Join-Path $buildRoot "cargo-home"
$isolatedNpmCache = Join-Path $buildRoot "npm-cache"
$isolatedNpmConfig = Join-Path $buildRoot "empty-npmrc"
New-Item -ItemType Directory -Path $isolatedCargoHome, $isolatedNpmCache -Force | Out-Null
Set-Content -LiteralPath $isolatedNpmConfig -Value "" -Encoding ASCII

# Seed the clean Cargo home from the machine's already-validated cache, then
# build strictly offline. Cargo still validates every crate against Cargo.lock,
# while the release build no longer depends on a transient crates.io response.
$seedCargoRegistry = Join-Path $env:USERPROFILE ".cargo\registry"
if (-not (Test-Path -LiteralPath $seedCargoRegistry -PathType Container)) {
    throw "The approved local Cargo registry cache is missing: $seedCargoRegistry"
}
Copy-Item -LiteralPath $seedCargoRegistry -Destination (Join-Path $isolatedCargoHome "registry") -Recurse
$env:CARGO_HOME = $isolatedCargoHome
$env:CARGO_NET_OFFLINE = "true"
$env:NPM_CONFIG_USERCONFIG = $isolatedNpmConfig
$env:NPM_CONFIG_CACHE = $isolatedNpmCache
$releaseSession = Join-Path $buildRoot ("release-session-" + [Guid]::NewGuid().ToString("N") + ".json")
$sessionRecord = [ordered]@{
    build_session_id = [Guid]::NewGuid().ToString("N")
    started_at = [DateTimeOffset]::Now.ToString("o")
    machine = $env:COMPUTERNAME
    windows = [Environment]::OSVersion.VersionString
    powershell = $PSVersionTable.PSVersion.ToString()
    node = (& node.exe --version | Out-String).Trim()
    npm = (& npm.cmd --version | Out-String).Trim()
    cargo = (& cargo.exe --version | Out-String).Trim()
    rustc = (& rustc.exe --version | Out-String).Trim()
    python = (& $BootstrapPython --version | Out-String).Trim()
    pip = (& $BootstrapPython -m pip --version | Out-String).Trim()
}
$sessionRecord | ConvertTo-Json | Set-Content -LiteralPath $releaseSession -Encoding UTF8
& $BootstrapPython -m venv $venvRoot
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython -PathType Leaf)) { throw "Failed to create the isolated Python build environment." }
& $venvPython -m pip --isolated install --disable-pip-version-check --no-index --find-links $wheelhouseRoot -r $requirements
if ($LASTEXITCODE -ne 0) { throw "Failed to install pinned Python build dependencies." }
& $venvPython -m pip check
if ($LASTEXITCODE -ne 0) { throw "The isolated Python dependency set is inconsistent." }
$previousPythonPath = [Environment]::GetEnvironmentVariable("PYTHONPATH", "Process")
try {
    $env:PYTHONPATH = $WorkspaceRoot
    & $venvPython -m backend_api.tests.test_local_only_contract
    if ($LASTEXITCODE -ne 0) { throw "Local-only backend privacy contract failed." }
    & $venvPython -m unittest `
        backend_api.tests.test_reconstruction_contract `
        backend_api.tests.test_report_response_contract
    if ($LASTEXITCODE -ne 0) { throw "Relative-space restoration and report-binding contracts failed." }
    & (Join-Path $PSScriptRoot "test_backend_formal_workflows.ps1") -DesktopRoot $DesktopRoot -Python $venvPython
    Push-Location (Join-Path $WorkspaceRoot "EndoscopyAI_Software")
    try {
        & $venvPython -m unittest `
            tests.test_rule_engine_measurement_contract `
            tests.test_rule_engine_clinical_facts `
            tests.test_ocr_runtime
    }
    finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { throw "OCR runtime, lesion-measurement, and clinical-facts contracts failed." }
    & (Join-Path $PSScriptRoot "test_report_rule_evaluation_contract.ps1") `
        -DesktopRoot $DesktopRoot `
        -Python $venvPython `
        -OutputRoot (Join-Path $DesktopRoot ".build\release-rule-gate")
    if ($LASTEXITCODE -ne 0) { throw "The fixed report-rule release gate failed." }
}
finally {
    if ($null -eq $previousPythonPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue }
    else { $env:PYTHONPATH = $previousPythonPath }
}

Push-Location $DesktopRoot
$nsisArchiveProcess = $null
try {
    & npm.cmd ci --ignore-scripts
    if ($LASTEXITCODE -ne 0) { throw "npm ci failed." }
    & npm.cmd run contracts:phase2:ast
    if ($LASTEXITCODE -ne 0) { throw "TypeScript AST contract validation failed." }
& npm.cmd run contracts:cloud-ai
if ($LASTEXITCODE -ne 0) { throw "Cloud AI privacy and medical-boundary contract validation failed." }
& npm.cmd run contracts:cloud-context
if ($LASTEXITCODE -ne 0) { throw "Cloud AI multi-source context runtime contract validation failed." }
& npm.cmd run contracts:batch-analysis
if ($LASTEXITCODE -ne 0) { throw "Batch analysis workflow contract validation failed." }
& npm.cmd run contracts:case-state
if ($LASTEXITCODE -ne 0) { throw "Case state synchronization contract validation failed." }
& npm.cmd run contracts:medical-scope
if ($LASTEXITCODE -ne 0) { throw "Medical model-scope and local-confirmation contract validation failed." }
& npm.cmd run contracts:medical-record
if ($LASTEXITCODE -ne 0) { throw "Doctor review state and structured medical-record contract validation failed." }
& npm.cmd run contracts:ai-review-prefill
if ($LASTEXITCODE -ne 0) { throw "AI review-prefill safety contract validation failed." }
& npm.cmd run contracts:three-dimensional-entry
if ($LASTEXITCODE -ne 0) { throw "Three-dimensional viewer entry contract validation failed." }
& npm.cmd run contracts:competition-case-library
if ($LASTEXITCODE -ne 0) { throw "Competition case library contract validation failed." }
& npm.cmd run contracts:competition-showcase
if ($LASTEXITCODE -ne 0) { throw "Competition showcase matrix contract validation failed." }
& npm.cmd run contracts:ai-3d-confirmation
if ($LASTEXITCODE -ne 0) { throw "AI, three-dimensional viewer and local-confirmation contract validation failed." }
& npm.cmd run contracts:report-rules-sidecar
if ($LASTEXITCODE -ne 0) { throw "Packaged report-rules sidecar binding contract validation failed." }
    & cargo.exe metadata --locked --no-deps --format-version 1 --manifest-path (Join-Path $DesktopRoot "src-tauri\Cargo.toml") | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Cargo lock validation failed." }
    & (Join-Path $PSScriptRoot "generate_tauri_icons.ps1")
    $env:WORKSTATION_BUILD_PYTHON = $venvPython
    $env:WORKSTATION_APPROVED_PYTHON = $BootstrapPython
    $env:WORKSTATION_CLEAN_RELEASE = "1"
    $env:PYTHONDONTWRITEBYTECODE = "1"
    $env:YOLO_AUTOINSTALL = "false"
    $env:YOLO_VERBOSE = "false"
    $env:WORKSTATION_RELEASE_SESSION_FILE = $releaseSession
    $env:WORKSTATION_RELEASE_SESSION_ID = [string]$sessionRecord.build_session_id
    if (Test-Path -LiteralPath $generatedNsisArchive) { Remove-Item -LiteralPath $generatedNsisArchive -Force }
    $nsisArchiveStdout = Join-Path $logRoot ("nsis-archive-" + [Guid]::NewGuid().ToString("N") + ".stdout.log")
    $nsisArchiveStderr = Join-Path $logRoot ("nsis-archive-" + [Guid]::NewGuid().ToString("N") + ".stderr.log")
    $nsisArchiveProcess = Start-Process -FilePath "powershell.exe" -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $PSScriptRoot "archive_generated_nsis.ps1"),
        "-ReleaseRoot", (Join-Path $DesktopRoot "src-tauri\target\release"),
        "-ArchivePath", $generatedNsisArchive
    ) -RedirectStandardOutput $nsisArchiveStdout -RedirectStandardError $nsisArchiveStderr -WindowStyle Hidden -PassThru
    & npm.cmd run tauri -- build
    if ($LASTEXITCODE -ne 0) { throw "Tauri Windows release build failed." }
    [void]$nsisArchiveProcess.WaitForExit(30000)
    $nsisArchiveReady = Test-Path -LiteralPath $generatedNsisArchive -PathType Leaf
    if ($nsisArchiveReady) { $nsisArchiveReady = (Get-Item -LiteralPath $generatedNsisArchive).Length -gt 0 }
    if (-not $nsisArchiveReady) {
        throw "Failed to archive generated NSIS source. See $nsisArchiveStderr"
    }
    if ($ReleaseChannel -eq "production") {
        if (-not $SignToolPath) { $SignToolPath = [string]$env:WORKSTATION_SIGNTOOL_PATH }
        if (-not $SigningCertificateThumbprint) { $SigningCertificateThumbprint = [string]$env:WORKSTATION_SIGNING_CERT_THUMBPRINT }
        if (-not $TimestampServer) { $TimestampServer = [string]$env:WORKSTATION_TIMESTAMP_URL }
        if (-not (Test-Path -LiteralPath $SignToolPath -PathType Leaf)) { throw "Production signing requires WORKSTATION_SIGNTOOL_PATH or -SignToolPath pointing to Windows SDK signtool.exe." }
        $thumbprint = ($SigningCertificateThumbprint -replace '\s', '').ToUpperInvariant()
        if ($thumbprint -notmatch '^[0-9A-F]{40}$') { throw "Production signing certificate thumbprint must contain exactly 40 hexadecimal characters." }
        if ($TimestampServer -notmatch '^https://') { throw "Production signing requires an HTTPS RFC 3161 timestamp server." }
        $bundleRoot = Join-Path $DesktopRoot "src-tauri\target\release\bundle"
        $nsisInstallers = @(Get-ChildItem -LiteralPath (Join-Path $bundleRoot "nsis") -Filter "*.exe" -File -Recurse)
        $msiInstallers = @(Get-ChildItem -LiteralPath (Join-Path $bundleRoot "msi") -Filter "*.msi" -File -Recurse)
        if ($nsisInstallers.Count -ne 1 -or $msiInstallers.Count -ne 1) { throw "Production signing requires exactly one NSIS EXE and one MSI installer." }
        foreach ($installer in @($nsisInstallers[0], $msiInstallers[0])) {
            & $SignToolPath sign /sha1 $thumbprint /s My /fd SHA256 /tr $TimestampServer /td SHA256 $installer.FullName
            if ($LASTEXITCODE -ne 0) { throw "Authenticode signing failed for $($installer.FullName)." }
        }
    }
    & (Join-Path $PSScriptRoot "create_release_candidate_manifest.ps1") -DesktopRoot $DesktopRoot -ReleaseChannel $ReleaseChannel
}
finally {
    if ($null -ne $nsisArchiveProcess -and -not $nsisArchiveProcess.HasExited) { Stop-Process -Id $nsisArchiveProcess.Id -Force -ErrorAction SilentlyContinue }
    Remove-Item Env:WORKSTATION_BUILD_PYTHON -ErrorAction SilentlyContinue
    Remove-Item Env:WORKSTATION_APPROVED_PYTHON -ErrorAction SilentlyContinue
    Remove-Item Env:WORKSTATION_CLEAN_RELEASE -ErrorAction SilentlyContinue
    Remove-Item Env:CARGO_NET_OFFLINE -ErrorAction SilentlyContinue
    Remove-Item Env:PYTHONDONTWRITEBYTECODE -ErrorAction SilentlyContinue
    Remove-Item Env:YOLO_AUTOINSTALL -ErrorAction SilentlyContinue
    Remove-Item Env:YOLO_VERBOSE -ErrorAction SilentlyContinue
    Remove-Item Env:WORKSTATION_RELEASE_SESSION_FILE -ErrorAction SilentlyContinue
    Remove-Item Env:WORKSTATION_RELEASE_SESSION_ID -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $releaseSession -PathType Leaf) { Remove-Item -LiteralPath $releaseSession -Force }
    Pop-Location
}

}
finally {
    try { Stop-Transcript | Out-Null } catch { }
}

$candidateManifestPath = Join-Path $DesktopRoot "acceptance\release-candidate.json"
if (-not (Test-Path -LiteralPath $candidateManifestPath -PathType Leaf)) { throw "Release candidate manifest is missing after a successful build." }
$candidateManifest = Get-Content -LiteralPath $candidateManifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
$candidateManifest | Add-Member -NotePropertyName build_transcript -NotePropertyValue ([ordered]@{
    path = $transcriptPath.Substring($DesktopRoot.Length).TrimStart('\').Replace('\', '/')
    sha256 = (Get-FileHash -LiteralPath $transcriptPath -Algorithm SHA256).Hash
    bytes = (Get-Item -LiteralPath $transcriptPath).Length
}) -Force
$manifestTemporary = "$candidateManifestPath.tmp"
$candidateManifest | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $manifestTemporary -Encoding UTF8
Move-Item -LiteralPath $manifestTemporary -Destination $candidateManifestPath -Force

$rootDelivery = $candidateManifest.root_delivery
$nsisBinding = $candidateManifest.release_bindings.artifacts.nsis_installer
if ($null -eq $rootDelivery -or $null -eq $nsisBinding) { throw "The release candidate manifest does not bind a root delivery NSIS installer." }
$deliveryFileName = [string]$rootDelivery.file_name
if ([IO.Path]::GetFileName($deliveryFileName) -cne $deliveryFileName -or [IO.Path]::GetExtension($deliveryFileName).ToLowerInvariant() -ne ".exe") {
    throw "The manifest root delivery must be one safe NSIS .exe file name."
}
if ([string]$rootDelivery.source_path -cne [string]$nsisBinding.path -or
    [string]$rootDelivery.sha256 -cne [string]$nsisBinding.sha256 -or
    [long]$rootDelivery.bytes -ne [long]$nsisBinding.bytes) {
    throw "The manifest root delivery is not identical to the manifest-bound NSIS installer."
}
$deliverySourceRelative = [string]$rootDelivery.source_path
if ([string]::IsNullOrWhiteSpace($deliverySourceRelative) -or [IO.Path]::IsPathRooted($deliverySourceRelative)) {
    throw "The manifest root delivery source must be a relative workspace path."
}
$deliverySourcePath = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot ($deliverySourceRelative -replace '/', '\')))
$workspaceBoundary = $WorkspaceRoot.TrimEnd('\') + '\'
if (-not $deliverySourcePath.StartsWith($workspaceBoundary, [StringComparison]::OrdinalIgnoreCase)) { throw "The manifest root delivery source escaped the workspace." }
if (-not (Test-Path -LiteralPath $deliverySourcePath -PathType Leaf)) { throw "The manifest root delivery source is missing: $deliverySourcePath" }
$deliverySourceItem = Get-Item -LiteralPath $deliverySourcePath -Force
if ($deliverySourceItem.Length -ne [long]$rootDelivery.bytes -or
    (Get-FileHash -LiteralPath $deliverySourcePath -Algorithm SHA256).Hash -cne [string]$rootDelivery.sha256) {
    throw "The manifest root delivery source hash or byte count changed before publication."
}

New-Item -ItemType Directory -Path $deliveryParent -Force | Out-Null
$deliveryParentItem = Get-Item -LiteralPath $deliveryParent -Force
if (($deliveryParentItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "The dedicated delivery parent must not be a reparse point: $deliveryParent" }
$deliveryStagingRoot = Join-Path $deliveryParent (".windows-installer.staging-" + [Guid]::NewGuid().ToString("N"))
try {
    New-Item -ItemType Directory -Path $deliveryStagingRoot | Out-Null
    $stagedDeliveryPath = Join-Path $deliveryStagingRoot $deliveryFileName
    Copy-Item -LiteralPath $deliverySourcePath -Destination $stagedDeliveryPath
    $stagedPackages = @(Get-ChildItem -LiteralPath $deliveryStagingRoot -File -Recurse -Force)
    if ($stagedPackages.Count -ne 1 -or $stagedPackages[0].FullName -cne $stagedDeliveryPath) { throw "The staged delivery must contain only the manifest-designated installer." }
    if ($stagedPackages[0].Length -ne [long]$rootDelivery.bytes -or
        (Get-FileHash -LiteralPath $stagedDeliveryPath -Algorithm SHA256).Hash -cne [string]$rootDelivery.sha256) {
        throw "The staged root delivery hash or byte count does not match the manifest."
    }
    [IO.Directory]::Move($deliveryStagingRoot, $DeliveryRoot)
}
finally {
    if (Test-Path -LiteralPath $deliveryStagingRoot) {
        $resolvedDeliveryParent = [IO.Path]::GetFullPath($deliveryParent).TrimEnd('\')
        $resolvedStagingRoot = [IO.Path]::GetFullPath($deliveryStagingRoot)
        if (-not $resolvedStagingRoot.StartsWith($resolvedDeliveryParent + '\', [StringComparison]::OrdinalIgnoreCase) -or
            (Split-Path -Leaf $resolvedStagingRoot) -notlike ".windows-installer.staging-*") {
            throw "Refusing to clean an unexpected delivery staging path: $resolvedStagingRoot"
        }
        Remove-Item -LiteralPath $resolvedStagingRoot -Recurse -Force
    }
}
& (Join-Path $PSScriptRoot "verify_unique_release_candidate.ps1") `
    -ManifestPath $candidateManifestPath `
    -WorkspaceRoot $WorkspaceRoot `
    -DeliveryRoot $DeliveryRoot
if ($LASTEXITCODE -ne 0) { throw "The generated release candidate failed unique-delivery verification." }

Write-Host "Clean Windows release candidate build completed. Runtime acceptance is still required." -ForegroundColor Green
Write-Host "Release channel: $ReleaseChannel" -ForegroundColor Green
Write-Host "Dedicated installer delivery: $DeliveryRoot" -ForegroundColor Green
