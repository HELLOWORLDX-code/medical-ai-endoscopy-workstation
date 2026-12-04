[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
function Normalized-PipVersion([string]$Value) {
    if ($Value -notmatch '^pip\s+([0-9]+(?:\.[0-9]+){1,3})\b') { throw "Unable to parse pip version: $Value" }
    return "pip $($Matches[1])"
}
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
if (-not $Python) {
    $pythonCandidates = @(
        $env:WORKSTATION_APPROVED_PYTHON,
        $env:WORKSTATION_BUILD_PYTHON,
        (Join-Path $DesktopRoot ".build\isolated-release\python310\Scripts\python.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python310\python.exe"),
        (Join-Path $WorkspaceRoot ".venv\Scripts\python.exe"),
        (Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe")
    )
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pythonCommand) { $pythonCandidates += $pythonCommand.Source }
    $Python = $pythonCandidates |
        Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } |
        Select-Object -First 1
}
if (-not $Python) { throw "No approved Python runtime was found. Pass -Python or set WORKSTATION_APPROVED_PYTHON." }
$approvalPath = Join-Path $DesktopRoot "acceptance\lock-approval.json"
$packageLock = Join-Path $DesktopRoot "package-lock.json"
$cargoLock = Join-Path $DesktopRoot "src-tauri\Cargo.lock"
$pythonBuildRequirements = Join-Path $WorkspaceRoot "backend_api\requirements-windows-build.txt"
$pythonLegacyLock = Join-Path $WorkspaceRoot "EndoscopyAI_Software\requirements-lock-win-py310.txt"
$pythonRuntimeLock = Join-Path $WorkspaceRoot "backend_api\requirements-tauri-backend-win-py310.txt"
$wheelhouseRoot = Join-Path $DesktopRoot "acceptance\dependency-wheelhouse"
$wheelhouseManifestPath = Join-Path $DesktopRoot "acceptance\python-wheelhouse-manifest.json"
foreach ($path in @($approvalPath, $packageLock, $cargoLock, $pythonBuildRequirements, $pythonLegacyLock, $pythonRuntimeLock, $wheelhouseManifestPath)) { if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Approved dependency-lock input is missing: $path" } }
if (-not (Test-Path -LiteralPath $wheelhouseRoot -PathType Container)) { throw "Approved Python wheelhouse is missing: $wheelhouseRoot" }

$approval = Get-Content -LiteralPath $approvalPath -Encoding UTF8 -Raw | ConvertFrom-Json
if ([string]$approval.status -ne "approved") { throw "Dependency locks have not received explicit human approval." }
if ([string]::IsNullOrWhiteSpace([string]$approval.reviewer) -or [string]$approval.reviewer -match "reviewer name") { throw "Dependency lock approval has no real reviewer." }
try { $reviewedAt = [DateTimeOffset]::Parse([string]$approval.reviewed_at) } catch { throw "Lock approval reviewed_at is invalid." }
if ($reviewedAt -gt [DateTimeOffset]::Now.AddMinutes(5) -or $reviewedAt -lt [DateTimeOffset]::Now.AddDays(-14)) { throw "Lock approval is outside the current 14-day release window." }
$observedTools = [ordered]@{
    node_version = (& node.exe --version | Out-String).Trim()
    npm_version = (& npm.cmd --version | Out-String).Trim()
    cargo_version = (& cargo.exe --version | Out-String).Trim()
    rustc_version = (& rustc.exe --version | Out-String).Trim()
    python_version = (& $Python --version | Out-String).Trim()
    pip_version = Normalized-PipVersion ((& $Python -m pip --version | Out-String).Trim())
}
foreach ($entry in $observedTools.GetEnumerator()) {
    $approvedValue = [string]$approval.($entry.Key)
    if ($entry.Key -eq "pip_version") { $approvedValue = Normalized-PipVersion $approvedValue }
    if ($approvedValue -ne [string]$entry.Value) { throw "Build tool differs from the reviewed lock environment: $($entry.Key)" }
}
foreach ($item in @(
    @($packageLock, [string]$approval.package_lock_sha256, "package-lock.json"),
    @($cargoLock, [string]$approval.cargo_lock_sha256, "Cargo.lock"),
    @($pythonBuildRequirements, [string]$approval.python_build_requirements_sha256, "Python build requirements"),
    @($pythonLegacyLock, [string]$approval.python_legacy_lock_sha256, "Python legacy dependency lock"),
    @($pythonRuntimeLock, [string]$approval.python_runtime_lock_sha256, "Python Tauri runtime dependency lock"),
    @($wheelhouseManifestPath, [string]$approval.python_wheelhouse_manifest_sha256, "Python wheelhouse manifest")
)) {
    if ($item[1] -notmatch "^[0-9A-Fa-f]{64}$" -or (Get-FileHash -LiteralPath $item[0] -Algorithm SHA256).Hash -ne $item[1]) { throw "$($item[2]) changed after dependency review." }
}
$wheelhouseManifest = Get-Content -LiteralPath $wheelhouseManifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
if ([string]$wheelhouseManifest.requirements_sha256 -ne (Get-FileHash -LiteralPath $pythonBuildRequirements -Algorithm SHA256).Hash) { throw "Python wheelhouse was prepared for different requirements." }
$manifestNames = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
foreach ($file in @($wheelhouseManifest.files)) {
    $name = [string]$file.name
    if ([IO.Path]::GetFileName($name) -ne $name -or -not $name.EndsWith(".whl", [StringComparison]::OrdinalIgnoreCase)) { throw "Unsafe Python wheelhouse manifest entry: $name" }
    if (-not $manifestNames.Add($name)) { throw "Duplicate Python wheelhouse manifest entry: $name" }
    $path = Join-Path $wheelhouseRoot $name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Approved Python wheel is missing: $name" }
    if ((Get-Item -LiteralPath $path).Length -ne [long]$file.bytes -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne [string]$file.sha256) { throw "Approved Python wheel changed: $name" }
}
$actualWheels = @(Get-ChildItem -LiteralPath $wheelhouseRoot -File)
if ($actualWheels.Count -ne $manifestNames.Count) { throw "Python wheelhouse contains an unapproved or missing file." }
Write-Host "Dependency lock approval passed." -ForegroundColor Green
