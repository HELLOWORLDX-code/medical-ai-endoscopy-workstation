[CmdletBinding()]
param(
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
if (-not $Python) { $Python = if ($env:WORKSTATION_BUILD_PYTHON) { $env:WORKSTATION_BUILD_PYTHON } else { "python" } }
$DesktopRoot = Split-Path -Parent $PSScriptRoot
$CargoRoot = Join-Path $DesktopRoot "src-tauri"
$BackendFolder = Join-Path $CargoRoot "resources\backend\medical-ai-local-backend"
$BackendExecutable = Join-Path $BackendFolder "medical-ai-local-backend.exe"

if ($env:WORKSTATION_CLEAN_RELEASE -ne "1" -or [string]::IsNullOrWhiteSpace($env:WORKSTATION_RELEASE_SESSION_FILE) -or [string]::IsNullOrWhiteSpace($env:WORKSTATION_RELEASE_SESSION_ID)) {
    throw "Production Tauri builds must be started through scripts\build_release_on_clean_windows.ps1."
}
$sessionPath = [IO.Path]::GetFullPath($env:WORKSTATION_RELEASE_SESSION_FILE)
$expectedSessionRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot ".build\isolated-release")).TrimEnd('\') + '\'
if (-not $sessionPath.StartsWith($expectedSessionRoot, [StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $sessionPath -PathType Leaf)) {
    throw "The clean-release session file is missing or outside the isolated release directory."
}
$releaseSession = Get-Content -LiteralPath $sessionPath -Encoding UTF8 -Raw | ConvertFrom-Json
try { $sessionStarted = [DateTimeOffset]::Parse([string]$releaseSession.started_at) } catch { throw "The clean-release session timestamp is invalid." }
if ([string]$releaseSession.build_session_id -ne [string]$env:WORKSTATION_RELEASE_SESSION_ID) { throw "The clean-release session identity does not match this process." }
if ([string]$releaseSession.machine -ne [string]$env:COMPUTERNAME) { throw "The clean-release session belongs to another machine." }
if ($sessionStarted -gt [DateTimeOffset]::Now.AddMinutes(5) -or $sessionStarted -lt [DateTimeOffset]::Now.AddHours(-4)) { throw "The clean-release session is outside the allowed four-hour window." }

foreach ($lockFile in @(
    (Join-Path $DesktopRoot "package-lock.json"),
    (Join-Path $CargoRoot "Cargo.lock")
)) {
    if (-not (Test-Path -LiteralPath $lockFile -PathType Leaf)) {
        throw "Dependency lock file is missing: $lockFile. Generate and review it in a clean build environment before release."
    }
}

& (Join-Path $PSScriptRoot "verify_dependency_lock_approval.ps1") -DesktopRoot $DesktopRoot

& (Join-Path $PSScriptRoot "verify_windows_installer_contract.ps1")

if (Test-Path -LiteralPath $BackendFolder) {
    throw "Refusing to reuse an existing packaged backend. Start every Tauri release build from a fresh source copy."
}
& (Join-Path $PSScriptRoot "build_local_backend.ps1") -Python $Python

$legacyBundle = Join-Path $BackendFolder "_internal\EndoscopyAI_Software"
if (-not (Test-Path -LiteralPath $legacyBundle -PathType Container)) {
    throw "The packaged backend is missing the allowlisted preserved-business resources."
}
$forbiddenNames = @(
    "exam_context.sqlite3", "input_images", "outputs", "review_reports",
    "logs", ".venv", "dist", "dist_pyinstaller", "ocr_cache", "task-artifacts"
)
foreach ($name in $forbiddenNames) {
    if (Test-Path -LiteralPath (Join-Path $legacyBundle $name)) {
        throw "Forbidden runtime or patient-data resource entered the desktop bundle: $name"
    }
}
$forbiddenPackagedDependencyPattern = '(^|[\\/])(?:PyQt[56]|PySide[26]|streamlit)([\\/]|$)|Qt[56][A-Za-z0-9_-]*\.dll$|(?:PyQt[56]_sip|shiboken[26])|(^|[\\/])sip(?:\.pyd|[\\/])|(^|[\\/])qt\.conf$|(^|[\\/])(?:platforms|imageformats|styles|translations)[\\/]q[^\\/]*\.(?:dll|qm)$'
$match = Get-ChildItem -LiteralPath $BackendFolder -Recurse -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -match $forbiddenPackagedDependencyPattern } |
    Select-Object -First 1
if ($null -ne $match) { throw "Legacy UI dependency entered the Tauri backend bundle: $($match.FullName)" }

& npm run build
if ($LASTEXITCODE -ne 0) {
    throw "React production build failed."
}
