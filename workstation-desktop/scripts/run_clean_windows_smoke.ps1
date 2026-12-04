[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$EndoscopyImage,
    [Parameter(Mandatory = $true)][string]$ReportImage,
    [Parameter(Mandatory = $true)][string]$ReportPdf,
    [Parameter(Mandatory = $true)][string]$ExpectedReportImageRule,
    [Parameter(Mandatory = $true)][string]$ExpectedReportPdfRule,
    [Parameter(Mandatory = $true)][string]$Tester,
    [Parameter(Mandatory = $true)][string]$WindowsInstallDate,
    [Parameter(Mandatory = $true)][switch]$ConfirmDeidentifiedSamples,
    [string]$BootstrapPython = "python",
    [string]$SignToolPath = "",
    [string]$SigningCertificateThumbprint = "",
    [string]$TimestampServer = ""
)

$ErrorActionPreference = "Stop"
$DesktopRoot = Split-Path -Parent $PSScriptRoot
$evidenceRoot = Join-Path $DesktopRoot "acceptance\evidence"
$screenshotRoot = Join-Path $DesktopRoot "acceptance\screenshots"
$candidate = Join-Path $DesktopRoot "acceptance\release-candidate.json"
$backend = Join-Path $DesktopRoot "src-tauri\resources\backend\medical-ai-local-backend"
$evidenceFile = Join-Path $DesktopRoot "acceptance\evidence.json"
if ((Test-Path -LiteralPath $candidate) -or (Test-Path -LiteralPath $evidenceFile)) { throw "A previous release candidate or evidence record exists. Use a fresh source copy for each acceptance run." }
if (Test-Path -LiteralPath $evidenceRoot) {
    if (@(Get-ChildItem -LiteralPath $evidenceRoot -Force).Count -gt 0) { throw "Acceptance evidence directory must start empty for a new release candidate." }
}
if (Test-Path -LiteralPath $screenshotRoot) {
    if (@(Get-ChildItem -LiteralPath $screenshotRoot -Force).Count -gt 0) { throw "Acceptance screenshot directory must start empty for a new release candidate." }
}

& (Join-Path $PSScriptRoot "build_release_on_clean_windows.ps1") -DesktopRoot $DesktopRoot -BootstrapPython $BootstrapPython -ReleaseChannel production -SignToolPath $SignToolPath -SigningCertificateThumbprint $SigningCertificateThumbprint -TimestampServer $TimestampServer
foreach ($path in @($candidate, (Join-Path $backend "medical-ai-local-backend.exe"))) { if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Release smoke input is missing after build: $path" } }
$candidateRecord = Get-Content -LiteralPath $candidate -Encoding UTF8 -Raw | ConvertFrom-Json
$idleEvidenceLog = Join-Path $evidenceRoot "backend_idle_no_model_load--backend.log"
& (Join-Path $PSScriptRoot "test_packaged_backend_startup.ps1") `
    -BackendFolder $backend `
    -EvidenceRoot (Join-Path $evidenceRoot "backend-idle-private") `
    -EvidenceLog $idleEvidenceLog `
    -ReleaseId ([string]$candidateRecord.build_id) `
    -NsisSha256 ([string]$candidateRecord.installers.nsis.sha256) `
    -CleanupEvidenceRoot

& (Join-Path $PSScriptRoot "test_packaged_backend_ai.ps1") `
    -BackendFolder $backend `
    -EndoscopyImage $EndoscopyImage `
    -ReportImage $ReportImage `
    -ReportPdf $ReportPdf `
    -ExpectedReportImageRule $ExpectedReportImageRule `
    -ExpectedReportPdfRule $ExpectedReportPdfRule `
    -EvidenceRoot $evidenceRoot `
    -CandidateManifest $candidate `
    -ConfirmDeidentifiedSamples

& (Join-Path $PSScriptRoot "capture_tauri_visual_acceptance.ps1") `
    -DesktopRoot $DesktopRoot `
    -CandidateManifest $candidate

& (Join-Path $PSScriptRoot "test_cloud_ai_release_contract.ps1") `
    -DesktopRoot $DesktopRoot `
    -CandidateManifest $candidate `
    -EvidenceLog (Join-Path $evidenceRoot "cloud_ai_optional_service--contract.log")

& (Join-Path $PSScriptRoot "initialize_release_evidence.ps1") `
    -Tester $Tester `
    -WindowsInstallDate $WindowsInstallDate `
    -DesktopRoot $DesktopRoot `
    -CandidateManifest $candidate `
    -EvidenceFile $evidenceFile

Write-Host "Clean build, packaged AI/OCR smoke, and Tauri visual acceptance completed." -ForegroundColor Green
Write-Host "All remaining installation, report, video, privacy and uninstall checks are still pending." -ForegroundColor Yellow
