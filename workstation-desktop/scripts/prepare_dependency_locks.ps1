[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$BootstrapPython = "python",
    [string]$WheelhouseRoot = ""
)

$ErrorActionPreference = "Stop"
function Normalized-PipVersion([string]$Value) {
    if ($Value -notmatch '^pip\s+([0-9]+(?:\.[0-9]+){1,3})\b') { throw "Unable to parse pip version: $Value" }
    return "pip $($Matches[1])"
}
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$cargoManifest = Join-Path $DesktopRoot "src-tauri\Cargo.toml"
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
$pythonBuildRequirements = Join-Path $WorkspaceRoot "backend_api\requirements-windows-build.txt"
$pythonLegacyLock = Join-Path $WorkspaceRoot "EndoscopyAI_Software\requirements-lock-win-py310.txt"
$pythonRuntimeLock = Join-Path $WorkspaceRoot "backend_api\requirements-tauri-backend-win-py310.txt"
$wheelhouseManifest = Join-Path $DesktopRoot "acceptance\python-wheelhouse-manifest.json"
if (-not $WheelhouseRoot) { $WheelhouseRoot = Join-Path $DesktopRoot "acceptance\dependency-wheelhouse" }
$approval = Join-Path $DesktopRoot "acceptance\lock-approval.json"
if (Test-Path -LiteralPath $approval) { throw "Refusing to overwrite an existing lock approval record: $approval" }
if (Test-Path -LiteralPath $wheelhouseManifest) { throw "Refusing to overwrite an existing Python wheelhouse manifest: $wheelhouseManifest" }
if (Test-Path -LiteralPath $WheelhouseRoot) {
    if (@(Get-ChildItem -LiteralPath $WheelhouseRoot -Force).Count -gt 0) { throw "Refusing to reuse a non-empty Python wheelhouse: $WheelhouseRoot" }
} else { New-Item -ItemType Directory -Path $WheelhouseRoot | Out-Null }

foreach ($command in @("node.exe", "npm.cmd", "cargo.exe", "rustc.exe")) {
    if (-not (Get-Command $command -ErrorAction SilentlyContinue)) { throw "Clean build tool is missing: $command" }
}
$pythonProbe = & $BootstrapPython -c "import platform,sys; print(f'{sys.version_info.major}.{sys.version_info.minor}|{platform.architecture()[0]}')"
if ($LASTEXITCODE -ne 0 -or [string]$pythonProbe -ne "3.10|64bit") { throw "BootstrapPython must be 64-bit Python 3.10; observed: $pythonProbe" }

Push-Location $DesktopRoot
try {
    & npm.cmd install --package-lock-only --ignore-scripts
    if ($LASTEXITCODE -ne 0) { throw "npm failed to generate package-lock.json." }
    & cargo.exe generate-lockfile --manifest-path $cargoManifest
    if ($LASTEXITCODE -ne 0) { throw "Cargo failed to generate Cargo.lock." }
}
finally { Pop-Location }

$packageLock = Join-Path $DesktopRoot "package-lock.json"
$cargoLock = Join-Path $DesktopRoot "src-tauri\Cargo.lock"
foreach ($path in @($packageLock, $cargoLock, $pythonBuildRequirements, $pythonLegacyLock, $pythonRuntimeLock)) { if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Dependency input is missing: $path" } }

# PaddleX requires GPUtil, whose official PyPI release is source-only. It is a
# pure-Python package, so build that one pinned dependency into a local wheel
# first; every remaining package is still downloaded as a binary wheel only.
& $BootstrapPython -m pip --isolated wheel --use-pep517 --no-deps --wheel-dir $WheelhouseRoot "GPUtil==1.4.0"
if ($LASTEXITCODE -ne 0) { throw "Failed to build the pinned GPUtil wheel required by PaddleX." }
& $BootstrapPython -m pip --isolated download --only-binary=:all: --find-links $WheelhouseRoot --dest $WheelhouseRoot -r $pythonBuildRequirements
if ($LASTEXITCODE -ne 0) { throw "Failed to create the binary-only Python wheelhouse." }
$wheelFiles = @(Get-ChildItem -LiteralPath $WheelhouseRoot -File | Sort-Object Name)
if ($wheelFiles.Count -eq 0) { throw "Python wheelhouse is empty." }
$unexpected = @($wheelFiles | Where-Object { $_.Extension -ine ".whl" })
if ($unexpected.Count -gt 0) { throw "Python wheelhouse contains a non-wheel artifact: $($unexpected[0].Name)" }
$wheelhouseRecord = [ordered]@{
    schema_version = 1
    generated_at = [DateTimeOffset]::Now.ToString("o")
    python_version = (& $BootstrapPython --version | Out-String).Trim()
    requirements_sha256 = (Get-FileHash -LiteralPath $pythonBuildRequirements -Algorithm SHA256).Hash
    files = @($wheelFiles | ForEach-Object { [ordered]@{ name = $_.Name; sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash; bytes = $_.Length } })
}
$wheelhouseRecord | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $wheelhouseManifest -Encoding UTF8

$record = [ordered]@{
    status = "pending"
    reviewer = ""
    reviewed_at = ""
    generated_at = [DateTimeOffset]::Now.ToString("o")
    node_version = (& node.exe --version | Out-String).Trim()
    npm_version = (& npm.cmd --version | Out-String).Trim()
    cargo_version = (& cargo.exe --version | Out-String).Trim()
    rustc_version = (& rustc.exe --version | Out-String).Trim()
    python_version = (& $BootstrapPython --version | Out-String).Trim()
    pip_version = Normalized-PipVersion ((& $BootstrapPython -m pip --version | Out-String).Trim())
    package_lock_sha256 = (Get-FileHash -LiteralPath $packageLock -Algorithm SHA256).Hash
    cargo_lock_sha256 = (Get-FileHash -LiteralPath $cargoLock -Algorithm SHA256).Hash
    python_build_requirements_sha256 = (Get-FileHash -LiteralPath $pythonBuildRequirements -Algorithm SHA256).Hash
    python_legacy_lock_sha256 = (Get-FileHash -LiteralPath $pythonLegacyLock -Algorithm SHA256).Hash
    python_runtime_lock_sha256 = (Get-FileHash -LiteralPath $pythonRuntimeLock -Algorithm SHA256).Hash
    python_wheelhouse_manifest_sha256 = (Get-FileHash -LiteralPath $wheelhouseManifest -Algorithm SHA256).Hash
    notes = "Review both lock files. Set status to approved and fill reviewer/reviewed_at without changing the recorded hashes."
}
$record | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $approval -Encoding UTF8
Write-Host "Dependency locks generated. Build remains blocked until this record is reviewed and approved:" -ForegroundColor Yellow
Write-Host $approval -ForegroundColor Yellow
