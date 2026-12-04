[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [Parameter(Mandatory = $true)][string]$CandidateManifest,
    [Parameter(Mandatory = $true)][string]$EvidenceLog
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$candidatePath = [IO.Path]::GetFullPath($CandidateManifest)
$evidencePath = [IO.Path]::GetFullPath($EvidenceLog)
$evidenceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\evidence")).TrimEnd('\') + '\'
if (-not $evidencePath.StartsWith($evidenceRoot, [StringComparison]::OrdinalIgnoreCase)) { throw "DeepSeek evidence must stay inside the acceptance evidence directory." }
if (Test-Path -LiteralPath $evidencePath) { throw "Refusing to overwrite DeepSeek acceptance evidence: $evidencePath" }
if (-not (Test-Path -LiteralPath $candidatePath -PathType Leaf)) { throw "Release candidate manifest is missing." }

$candidate = Get-Content -LiteralPath $candidatePath -Encoding UTF8 -Raw | ConvertFrom-Json
$nsisPath = Join-Path (Split-Path -Parent $DesktopRoot) ([string]$candidate.installers.nsis.path).Replace('/', '\')
if (-not (Test-Path -LiteralPath $nsisPath -PathType Leaf)) { throw "Candidate NSIS installer is missing." }
$nsisHash = (Get-FileHash -LiteralPath $nsisPath -Algorithm SHA256).Hash
if ($nsisHash -ne [string]$candidate.installers.nsis.sha256) { throw "Candidate NSIS hash changed before DeepSeek acceptance." }

Push-Location $DesktopRoot
try {
    & npm.cmd run contracts:deepseek
    if ($LASTEXITCODE -ne 0) { throw "DeepSeek source contract failed during release acceptance." }
    $python = Join-Path $DesktopRoot ".build\isolated-release\python310\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Bundled Python runtime is missing for DeepSeek audit tests." }
    & $python -m unittest backend_api.tests.test_external_ai_audit_contract
    if ($LASTEXITCODE -ne 0) { throw "DeepSeek structured-audit regression tests failed during release acceptance." }
} finally {
    Pop-Location
}

$distRoot = Join-Path $DesktopRoot "dist"
$desktopExe = Join-Path $DesktopRoot "src-tauri\target\release\medical-ai-workstation.exe"
foreach ($path in @($distRoot, $desktopExe)) {
    if (-not (Test-Path -LiteralPath $path)) { throw "DeepSeek packaged acceptance input is missing: $path" }
}
$distText = (Get-ChildItem -LiteralPath $distRoot -File -Recurse | Where-Object { $_.Extension -in @('.js', '.html', '.css') } | ForEach-Object { Get-Content -LiteralPath $_.FullName -Encoding UTF8 -Raw }) -join "`n"
foreach ($forbidden in @('localStorage.setItem', 'sessionStorage.setItem', 'sk-valid-test-key')) {
    if ($distText.Contains($forbidden)) { throw "Forbidden API credential persistence or test key marker entered the frontend bundle: $forbidden" }
}
foreach ($required in @('DeepSeek API', 'deepseek-v4-flash', 'deepseek_test_connection')) {
    if (-not $distText.Contains($required)) { throw "DeepSeek privacy notice is missing from the frontend bundle: $required" }
}

New-Item -ItemType Directory -Path (Split-Path -Parent $evidencePath) -Force | Out-Null
@(
    "CHECK_ID=deepseek_optional_service"
    "STATUS=PASSED"
    "RELEASE_ID=$($candidate.build_id)"
    "NSIS_SHA256=$nsisHash"
    "COMMAND_EXIT_CODE=0"
    "OBSERVED_AT=$([DateTimeOffset]::Now.ToString('o'))"
    "DEFAULT_STATE=UNCONFIGURED"
    "API_KEY_STORAGE=MEMORY_ONLY"
    "OUTBOUND_MEDIA=AUTO_UPLOAD_DISABLED"
    "PER_REQUEST_CONFIRMATION=REQUIRED"
    "RUST_ENDPOINT_ALLOWLIST=PASSED"
    "RUST_MODEL_ALLOWLIST=PASSED"
    "MEDICAL_BOUNDARY_FILTER=PASSED"
    "MANDATORY_MEDICAL_NOTICE=ENFORCED_BY_RUST"
    "STRUCTURED_DRAFT_AUDIT=PASSED"
    "DOCTOR_ADOPTION_AUDIT=PASSED"
    "REVIEW_QUOTE_BINDING=PASSED"
) | Set-Content -LiteralPath $evidencePath -Encoding UTF8

Write-Host "DeepSeek optional-service release contract passed." -ForegroundColor Green
