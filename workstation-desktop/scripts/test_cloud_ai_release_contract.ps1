[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [Parameter(Mandatory = $true)][string]$CandidateManifest,
    [Parameter(Mandatory = $true)][string]$EvidenceLog
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
$candidatePath = [IO.Path]::GetFullPath($CandidateManifest)
$evidencePath = [IO.Path]::GetFullPath($EvidenceLog)
$evidenceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\evidence")).TrimEnd('\') + '\'
if (-not $evidencePath.StartsWith($evidenceRoot, [StringComparison]::OrdinalIgnoreCase)) { throw "Cloud AI evidence must stay inside the acceptance evidence directory." }
if (Test-Path -LiteralPath $evidencePath) { throw "Refusing to overwrite cloud AI acceptance evidence: $evidencePath" }
if (-not (Test-Path -LiteralPath $candidatePath -PathType Leaf)) { throw "Release candidate manifest is missing." }

$candidate = Get-Content -LiteralPath $candidatePath -Encoding UTF8 -Raw | ConvertFrom-Json
$nsisPath = Join-Path $WorkspaceRoot ([string]$candidate.installers.nsis.path).Replace('/', '\')
if (-not (Test-Path -LiteralPath $nsisPath -PathType Leaf)) { throw "Candidate NSIS installer is missing." }
$nsisHash = (Get-FileHash -LiteralPath $nsisPath -Algorithm SHA256).Hash
if ($nsisHash -ne [string]$candidate.installers.nsis.sha256) { throw "Candidate NSIS hash changed before cloud AI acceptance." }

Push-Location $DesktopRoot
try {
    & npm.cmd run contracts:cloud-ai
    if ($LASTEXITCODE -ne 0) { throw "Cloud AI source contract failed during release acceptance." }
    & cargo test --manifest-path (Join-Path $DesktopRoot "src-tauri\Cargo.toml")
    if ($LASTEXITCODE -ne 0) { throw "Tauri cloud credential and request-boundary tests failed during release acceptance." }
    $python = Join-Path $DesktopRoot ".build\isolated-release\python310\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Bundled Python runtime is missing for cloud AI audit tests." }
    $previousPythonPath = $env:PYTHONPATH
    try {
        $env:PYTHONPATH = $WorkspaceRoot
        & $python -m unittest backend_api.tests.test_external_ai_audit_contract
        if ($LASTEXITCODE -ne 0) { throw "Cloud AI structured-audit regression tests failed during release acceptance." }
    }
    finally {
        if ($null -eq $previousPythonPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue }
        else { $env:PYTHONPATH = $previousPythonPath }
    }
}
finally {
    Pop-Location
}

$distRoot = Join-Path $DesktopRoot "dist"
$desktopExe = Join-Path $DesktopRoot "src-tauri\target\release\medical-ai-workstation.exe"
foreach ($path in @($distRoot, $desktopExe)) {
    if (-not (Test-Path -LiteralPath $path)) { throw "Cloud AI packaged acceptance input is missing: $path" }
}
$distText = (Get-ChildItem -LiteralPath $distRoot -File -Recurse | Where-Object { $_.Extension -in @('.js', '.html', '.css') } | ForEach-Object { Get-Content -LiteralPath $_.FullName -Encoding UTF8 -Raw }) -join "`n"
if ($distText -match '(?<![A-Za-z0-9])sk-[A-Za-z0-9]{20,}') { throw "An API credential-like value entered the frontend bundle." }
foreach ($required in @('deepseek-v4-flash', 'qwen-plus', 'glm-4.7-flash', 'cloud_ai_credential_status', 'cloud_ai_credential_save', 'cloud_ai_credential_delete', 'cloud_ai_test_connection', 'cloud_ai_assist_report')) {
    if (-not $distText.Contains($required)) { throw "Cloud AI control is missing from the frontend bundle: $required" }
}

New-Item -ItemType Directory -Path (Split-Path -Parent $evidencePath) -Force | Out-Null
@(
    "CHECK_ID=cloud_ai_optional_service"
    "STATUS=PASSED"
    "RELEASE_ID=$($candidate.build_id)"
    "NSIS_SHA256=$nsisHash"
    "COMMAND_EXIT_CODE=0"
    "OBSERVED_AT=$([DateTimeOffset]::Now.ToString('o'))"
    "DEFAULT_STATE=UNCONFIGURED"
    "API_KEY_STORAGE=WINDOWS_CREDENTIAL_MANAGER_OPT_IN"
    "TEMPORARY_API_KEY_STORAGE=PROCESS_MEMORY_ONLY"
    "API_KEY_BROWSER_STORAGE=DISABLED"
    "API_KEY_CLINICAL_DATABASE=DISABLED"
    "CREDENTIAL_PROVIDER_SCOPE=ENFORCED"
    "CREDENTIAL_CUSTOM_ENDPOINT_SCOPE=ENFORCED"
    "CREDENTIAL_ROUND_TRIP=PASSED"
    "OUTBOUND_MEDIA=AUTO_UPLOAD_DISABLED"
    "PER_REQUEST_CONFIRMATION=REQUIRED"
    "PROVIDER_ALLOWLIST=PASSED"
    "RUST_ENDPOINT_ALLOWLIST=PASSED"
    "RUST_MODEL_ALLOWLIST=PASSED"
    "MEDICAL_BOUNDARY_FILTER=PASSED"
    "MANDATORY_MEDICAL_NOTICE=ENFORCED_BY_RUST"
    "STRUCTURED_DRAFT_AUDIT=PASSED"
    "DOCTOR_ADOPTION_AUDIT=PASSED"
    "REVIEW_QUOTE_BINDING=PASSED"
) | Set-Content -LiteralPath $evidencePath -Encoding UTF8

Write-Host "Cloud AI optional-service release contract passed." -ForegroundColor Green
