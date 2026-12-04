[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$Python = "",
    [string]$OutputFile = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = [IO.Path]::GetFullPath((Split-Path -Parent $DesktopRoot))
$AcceptanceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance"))
if (-not $OutputFile) { $OutputFile = Join-Path $AcceptanceRoot "lock-review-pending-current.json" }
$OutputFile = [IO.Path]::GetFullPath($OutputFile)
$acceptanceBoundary = $AcceptanceRoot.TrimEnd('\') + '\'
if (-not $OutputFile.StartsWith($acceptanceBoundary, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Dependency review snapshots may only be written below the acceptance directory."
}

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

Assert-NoReparsePoints $AcceptanceRoot $WorkspaceRoot "Acceptance directory"
Assert-NoReparsePoints (Split-Path -Parent $OutputFile) $AcceptanceRoot "Dependency review output directory"

function Get-RelativeWorkspacePath([string]$Path) {
    $fullPath = [IO.Path]::GetFullPath($Path)
    $boundary = $WorkspaceRoot.TrimEnd('\') + '\'
    if (-not $fullPath.StartsWith($boundary, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Dependency input is outside the workspace: $Path"
    }
    return $fullPath.Substring($boundary.Length).Replace('\', '/')
}

function Get-CommandVersion([string]$FilePath, [string[]]$Arguments) {
    try {
        return ((& $FilePath @Arguments 2>&1 | Select-Object -First 1) -join "").Trim()
    }
    catch {
        return "unavailable"
    }
}

function Resolve-Python([string]$RequestedPython) {
    $candidates = @(
        $RequestedPython,
        $env:WORKSTATION_APPROVED_PYTHON,
        $env:WORKSTATION_BUILD_PYTHON,
        (Join-Path $DesktopRoot ".build\isolated-release\python310\Scripts\python.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python310\python.exe"),
        (Join-Path $WorkspaceRoot ".venv\Scripts\python.exe"),
        (Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe")
    )
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pythonCommand) { $candidates += $pythonCommand.Source }
    foreach ($candidate in @($candidates | Select-Object -Unique)) {
        if (-not $candidate -or -not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
        $version = Get-CommandVersion $candidate @("--version")
        if ($version -match '^Python\s+\d+\.\d+\.\d+') { return $candidate }
    }
    return $null
}

$approvalPath = Join-Path $AcceptanceRoot "lock-approval.json"
if (-not (Test-Path -LiteralPath $approvalPath -PathType Leaf)) {
    throw "Dependency approval record is missing: $approvalPath"
}
$approval = Get-Content -LiteralPath $approvalPath -Encoding UTF8 -Raw | ConvertFrom-Json
$inputs = @(
    [ordered]@{ name = "package_lock"; path = (Join-Path $DesktopRoot "package-lock.json"); approved_property = "package_lock_sha256" },
    [ordered]@{ name = "cargo_lock"; path = (Join-Path $DesktopRoot "src-tauri\Cargo.lock"); approved_property = "cargo_lock_sha256" },
    [ordered]@{ name = "python_build_requirements"; path = (Join-Path $WorkspaceRoot "backend_api\requirements-windows-build.txt"); approved_property = "python_build_requirements_sha256" },
    [ordered]@{ name = "python_legacy_lock"; path = (Join-Path $WorkspaceRoot "EndoscopyAI_Software\requirements-lock-win-py310.txt"); approved_property = "python_legacy_lock_sha256" },
    [ordered]@{ name = "python_runtime_lock"; path = (Join-Path $WorkspaceRoot "backend_api\requirements-tauri-backend-win-py310.txt"); approved_property = "python_runtime_lock_sha256" },
    [ordered]@{ name = "python_wheelhouse_manifest"; path = (Join-Path $AcceptanceRoot "python-wheelhouse-manifest.json"); approved_property = "python_wheelhouse_manifest_sha256" }
)

$records = @()
foreach ($input in $inputs) {
    Assert-NoReparsePoints $input.path $WorkspaceRoot "Dependency input $($input.name)"
    $exists = Test-Path -LiteralPath $input.path -PathType Leaf
    $currentHash = if ($exists) { (Get-FileHash -LiteralPath $input.path -Algorithm SHA256).Hash } else { $null }
    $approvedHash = [string]$approval.($input.approved_property)
    $records += [ordered]@{
        name = $input.name
        path = Get-RelativeWorkspacePath $input.path
        exists = $exists
        current_sha256 = $currentHash
        approved_sha256 = $approvedHash
        matches_approved = $exists -and $approvedHash -match "^[0-9A-Fa-f]{64}$" -and $currentHash -eq $approvedHash
    }
}

$resolvedPython = Resolve-Python $Python
$observedToolVersions = [ordered]@{
    node = Get-CommandVersion "node.exe" @("--version")
    npm = Get-CommandVersion "npm.cmd" @("--version")
    cargo = Get-CommandVersion "cargo.exe" @("--version")
    rustc = Get-CommandVersion "rustc.exe" @("--version")
    python = if ($resolvedPython) { Get-CommandVersion $resolvedPython @("--version") } else { "unavailable" }
    pip = if ($resolvedPython) { Get-CommandVersion $resolvedPython @("-m", "pip", "--version") } else { "unavailable" }
}
$approvedToolVersions = [ordered]@{
    node = [string]$approval.node_version
    npm = [string]$approval.npm_version
    cargo = [string]$approval.cargo_version
    rustc = [string]$approval.rustc_version
    python = [string]$approval.python_version
    pip = [string]$approval.pip_version
}
$toolMismatches = @()
foreach ($name in @("node", "npm", "cargo", "rustc", "python")) {
    if ([string]$observedToolVersions.$name -ne [string]$approvedToolVersions.$name) { $toolMismatches += $name }
}
if ([string]$observedToolVersions.pip -notmatch '^pip\s+([0-9]+(?:\.[0-9]+){1,3})\b' -or
    [string]$approvedToolVersions.pip -notmatch '^pip\s+([0-9]+(?:\.[0-9]+){1,3})\b') {
    $toolMismatches += "pip"
} else {
    $observedPip = ([regex]::Match([string]$observedToolVersions.pip, '^pip\s+([0-9]+(?:\.[0-9]+){1,3})\b')).Groups[1].Value
    $approvedPip = ([regex]::Match([string]$approvedToolVersions.pip, '^pip\s+([0-9]+(?:\.[0-9]+){1,3})\b')).Groups[1].Value
    if ($observedPip -ne $approvedPip) { $toolMismatches += "pip" }
}
$changed = @($records | Where-Object { -not $_.matches_approved })
$result = [ordered]@{
    schema_version = 1
    status = "pending_human_review"
    is_approval = $false
    generated_at = [DateTimeOffset]::Now.ToString("o")
    purpose = "Records the current dependency-lock state for review; this file never grants approval."
    previous_approval = [ordered]@{
        status = [string]$approval.status
        reviewer = [string]$approval.reviewer
        reviewed_at = [string]$approval.reviewed_at
    }
    approved_tool_versions = $approvedToolVersions
    observed_tool_versions = $observedToolVersions
    observed_tool_versions_match_approval = $toolMismatches.Count -eq 0
    tool_version_mismatches = $toolMismatches
    inputs = $records
    changed_input_count = $changed.Count
    changed_inputs = @($changed | ForEach-Object { $_.name })
    required_action = "A human reviewer must inspect the lock changes and explicitly update lock-approval.json before release."
}

$parent = Split-Path -Parent $OutputFile
if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
    New-Item -ItemType Directory -Path $parent | Out-Null
}
Assert-NoReparsePoints $parent $AcceptanceRoot "Dependency review output directory"
if (Test-Path -LiteralPath $OutputFile) {
    Assert-NoReparsePoints $OutputFile $AcceptanceRoot "Dependency review output file"
}
$temporaryOutput = Join-Path $parent (".{0}.{1}.tmp" -f [IO.Path]::GetFileName($OutputFile), [Guid]::NewGuid().ToString("N"))
$backupOutput = Join-Path $parent (".{0}.{1}.bak" -f [IO.Path]::GetFileName($OutputFile), [Guid]::NewGuid().ToString("N"))
try {
    $result | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $temporaryOutput -Encoding UTF8
    Assert-NoReparsePoints $temporaryOutput $AcceptanceRoot "Dependency review temporary output"
    if (Test-Path -LiteralPath $OutputFile -PathType Leaf) {
        [IO.File]::Replace($temporaryOutput, $OutputFile, $backupOutput, $true)
    } else {
        [IO.File]::Move($temporaryOutput, $OutputFile)
    }
}
finally {
    if (Test-Path -LiteralPath $temporaryOutput -PathType Leaf) { Remove-Item -LiteralPath $temporaryOutput -Force }
    if (Test-Path -LiteralPath $backupOutput -PathType Leaf) { Remove-Item -LiteralPath $backupOutput -Force }
}
Write-Host "Pending dependency review snapshot written: $OutputFile" -ForegroundColor Yellow
Write-Host "Changed dependency inputs: $($changed.Count). This output is not an approval." -ForegroundColor Yellow
