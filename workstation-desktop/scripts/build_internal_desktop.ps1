[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$BuildPython = "",
    [switch]$ReuseAuditedBackend,
    [string]$AuditedBackendSha256 = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$cargoManifest = Join-Path $DesktopRoot "src-tauri\Cargo.toml"
$targetDir = Join-Path $DesktopRoot "src-tauri\target"
$testTargetDir = Join-Path $DesktopRoot ".build\cargo-internal-tests"
$output = Join-Path $targetDir "release\medical-ai-workstation.exe"
$backendBundle = Join-Path $DesktopRoot "src-tauri\resources\backend\medical-ai-local-backend"
$packagedBackend = Join-Path $targetDir "release\resources\backend\medical-ai-local-backend\medical-ai-local-backend.exe"
$evidenceRoot = Join-Path $DesktopRoot "acceptance\internal-builds"
$buildStarted = [DateTimeOffset]::Now
if (-not $BuildPython) {
    $BuildPython = Join-Path $DesktopRoot ".bootstrap\python310-embedded\python.exe"
}

foreach ($command in @("npm.cmd", "cargo.exe")) {
    if (-not (Get-Command $command -ErrorAction SilentlyContinue)) {
        throw "Internal desktop build command is missing: $command"
    }
}

Push-Location $DesktopRoot
try {
    if (-not (Test-Path -LiteralPath $BuildPython -PathType Leaf)) {
        throw "Internal backend build Python is missing: $BuildPython"
    }
    $existingRustFlags = @()
    if ($env:CARGO_ENCODED_RUSTFLAGS) {
        $existingRustFlags = $env:CARGO_ENCODED_RUSTFLAGS.Split([char]31)
    } elseif ($env:RUSTFLAGS) {
        $existingRustFlags = -split $env:RUSTFLAGS
    }
    $workspaceRoot = Split-Path -Parent $DesktopRoot
    $profileRoot = [Environment]::GetFolderPath('UserProfile')
    $privacyRustFlags = @(
        "--remap-path-prefix=$profileRoot=/build/user",
        "--remap-path-prefix=$DesktopRoot=/workspace/workstation-desktop",
        "--remap-path-prefix=$workspaceRoot=/workspace"
    )
    $env:CARGO_ENCODED_RUSTFLAGS = ($existingRustFlags + $privacyRustFlags) -join [char]31

    if ($ReuseAuditedBackend) {
        $existingBackend = Join-Path $backendBundle 'medical-ai-local-backend.exe'
        if ($AuditedBackendSha256 -notmatch '^[0-9a-fA-F]{64}$' -or -not (Test-Path -LiteralPath $existingBackend)) {
            throw 'Backend reuse requires an existing audited bundle and its exact executable SHA-256.'
        }
        if ((Get-FileHash -LiteralPath $existingBackend -Algorithm SHA256).Hash -ne $AuditedBackendSha256) {
            throw 'Audited backend executable checksum mismatch.'
        }
        $privateArtifacts = Get-ChildItem -LiteralPath $backendBundle -Recurse -File | Where-Object {
            $_.Name -match '^\.env(?:\.|$)|\.(?:sqlite3?|db|pfx|key)$' -or
            $_.FullName -match '[\\/](?:case-media|task-artifacts|private-audit|\.git)[\\/]'
        } | Select-Object -First 1
        if ($privateArtifacts) { throw 'An audited bundle contains an unexpected private-data artifact.' }
        $startupEvidence = Join-Path $evidenceRoot ('privacy-backend-startup-' + [Guid]::NewGuid().ToString('N'))
        & (Join-Path $PSScriptRoot 'test_packaged_backend_startup.ps1') -BackendFolder $backendBundle -EvidenceRoot $startupEvidence
        if (-not $?) { throw 'Audited backend failed its isolated startup check.' }
    } else {
    if (Test-Path -LiteralPath $backendBundle) {
        $resolvedBundle = [IO.Path]::GetFullPath($backendBundle)
        $expectedBundle = [IO.Path]::GetFullPath(
            (Join-Path $DesktopRoot "src-tauri\resources\backend\medical-ai-local-backend")
        )
        if ($resolvedBundle -cne $expectedBundle) {
            throw "Refusing to replace an unexpected backend bundle path: $resolvedBundle"
        }
        Remove-Item -LiteralPath $resolvedBundle -Recurse -Force
    }
    & (Join-Path $PSScriptRoot "build_local_backend.ps1") -Python $BuildPython
    if ($LASTEXITCODE -ne 0) { throw "Local backend package build failed with exit code $LASTEXITCODE." }
    }
    $backendSourceExecutable = Join-Path $backendBundle "medical-ai-local-backend.exe"
    if (-not (Test-Path -LiteralPath $backendSourceExecutable -PathType Leaf)) {
        throw "Local backend package is missing its executable: $backendSourceExecutable"
    }
    $backendSourceHash = (Get-FileHash -LiteralPath $backendSourceExecutable -Algorithm SHA256).Hash

    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw "React production build failed with exit code $LASTEXITCODE." }

    # Keep test PDB files separate from the release target. Windows security
    # scanners can retain a handle to a previous debug PDB and otherwise block
    # an unrelated internal release build with LNK1201.
    $env:CARGO_TARGET_DIR = $testTargetDir
    & cargo.exe test --manifest-path $cargoManifest
    if ($LASTEXITCODE -ne 0) { throw "Rust tests failed with exit code $LASTEXITCODE." }

    $env:CARGO_TARGET_DIR = $targetDir
    # custom-protocol is mandatory. Without it the EXE tries to open the Vite dev URL.
    & cargo.exe build --release --features custom-protocol --manifest-path $cargoManifest
    if ($LASTEXITCODE -ne 0) { throw "Tauri internal release build failed with exit code $LASTEXITCODE." }
}
finally {
    Pop-Location
}

if (-not (Test-Path -LiteralPath $output -PathType Leaf)) {
    throw "Internal release executable was not generated: $output"
}
if (-not (Test-Path -LiteralPath $packagedBackend -PathType Leaf)) {
    throw "Internal release backend resource was not generated: $packagedBackend"
}
$packagedBackendHash = (Get-FileHash -LiteralPath $packagedBackend -Algorithm SHA256).Hash
if ($packagedBackendHash -ne $backendSourceHash) {
    throw "Packaged backend resource hash does not match the verified local backend build."
}
$outputItem = Get-Item -LiteralPath $output
if ($outputItem.LastWriteTimeUtc -lt $buildStarted.UtcDateTime.AddSeconds(-2)) {
    throw "Internal release executable is stale and was not produced by this build: $output"
}

New-Item -ItemType Directory -Path $evidenceRoot -Force | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$evidencePath = Join-Path $evidenceRoot "internal-desktop-build-$stamp.json"
$evidence = [ordered]@{
    schema_version = 1
    build_kind = "internal-desktop"
    status = "passed"
    custom_protocol = $true
    auto_launched = $false
    executable = $output
    cargo_target_dir = $targetDir
    build_started_at = $buildStarted.ToString("o")
    executable_last_write_utc = $outputItem.LastWriteTimeUtc.ToString("o")
    executable_size = $outputItem.Length
    executable_sha256 = (Get-FileHash -LiteralPath $output -Algorithm SHA256).Hash
    backend_executable = $packagedBackend
    backend_executable_sha256 = $packagedBackendHash
    built_at = [DateTimeOffset]::Now.ToString("o")
}
$evidence | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $evidencePath -Encoding UTF8

Write-Host "Internal desktop release build passed. The app was not launched." -ForegroundColor Green
Write-Host "EXE: $output"
Write-Host "Evidence: $evidencePath"
