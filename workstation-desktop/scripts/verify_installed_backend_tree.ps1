[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet("nsis", "msi")][string]$InstallerKind,
    [Parameter(Mandatory = $true)][string]$InstalledAppRoot,
    [Parameter(Mandatory = $true)][string]$CandidateManifest,
    [Parameter(Mandatory = $true)][string]$EvidencePath
)

$ErrorActionPreference = "Stop"
$installedRoot = (Resolve-Path -LiteralPath $InstalledAppRoot).Path
$candidatePath = (Resolve-Path -LiteralPath $CandidateManifest).Path
$candidate = Get-Content -LiteralPath $candidatePath -Encoding UTF8 -Raw | ConvertFrom-Json
$backendTree = $candidate.source.backend_tree
if ([string]$backendTree.tree_sha256 -notmatch '^[0-9A-Fa-f]{64}$') { throw "Candidate backend tree hash is missing." }

$backendExecutables = @(Get-ChildItem -LiteralPath $installedRoot -Filter "medical-ai-local-backend.exe" -File -Recurse -Force)
if ($backendExecutables.Count -ne 1) { throw "Expected one installed backend executable; found $($backendExecutables.Count)." }
$installedBackendRoot = $backendExecutables[0].Directory.FullName
$marker = "medical-ai-local-backend/"
$expected = @{}
foreach ($record in @($backendTree.files)) {
    $path = ([string]$record.path).Replace('\', '/')
    $index = $path.IndexOf($marker, [StringComparison]::OrdinalIgnoreCase)
    if ($index -lt 0) { throw "Candidate backend record is outside the backend directory: $path" }
    $relative = $path.Substring($index + $marker.Length)
    if ($expected.ContainsKey($relative)) { throw "Duplicate candidate backend path: $relative" }
    $expected[$relative] = $record
}

$actualFiles = @(Get-ChildItem -LiteralPath $installedBackendRoot -File -Recurse -Force)
if ($actualFiles.Count -ne $expected.Count) { throw "Installed backend file count differs from the candidate: installed=$($actualFiles.Count), candidate=$($expected.Count)" }
$forbiddenPattern = '(^|[\\/])(?:PyQt[56]|PySide[26]|streamlit)([\\/]|$)|Qt[56][A-Za-z0-9_-]*\.dll$|(?:PyQt[56]_sip|shiboken[26])|(^|[\\/])sip(?:\.pyd|[\\/])|(^|[\\/])qt\.conf$|(^|[\\/])(?:platforms|imageformats|styles|translations)[\\/]q[^\\/]*\.(?:dll|qm)$|exam_context\.sqlite3$'
foreach ($file in @(Get-ChildItem -LiteralPath $installedRoot -File -Recurse -Force)) {
    $installRelative = $file.FullName.Substring($installedRoot.Length).TrimStart('\').Replace('\', '/')
    if ($installRelative -match $forbiddenPattern) { throw "Forbidden dependency or patient database entered the installation tree: $installRelative" }
}
foreach ($file in $actualFiles) {
    $relative = $file.FullName.Substring($installedBackendRoot.Length).TrimStart('\').Replace('\', '/')
    if ($relative -match $forbiddenPattern) { throw "Forbidden dependency or runtime data entered the installed backend: $relative" }
    if (-not $expected.ContainsKey($relative)) { throw "Unapproved file entered the installed backend: $relative" }
    $record = $expected[$relative]
    if ($file.Length -ne [long]$record.bytes -or (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ne [string]$record.sha256) {
        throw "Installed backend file differs from the release candidate: $relative"
    }
}

$evidenceDirectory = Split-Path -Parent ([IO.Path]::GetFullPath($EvidencePath))
New-Item -ItemType Directory -Path $evidenceDirectory -Force | Out-Null
$installerHash = if ($InstallerKind -eq "nsis") { [string]$candidate.installers.nsis.sha256 } else { [string]$candidate.installers.msi.sha256 }
$lines = @(
    "CHECK_ID=${InstallerKind}_backend_tree",
    "STATUS=PASSED",
    "RELEASE_ID=$($candidate.build_id)",
    "NSIS_SHA256=$($candidate.installers.nsis.sha256)",
    "INSTALLER_KIND=$InstallerKind",
    "INSTALLER_SHA256=$installerHash",
    "BACKEND_TREE_SHA256=$($backendTree.tree_sha256)",
    "INSTALLED_FILE_COUNT=$($actualFiles.Count)",
    "COMMAND_EXIT_CODE=0",
    "OBSERVED_AT=$([DateTimeOffset]::Now.ToString('o'))"
)
[IO.File]::WriteAllLines([IO.Path]::GetFullPath($EvidencePath), $lines, (New-Object Text.UTF8Encoding($true)))
Write-Host "Installed $InstallerKind backend tree matches the release candidate." -ForegroundColor Green
