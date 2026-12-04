[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Tester,
    [Parameter(Mandatory = $true)][string]$WindowsInstallDate,
    [string]$DesktopRoot = "",
    [string]$CandidateManifest = "",
    [string]$EvidenceFile = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
if ($DesktopRoot -ne [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))) { throw "Release evidence must be initialized from the official workstation desktop root." }
if (-not $CandidateManifest) { $CandidateManifest = Join-Path $DesktopRoot "acceptance\release-candidate.json" }
if (-not $EvidenceFile) { $EvidenceFile = Join-Path $DesktopRoot "acceptance\evidence.json" }
$OfficialEvidenceFile = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\evidence.json"))
if ([IO.Path]::GetFullPath($EvidenceFile) -ne $OfficialEvidenceFile) { throw "Release evidence only writes the official acceptance\\evidence.json record." }
$EvidenceFile = $OfficialEvidenceFile
$templatePath = Join-Path $DesktopRoot "acceptance\evidence-template.json"
foreach ($path in @($templatePath, $CandidateManifest)) { if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Release evidence input is missing: $path" } }
if ([IO.Path]::GetFullPath($CandidateManifest) -ne [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\release-candidate.json"))) { throw "Release evidence only accepts the official release-candidate.json record." }
if (Test-Path -LiteralPath $EvidenceFile) { throw "Refusing to overwrite an existing release evidence record: $EvidenceFile" }
if ([string]::IsNullOrWhiteSpace($Tester) -or $Tester -match "tester name") { throw "A real acceptance tester name is required." }
try { $installedAt = [DateTimeOffset]::Parse($WindowsInstallDate) } catch { throw "WindowsInstallDate must be an ISO-8601 timestamp." }
if ($installedAt -gt [DateTimeOffset]::Now) { throw "WindowsInstallDate cannot be in the future." }

function One-File([string]$Root, [string]$Filter, [string]$Label) {
    $items = @(Get-ChildItem -LiteralPath $Root -Filter $Filter -File -Recurse -ErrorAction SilentlyContinue)
    if ($items.Count -ne 1) { throw "Expected exactly one $Label under $Root; found $($items.Count)." }
    return $items[0]
}

function Relative-ToDesktop([string]$Path) {
    $root = [IO.Path]::GetFullPath($DesktopRoot).TrimEnd('\') + '\'
    $resolved = [IO.Path]::GetFullPath($Path)
    if (-not $resolved.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { throw "Release artifact is outside the desktop project: $resolved" }
    return $resolved.Substring($root.Length).Replace('\', '/')
}

function Assert-NoReparsePoints([string]$Path, [string]$AllowedRoot, [string]$Label) {
    $root = [IO.Path]::GetFullPath($AllowedRoot).TrimEnd('\')
    $resolved = [IO.Path]::GetFullPath($Path)
    $prefix = $root + '\'
    if ($resolved -ne $root -and -not $resolved.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { throw "$Label escaped its approved directory: $resolved" }
    $current = $root
    foreach ($segment in ($resolved.Substring($root.Length).TrimStart('\') -split '[\\/]')) {
        if ([string]::IsNullOrWhiteSpace($segment)) { continue }
        $current = Join-Path $current $segment
        if (-not (Test-Path -LiteralPath $current)) { break }
        $item = Get-Item -LiteralPath $current -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "$Label must not traverse a symbolic link, junction, or other reparse point: $current" }
    }
}

function Read-ExactLogMarkers([string]$Path, [string]$CheckName) {
    $markers = @{}
    foreach ($line in @(Get-Content -LiteralPath $Path -Encoding UTF8)) {
        if ($line -match '^([A-Z][A-Z0-9_]*)=(.*)$') {
            $name = [string]$Matches[1]
            if ($markers.ContainsKey($name)) { throw "Automated evidence log contains a duplicate marker: $CheckName/$name" }
            $markers[$name] = [string]$Matches[2]
        }
    }
    return $markers
}

function Assert-ExactLogMarker([hashtable]$Markers, [string]$Name, [string]$Expected, [string]$CheckName) {
    if (-not $Markers.ContainsKey($Name) -or [string]$Markers[$Name] -ne $Expected) { throw "Required automated evidence log is not bound to this candidate: $CheckName/$Name" }
}

$candidatePath = (Resolve-Path -LiteralPath $CandidateManifest).Path
Assert-NoReparsePoints $candidatePath $DesktopRoot "Release candidate"
Assert-NoReparsePoints (Split-Path -Parent $EvidenceFile) $DesktopRoot "Release evidence directory"
& (Join-Path $PSScriptRoot "test_release_candidate_freshness.ps1") -DesktopRoot $DesktopRoot -CandidateManifest $candidatePath
if ($LASTEXITCODE -ne 0) { throw "Release evidence cannot be initialized for a stale candidate." }
$candidate = Get-Content -LiteralPath $candidatePath -Encoding UTF8 -Raw | ConvertFrom-Json
try { $candidateGeneratedAt = [DateTimeOffset]::Parse([string]$candidate.generated_at) } catch { throw "Release candidate generated_at is invalid." }
if ([string]$candidate.release_channel -ne "production" -or [string]::IsNullOrWhiteSpace([string]$candidate.build_id) -or [string]$candidate.installers.nsis.sha256 -notmatch '^[0-9A-Fa-f]{64}$') {
    throw "Release evidence initialization requires an official production candidate with a bound release ID and NSIS SHA-256."
}
$screenshotRoot = Join-Path $DesktopRoot "acceptance\screenshots"
foreach ($resolution in @("1366x768", "1920x1080", "2560x1440")) {
    $screenshot = Join-Path $screenshotRoot ($resolution + ".png")
    if (-not (Test-Path -LiteralPath $screenshot -PathType Leaf)) { throw "Required UI screenshot is missing: $screenshot" }
    if ((Get-Item -LiteralPath $screenshot).LastWriteTimeUtc -lt $candidateGeneratedAt.UtcDateTime) {
        throw "Required UI screenshot predates this release candidate and cannot be reused: $screenshot"
    }
}
$bundleRoot = Join-Path $DesktopRoot "src-tauri\target\release\bundle"
$nsis = One-File (Join-Path $bundleRoot "nsis") "*.exe" "NSIS installer"
$msi = One-File (Join-Path $bundleRoot "msi") "*.msi" "MSI installer"
if ((Get-FileHash -LiteralPath $nsis.FullName -Algorithm SHA256).Hash -ne [string]$candidate.installers.nsis.sha256 -or (Get-FileHash -LiteralPath $msi.FullName -Algorithm SHA256).Hash -ne [string]$candidate.installers.msi.sha256) {
    throw "Installer files do not match the release candidate manifest."
}

$evidence = Get-Content -LiteralPath $templatePath -Encoding UTF8 -Raw | ConvertFrom-Json
$evidence.machine = [string]$env:COMPUTERNAME
$evidence.windows_version = [Environment]::OSVersion.VersionString
$evidence.windows_install_date = $installedAt.ToString("o")
$evidence.tested_at = [DateTimeOffset]::Now.ToString("o")
$evidence.tester = $Tester.Trim()
$evidence.release.version = [string]$candidate.version
$evidence.release.architecture = [string]$candidate.architecture
$evidence.release.identifier = [string]$candidate.identifier
$evidence.release.release_id = [string]$candidate.build_id
$evidence.release.candidate_manifest.path = Relative-ToDesktop $candidatePath
$evidence.release.candidate_manifest.sha256 = (Get-FileHash -LiteralPath $candidatePath -Algorithm SHA256).Hash
$evidence.release.nsis_installer.path = Relative-ToDesktop $nsis.FullName
$evidence.release.nsis_installer.sha256 = (Get-FileHash -LiteralPath $nsis.FullName -Algorithm SHA256).Hash
$evidence.release.msi_installer.path = Relative-ToDesktop $msi.FullName
$evidence.release.msi_installer.sha256 = (Get-FileHash -LiteralPath $msi.FullName -Algorithm SHA256).Hash

$requiredAutomatedChecks = @("react_build", "tauri_startup", "visual_workstation", "backend_idle_no_model_load")
foreach ($checkProperty in @($evidence.checks.PSObject.Properties)) {
    $check = $checkProperty.Value
    $check.status = "pending"
    foreach ($artifact in @($check.evidence)) {
        $relative = [string]$artifact.path
        if ([IO.Path]::IsPathRooted($relative)) { throw "Evidence template contains an absolute path: $relative" }
        $path = [IO.Path]::GetFullPath((Join-Path $DesktopRoot $relative))
        $allowedEvidenceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\evidence")).TrimEnd('\') + '\'
        if (-not $path.StartsWith($allowedEvidenceRoot, [StringComparison]::OrdinalIgnoreCase)) { throw "Evidence template path escaped the dedicated evidence directory: $relative" }
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            if ((Get-Item -LiteralPath $path).LastWriteTimeUtc -lt $candidateGeneratedAt.UtcDateTime) { throw "Evidence predates this release candidate and cannot be reused: $relative" }
            $artifact.sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
        }
        elseif ($requiredAutomatedChecks -contains [string]$checkProperty.Name) {
            throw "Required automated acceptance evidence is missing: $relative"
        }
    }
}

foreach ($checkName in @("react_build", "tauri_startup", "backend_idle_no_model_load")) {
    $check = $evidence.checks.$checkName
    foreach ($artifact in @($check.evidence)) {
        $path = [IO.Path]::GetFullPath((Join-Path $DesktopRoot ([string]$artifact.path)))
        $markers = Read-ExactLogMarkers $path $checkName
        Assert-ExactLogMarker $markers "CHECK_ID" $checkName $checkName
        Assert-ExactLogMarker $markers "STATUS" "PASSED" $checkName
        Assert-ExactLogMarker $markers "RELEASE_ID" ([string]$candidate.build_id) $checkName
        Assert-ExactLogMarker $markers "NSIS_SHA256" ([string]$candidate.installers.nsis.sha256) $checkName
        Assert-ExactLogMarker $markers "COMMAND_EXIT_CODE" "0" $checkName
        if (-not $markers.ContainsKey("OBSERVED_AT") -or [string]::IsNullOrWhiteSpace([string]$markers["OBSERVED_AT"])) { throw "Required automated evidence log is missing OBSERVED_AT: $checkName" }
    }
}

$temporary = "$EvidenceFile.tmp"
$evidence | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $temporary -Encoding UTF8
Move-Item -LiteralPath $temporary -Destination $EvidenceFile
Write-Host "Release evidence record initialized with all checks pending: $EvidenceFile" -ForegroundColor Green
Write-Host "Review each real test and change only verified checks from pending to passed." -ForegroundColor Yellow
