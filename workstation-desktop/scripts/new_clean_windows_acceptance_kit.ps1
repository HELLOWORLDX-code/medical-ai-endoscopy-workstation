[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$CandidateManifest = "",
    [string]$OutputRoot = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = [IO.Path]::GetFullPath((Split-Path -Parent $DesktopRoot))
if (-not $CandidateManifest) { $CandidateManifest = Join-Path $DesktopRoot "acceptance\release-candidate.json" }
if (-not (Test-Path -LiteralPath $CandidateManifest -PathType Leaf)) { throw "Release candidate manifest is missing: $CandidateManifest" }
$candidate = Get-Content -LiteralPath $CandidateManifest -Encoding UTF8 -Raw | ConvertFrom-Json
if ([string]$candidate.release_channel -ne "production") { throw "Only a production candidate can be placed in a clean Windows acceptance kit." }
if ([string]::IsNullOrWhiteSpace([string]$candidate.build_id)) { throw "Candidate build ID is missing." }
& (Join-Path $PSScriptRoot "test_release_candidate_freshness.ps1") -DesktopRoot $DesktopRoot -CandidateManifest $CandidateManifest
if ($LASTEXITCODE -ne 0) { throw "Release candidate freshness verification failed." }

if (-not $OutputRoot) { $OutputRoot = Join-Path $DesktopRoot ("acceptance\kits\" + [string]$candidate.build_id) }
$OutputRoot = [IO.Path]::GetFullPath($OutputRoot)
if (Test-Path -LiteralPath $OutputRoot) { throw "Refusing to overwrite an existing acceptance kit: $OutputRoot" }
New-Item -ItemType Directory -Path $OutputRoot | Out-Null

function Copy-KitFile([string]$Source, [string]$RelativeDestination) {
    if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) { throw "Acceptance kit input is missing: $Source" }
    $destination = Join-Path $OutputRoot $RelativeDestination
    $parent = Split-Path -Parent $destination
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent | Out-Null }
    Copy-Item -LiteralPath $Source -Destination $destination
}

foreach ($kind in @("nsis", "msi")) {
    $record = $candidate.installers.$kind
    $source = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot (([string]$record.path) -replace '/', '\')))
    if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -ne [string]$record.sha256) { throw "Candidate $kind installer hash mismatch." }
    Copy-KitFile $source ("installers\" + (Split-Path -Leaf $source))
}
Copy-KitFile $CandidateManifest "release-candidate.json"
Copy-KitFile (Join-Path $DesktopRoot "acceptance\evidence-template.json") "evidence-template.json"
Copy-KitFile (Join-Path $DesktopRoot "acceptance\CLEAN_WINDOWS_ACCEPTANCE.md") "clean-windows-acceptance.md"
Copy-KitFile (Join-Path $PSScriptRoot "get_clean_windows_host_preflight.ps1") "scripts\get_clean_windows_host_preflight.ps1"
Copy-KitFile (Join-Path $PSScriptRoot "verify_acceptance_kit.ps1") "scripts\verify_acceptance_kit.ps1"
foreach ($fixture in @(Get-ChildItem -LiteralPath (Join-Path $DesktopRoot "acceptance\fixtures") -File | Where-Object { $_.Extension -in @('.jpg','.jpeg','.png','.pdf','.mp4') })) {
    Copy-KitFile $fixture.FullName ("fixtures\" + $fixture.Name)
}

$records = @()
foreach ($file in @(Get-ChildItem -LiteralPath $OutputRoot -File -Recurse | Sort-Object FullName)) {
    $records += ,[ordered]@{ path = $file.FullName.Substring($OutputRoot.Length).TrimStart('\').Replace('\', '/'); sha256 = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash; bytes = $file.Length }
}
$kitManifest = [ordered]@{
    schema_version = 1
    purpose = "independent clean Windows acceptance; no patient data"
    created_at = [DateTimeOffset]::Now.ToString("o")
    build_id = [string]$candidate.build_id
    release_candidate_sha256 = (Get-FileHash -LiteralPath $CandidateManifest -Algorithm SHA256).Hash
    status = "unaccepted"
    warning = "This kit does not prove acceptance. Complete all evidence checks on an independent clean Windows machine."
    files = $records
}
$kitManifest | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $OutputRoot "kit-manifest.json") -Encoding UTF8
Write-Host "Clean Windows acceptance kit created: $OutputRoot" -ForegroundColor Green
Write-Host "Status remains unaccepted until independent evidence is completed and verified." -ForegroundColor Yellow
