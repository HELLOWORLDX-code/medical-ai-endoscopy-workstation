[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
if (-not $Python) {
    $pythonCandidates = @(
        $env:WORKSTATION_RELEASE_PYTHON,
        $env:WORKSTATION_RULE_GATE_PYTHON,
        $env:WORKSTATION_TEST_PYTHON,
        (Join-Path $DesktopRoot ".build\isolated-release\python310\Scripts\python.exe"),
        (Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python310\python.exe"),
        (Join-Path $WorkspaceRoot ".venv\Scripts\python.exe")
    )
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pythonCommand) { $pythonCandidates += $pythonCommand.Source }
    foreach ($candidate in @($pythonCandidates | Select-Object -Unique)) {
        if (-not $candidate -or -not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
        $previousErrorPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            & $candidate -c "import numpy; from PIL import Image" *> $null
            if ($LASTEXITCODE -eq 0) {
                $Python = [IO.Path]::GetFullPath($candidate)
                break
            }
        }
        catch {}
        finally { $ErrorActionPreference = $previousErrorPreference }
    }
}
if (-not $Python) { throw "A Python runtime with NumPy and Pillow is required for the release security contract." }
$buildScript = Join-Path $DesktopRoot "scripts\build_release_on_clean_windows.ps1"
$manifestScript = Join-Path $DesktopRoot "scripts\create_release_candidate_manifest.ps1"
$environmentVerifier = Join-Path $DesktopRoot "scripts\verify_build_environment_integrity.ps1"
$identityVerifier = Join-Path $DesktopRoot "scripts\verify_installer_binary_identity.ps1"
$evidenceVerifier = Join-Path $DesktopRoot "scripts\verify_release_evidence.ps1"
$evidenceTemplate = Join-Path $DesktopRoot "acceptance\evidence-template.json"
$cloudAiAcceptance = Join-Path $DesktopRoot "scripts\test_cloud_ai_release_contract.ps1"
$cleanSmoke = Join-Path $DesktopRoot "scripts\run_clean_windows_smoke.ps1"
$freshnessVerifier = Join-Path $DesktopRoot "scripts\test_release_candidate_freshness.ps1"
$kitBuilder = Join-Path $DesktopRoot "scripts\new_clean_windows_acceptance_kit.ps1"
$kitVerifier = Join-Path $DesktopRoot "scripts\verify_acceptance_kit.ps1"
$hostPreflight = Join-Path $DesktopRoot "scripts\get_clean_windows_host_preflight.ps1"
$uniqueCandidateVerifier = Join-Path $DesktopRoot "scripts\verify_unique_release_candidate.ps1"
$uniqueCandidateContract = Join-Path $DesktopRoot "scripts\test_unique_release_candidate_contract.ps1"
$reportRuleContract = Join-Path $DesktopRoot "scripts\test_report_rule_evaluation_contract.ps1"
$reportRuleEvaluator = Join-Path (Split-Path -Parent $DesktopRoot) "tools\evaluate_report_rules.py"

foreach ($path in @($buildScript, $manifestScript, $environmentVerifier, $identityVerifier, $evidenceVerifier, $cloudAiAcceptance, $cleanSmoke, $freshnessVerifier, $kitBuilder, $kitVerifier, $hostPreflight, $uniqueCandidateVerifier, $uniqueCandidateContract, $reportRuleContract)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Release security contract input is missing: $path" }
    $parseErrors = $null
    [Management.Automation.Language.Parser]::ParseFile((Resolve-Path -LiteralPath $path), [ref]$null, [ref]$parseErrors) | Out-Null
    if ($parseErrors.Count) { throw ("PowerShell parse failed for {0}: {1}" -f $path, ($parseErrors.Message -join '; ')) }
}

$buildSource = Get-Content -LiteralPath $buildScript -Encoding UTF8 -Raw
foreach ($needle in @("verify_build_environment_integrity.ps1", "-RequireProtectedHost", "contracts:cloud-ai", "contracts:cloud-context", "contracts:batch-analysis", "contracts:case-state", "contracts:medical-scope", "contracts:medical-record", "contracts:report-rules-sidecar", "test_report_rule_evaluation_contract.ps1", "verify_unique_release_candidate.ps1")) {
    if (-not $buildSource.Contains($needle)) { throw "Protected-host release gate is missing: $needle" }
}

function Assert-CleanBuildDeliveryWiring([string]$Source) {
    foreach ($needle in @(
        '$deliveryParent = Join-Path $DesktopRoot "release"',
        '$DeliveryRoot = Join-Path $deliveryParent "windows-installer"',
        '$deliveryStagingRoot = Join-Path $deliveryParent (".windows-installer.staging-"',
        'Copy-Item -LiteralPath $deliverySourcePath -Destination $stagedDeliveryPath',
        '[IO.Directory]::Move($deliveryStagingRoot, $DeliveryRoot)',
        '-DeliveryRoot $DeliveryRoot'
    )) {
        if (-not $Source.Contains($needle)) { throw "Clean build dedicated-delivery wiring is missing: $needle" }
    }
    foreach ($forbidden in @('-DeliveryRoot $WorkspaceRoot', '$DeliveryRoot = $WorkspaceRoot')) {
        if ($Source.Contains($forbidden)) { throw "Clean build can still verify the whole workspace as its delivery root: $forbidden" }
    }
    if ([regex]::Matches($Source, '(?m)^\$DeliveryRoot\s*=').Count -ne 1) { throw "Clean build must assign DeliveryRoot exactly once." }
    if ([regex]::Matches($Source, [regex]::Escape('[IO.Directory]::Move($deliveryStagingRoot, $DeliveryRoot)')).Count -ne 1) { throw "Clean build must atomically publish the dedicated delivery exactly once." }
    if ([regex]::Matches($Source, [regex]::Escape('-DeliveryRoot $DeliveryRoot')).Count -ne 1) { throw "Clean build must pass the dedicated delivery to the verifier exactly once." }
    $copyIndex = $Source.IndexOf('Copy-Item -LiteralPath $deliverySourcePath -Destination $stagedDeliveryPath', [StringComparison]::Ordinal)
    $publishIndex = $Source.IndexOf('[IO.Directory]::Move($deliveryStagingRoot, $DeliveryRoot)', [StringComparison]::Ordinal)
    $verifyIndex = $Source.IndexOf('-DeliveryRoot $DeliveryRoot', [StringComparison]::Ordinal)
    if ($copyIndex -lt 0 -or $publishIndex -le $copyIndex -or $verifyIndex -le $publishIndex) { throw "Clean build must stage, atomically publish, and then verify the dedicated delivery in that order." }
}

function Invoke-ExpectedWiringFailure([scriptblock]$Action, [string]$Label) {
    $failed = $false
    try { & $Action } catch { $failed = $true; Write-Host "PASS: $Label ($($_.Exception.Message))" -ForegroundColor Green }
    if (-not $failed) { throw "Expected clean-build wiring rejection did not occur: $Label" }
}

function Assert-OfflineCargoReleaseWiring([string]$Source) {
    foreach ($needle in @(
        '$seedCargoRegistry = Join-Path $env:USERPROFILE ".cargo\registry"',
        'Copy-Item -LiteralPath $seedCargoRegistry -Destination (Join-Path $isolatedCargoHome "registry") -Recurse',
        '$env:CARGO_HOME = $isolatedCargoHome',
        '$env:CARGO_NET_OFFLINE = "true"',
        'Remove-Item Env:CARGO_NET_OFFLINE -ErrorAction SilentlyContinue'
    )) {
        if (-not $Source.Contains($needle)) { throw "Clean release offline Cargo wiring is missing: $needle" }
    }
    $seedIndex = $Source.IndexOf('$seedCargoRegistry =', [StringComparison]::Ordinal)
    $copyIndex = $Source.IndexOf('Copy-Item -LiteralPath $seedCargoRegistry', [StringComparison]::Ordinal)
    $homeIndex = $Source.IndexOf('$env:CARGO_HOME = $isolatedCargoHome', [StringComparison]::Ordinal)
    $offlineIndex = $Source.IndexOf('$env:CARGO_NET_OFFLINE = "true"', [StringComparison]::Ordinal)
    $cleanupIndex = $Source.IndexOf('Remove-Item Env:CARGO_NET_OFFLINE -ErrorAction SilentlyContinue', [StringComparison]::Ordinal)
    if ($seedIndex -lt 0 -or $copyIndex -le $seedIndex -or $homeIndex -le $copyIndex -or $offlineIndex -le $homeIndex -or $cleanupIndex -le $offlineIndex) {
        throw "Clean release offline Cargo wiring must seed, isolate, force offline mode, and then clear the process setting in order."
    }
}

Assert-CleanBuildDeliveryWiring $buildSource
Write-Host "PASS: actual clean-build script atomically publishes and verifies the dedicated installer delivery." -ForegroundColor Green
Assert-OfflineCargoReleaseWiring $buildSource
Write-Host "PASS: actual clean-build script seeds an isolated Cargo cache and forces locked offline compilation." -ForegroundColor Green
$onlineCargoMutation = $buildSource.Replace('$env:CARGO_NET_OFFLINE = "true"', '$env:CARGO_NET_OFFLINE = "false"')
if ($onlineCargoMutation -ceq $buildSource) { throw "Unable to create the Cargo offline-mode negative wiring mutation." }
Invoke-ExpectedWiringFailure { Assert-OfflineCargoReleaseWiring $onlineCargoMutation } "online Cargo release mode rejected"
$missingCargoCleanupMutation = $buildSource.Replace('Remove-Item Env:CARGO_NET_OFFLINE -ErrorAction SilentlyContinue', '# removed Cargo offline cleanup')
if ($missingCargoCleanupMutation -ceq $buildSource) { throw "Unable to create the Cargo cleanup negative wiring mutation." }
Invoke-ExpectedWiringFailure { Assert-OfflineCargoReleaseWiring $missingCargoCleanupMutation } "missing Cargo offline cleanup rejected"
$workspaceDeliveryMutation = $buildSource.Replace('$DeliveryRoot = Join-Path $deliveryParent "windows-installer"', '$DeliveryRoot = $WorkspaceRoot')
if ($workspaceDeliveryMutation -ceq $buildSource) { throw "Unable to create the DeliveryRoot negative wiring mutation." }
Invoke-ExpectedWiringFailure { Assert-CleanBuildDeliveryWiring $workspaceDeliveryMutation } "WorkspaceRoot delivery assignment rejected"
$workspaceVerifierMutation = $buildSource.Replace('-DeliveryRoot $DeliveryRoot', '-DeliveryRoot $WorkspaceRoot')
if ($workspaceVerifierMutation -ceq $buildSource) { throw "Unable to create the verifier-argument negative wiring mutation." }
Invoke-ExpectedWiringFailure { Assert-CleanBuildDeliveryWiring $workspaceVerifierMutation } "WorkspaceRoot verifier argument rejected"
$nonAtomicPublishMutation = $buildSource.Replace('[IO.Directory]::Move($deliveryStagingRoot, $DeliveryRoot)', 'Copy-Item -LiteralPath $deliveryStagingRoot -Destination $DeliveryRoot -Recurse')
if ($nonAtomicPublishMutation -ceq $buildSource) { throw "Unable to create the atomic-publication negative wiring mutation." }
Invoke-ExpectedWiringFailure { Assert-CleanBuildDeliveryWiring $nonAtomicPublishMutation } "non-atomic delivery publication rejected"

$uniqueVerifierSource = Get-Content -LiteralPath $uniqueCandidateVerifier -Encoding UTF8 -Raw
foreach ($needle in @(
    '$OfficialDeliveryRoot = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot "workstation-desktop\release\windows-installer"))',
    'if (-not $DeliveryRoot) { $DeliveryRoot = $OfficialDeliveryRoot }',
    'Official release verification requires the dedicated installer delivery directory'
)) {
    if (-not $uniqueVerifierSource.Contains($needle)) { throw "Official unique-candidate delivery enforcement is missing: $needle" }
}
if ($uniqueVerifierSource.Contains('if (-not $DeliveryRoot) { $DeliveryRoot = $WorkspaceRoot }')) { throw "Unique-candidate verifier still defaults delivery to the whole workspace." }
$backendBuildSource = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\build_local_backend.ps1") -Encoding UTF8 -Raw
foreach ($needle in @('YOLO_AUTOINSTALL = "false"', 'PIP_NO_INDEX = "1"', 'HF_HUB_OFFLINE = "1"')) {
    if (-not $backendBuildSource.Contains($needle)) { throw "Backend packaging can still mutate locked dependencies or reach the network: $needle" }
}
$cloudAiVerifier = Join-Path $DesktopRoot "scripts\verify_cloud_ai_contract.mjs"
if (-not (Test-Path -LiteralPath $cloudAiVerifier -PathType Leaf)) { throw "Cloud AI release contract verifier is missing." }
$formalWorkflowSource = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\test_backend_formal_workflows.ps1") -Encoding UTF8 -Raw
foreach ($module in @(
    "backend_api.tests.test_external_ai_audit_contract",
    "backend_api.tests.test_ocr_mode_contract",
    "backend_api.tests.test_legacy_ocr_fixture_contract",
    "backend_api.tests.test_structured_medical_facts_contract"
)) {
    if (-not $formalWorkflowSource.Contains($module)) { throw "Formal backend workflow tests omit the required module: $module" }
}
foreach ($module in @("tests.test_rule_engine_measurement_contract", "tests.test_rule_engine_clinical_facts")) {
    if (-not $buildSource.Contains($module)) { throw "Clean release build omits the required rule-engine module: $module" }
}
$packagePath = Join-Path $DesktopRoot "package.json"
$packageSource = Get-Content -LiteralPath $packagePath -Encoding UTF8 -Raw
$package = $packageSource | ConvertFrom-Json
$expectedReportRuleCommand = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/test_report_rule_evaluation_contract.ps1"
if ([string]$package.scripts.'contracts:report-rules' -cne $expectedReportRuleCommand) {
    throw "package.json does not bind contracts:report-rules to the audited verifier."
}
$expectedOcrRenderCommand = "node scripts/verify_ocr_structured_render_runtime.mjs"
if ([string]$package.scripts.'contracts:ocr-render' -cne $expectedOcrRenderCommand) {
    throw "package.json does not bind contracts:ocr-render to the real React rendering verifier."
}
if (-not [string]$package.scripts.'contracts:medical-record'.Contains("contracts:ocr-render")) {
    throw "contracts:medical-record must include the real React OCR rendering verifier."
}
if (-not (Test-Path -LiteralPath (Join-Path $DesktopRoot "scripts\verify_ocr_structured_render_runtime.mjs") -PathType Leaf)) {
    throw "The real React OCR rendering verifier is missing."
}
$clinicalFactsIndex = $buildSource.IndexOf("tests.test_rule_engine_clinical_facts", [StringComparison]::Ordinal)
$reportRuleGateIndex = $buildSource.IndexOf("test_report_rule_evaluation_contract.ps1", [StringComparison]::Ordinal)
if ($clinicalFactsIndex -lt 0 -or $reportRuleGateIndex -le $clinicalFactsIndex) {
    throw "Clean release build must run clinical-facts tests before the fixed report-rule matrix gate."
}
if (-not (Test-Path -LiteralPath $reportRuleEvaluator -PathType Leaf)) { throw "Report-rule evaluator is missing." }
$evaluatorSource = Get-Content -LiteralPath $reportRuleEvaluator -Encoding UTF8 -Raw
foreach ($needle in @("REQUIRED_BUILTIN_ENGINE_COUNTS", "legacy_ocr_report", "desktop_core_rule_engine", "matrix_contract", "passed_acceptance")) {
    if (-not $evaluatorSource.Contains($needle)) { throw "Report-rule evaluator lacks independent-engine enforcement: $needle" }
}
& $reportRuleContract -DesktopRoot $DesktopRoot -Python $Python
if ($LASTEXITCODE -ne 0) { throw "Independent report-rule release contract failed." }
Push-Location $DesktopRoot
try { & npm.cmd run contracts:cloud-ai; $cloudAiExitCode = $LASTEXITCODE }
finally { Pop-Location }
if ($cloudAiExitCode -ne 0) { throw "Cloud AI release contract failed." }
Push-Location $DesktopRoot
try { & npm.cmd run contracts:cloud-context; $cloudContextExitCode = $LASTEXITCODE }
finally { Pop-Location }
if ($cloudContextExitCode -ne 0) { throw "Cloud AI multi-source context runtime contract failed." }
Push-Location $DesktopRoot
try { & npm.cmd run contracts:batch-analysis; $batchAnalysisExitCode = $LASTEXITCODE }
finally { Pop-Location }
if ($batchAnalysisExitCode -ne 0) { throw "Batch analysis release contract failed." }
Push-Location $DesktopRoot
try { & npm.cmd run contracts:case-state; $caseStateExitCode = $LASTEXITCODE }
finally { Pop-Location }
if ($caseStateExitCode -ne 0) { throw "Case state synchronization release contract failed." }
Push-Location $DesktopRoot
try { & npm.cmd run contracts:medical-scope; $medicalScopeExitCode = $LASTEXITCODE }
finally { Pop-Location }
if ($medicalScopeExitCode -ne 0) { throw "Medical model-scope release contract failed." }
Push-Location $DesktopRoot
try { & npm.cmd run contracts:medical-record; $medicalRecordExitCode = $LASTEXITCODE }
finally { Pop-Location }
if ($medicalRecordExitCode -ne 0) { throw "Doctor review state and structured medical-record release contract failed." }
Push-Location $DesktopRoot
try { & npm.cmd run contracts:report-rules-sidecar; $reportRulesSidecarExitCode = $LASTEXITCODE }
finally { Pop-Location }
if ($reportRulesSidecarExitCode -ne 0) { throw "Packaged report-rules sidecar release contract failed." }
& $uniqueCandidateContract
if ($LASTEXITCODE -ne 0) { throw "Unique release candidate contract failed." }
$cleanSmokeSource = Get-Content -LiteralPath $cleanSmoke -Encoding UTF8 -Raw
if (-not $cleanSmokeSource.Contains("test_cloud_ai_release_contract.ps1")) { throw "Clean Windows smoke does not generate cloud AI acceptance evidence." }
$initializeEvidenceSource = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\initialize_release_evidence.ps1") -Encoding UTF8 -Raw
foreach ($source in @($initializeEvidenceSource, (Get-Content -LiteralPath $evidenceVerifier -Encoding UTF8 -Raw))) {
    if (-not $source.Contains("test_release_candidate_freshness.ps1")) { throw "Release evidence can bypass candidate freshness verification." }
}
$kitBuilderSource = Get-Content -LiteralPath $kitBuilder -Encoding UTF8 -Raw
foreach ($needle in @('release_channel -ne "production"', 'test_release_candidate_freshness.ps1', 'status = "unaccepted"')) {
    if (-not $kitBuilderSource.Contains($needle)) { throw "Clean Windows acceptance kit safety gate is missing: $needle" }
}

$template = Get-Content -LiteralPath $evidenceTemplate -Encoding UTF8 -Raw | ConvertFrom-Json
$evidenceSource = Get-Content -LiteralPath $evidenceVerifier -Encoding UTF8 -Raw
$requirementsStart = $evidenceSource.IndexOf('$evidenceRequirements = @{')
$requirementsEnd = $evidenceSource.IndexOf("`n}", $requirementsStart)
if ($requirementsStart -lt 0 -or $requirementsEnd -lt 0) { throw "Unable to locate release evidence requirements." }
$requirementsBlock = $evidenceSource.Substring($requirementsStart, $requirementsEnd - $requirementsStart)
$requiredChecks = @([regex]::Matches($requirementsBlock, '\b([a-z][a-z0-9_]+)\s*=\s*@\(') | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique)
$templateChecks = @($template.checks.PSObject.Properties.Name | Sort-Object -Unique)
$drift = @(Compare-Object $requiredChecks $templateChecks)
if ($drift.Count) { throw "Release evidence template and verifier requirements have drifted: $($drift | Out-String)" }
foreach ($requiredCheck in @("visual_workstation", "cloud_ai_optional_service")) {
    if ($requiredCheck -notin $requiredChecks) { throw "Mandatory release evidence check is missing: $requiredCheck" }
}
$manifestSource = Get-Content -LiteralPath $manifestScript -Encoding UTF8 -Raw
foreach ($needle in @("verify_installer_binary_identity.ps1", "NSIS ProductName", "NSIS FileDescription", "NSIS ProductVersion", '__pycache__', '.pyc')) {
    if (-not $manifestSource.Contains($needle)) { throw "Installer identity release gate is missing: $needle" }
}

& $environmentVerifier
try {
    & $identityVerifier -InstallerPath "$env:WINDIR\System32\notepad.exe" -DesktopRoot $DesktopRoot
    throw "The negative installer identity contract unexpectedly passed."
} catch {
    if ($_.Exception.Message -eq "The negative installer identity contract unexpectedly passed.") { throw }
}

$builtApplication = Join-Path $DesktopRoot "src-tauri\target\release\medical-ai-workstation.exe"
if (Test-Path -LiteralPath $builtApplication -PathType Leaf) {
    & $identityVerifier -InstallerPath $builtApplication -DesktopRoot $DesktopRoot
}

Write-Host "Release security contracts passed." -ForegroundColor Green
