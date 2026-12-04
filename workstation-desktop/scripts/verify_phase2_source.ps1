[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$DesktopRoot = Split-Path -Parent $PSScriptRoot
$WorkspaceRoot = Split-Path -Parent $DesktopRoot

$required = @(
    "src-tauri\src\main.rs",
    "src-tauri\Cargo.toml",
    "src-tauri\tauri.conf.json",
    "src-tauri\capabilities\default.json",
    "src\App.tsx",
    "src\lib\local-api.ts",
    "src\lib\native-file-picker.ts",
    "src\lib\analysis-presentation.ts",
    "scripts\verify_phase2_ast.mjs",
    "scripts\build_local_backend.ps1",
    "scripts\audit_database_protection.py",
    "scripts\test_packaged_backend_startup.ps1",
    "scripts\test_packaged_backend_ai.ps1",
    "scripts\test_backend_formal_workflows.ps1",
    "scripts\initialize_release_evidence.ps1",
    "scripts\finalize_release_evidence.ps1",
    "scripts\refresh_release_evidence_hashes.ps1",
    "scripts\run_clean_windows_smoke.ps1",
    "scripts\capture_tauri_visual_acceptance.ps1",
    "scripts\verify_installed_backend_tree.ps1",
    "scripts\prepare_desktop_build.ps1",
    "scripts\create_release_candidate_manifest.ps1",
    "scripts\prepare_dependency_locks.ps1",
    "scripts\verify_dependency_lock_approval.ps1",
    "scripts\build_release_on_clean_windows.ps1",
    "scripts\verify_windows_installer_contract.ps1",
    "src-tauri\windows\installer-hooks.nsh",
    "WINDOWS_PACKAGING.md",
    "..\backend_api\desktop_server_entry.py",
    "..\backend_api\requirements-windows-build.txt",
    "..\backend_api\requirements-tauri-backend-win-py310.txt",
    "..\backend_api\legacy_bridge.py",
    "..\backend_api\run.py",
    "..\backend_api\jobs.py",
    "..\backend_api\document_export.py",
    "..\backend_api\video_service.py",
    "..\backend_api\public_errors.py",
    "..\backend_api\fixtures\legacy_image_result_observed.json",
    "..\backend_api\fixtures\legacy_ocr_failure_observed.json",
    "..\backend_api\fixtures\legacy_ocr_success_observed_sanitized.json",
    "..\backend_api\tests\test_legacy_ocr_fixture_contract.py",
    "..\backend_api\tests\test_local_only_contract.py",
    "..\backend_api\tests\model_load_guard.py",
    "..\EndoscopyAI_Software\core\safety_guard.py",
    "..\EndoscopyAI_Software\core\data_protection.py",
    "..\EndoscopyAI_Software\tests\test_data_protection.py"
)
foreach ($relative in $required) {
    $path = Join-Path $DesktopRoot $relative
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Missing phase-two source file: $path"
    }
}

$ocrSuccessFixture = Get-Content -LiteralPath (Join-Path $DesktopRoot "..\backend_api\fixtures\legacy_ocr_success_observed_sanitized.json") -Encoding UTF8 -Raw | ConvertFrom-Json
if (-not ($ocrSuccessFixture.ocr_success -is [bool]) -or $ocrSuccessFixture.ocr_success -ne $true) { throw "Sanitized successful OCR fixture must represent a successful legacy result." }
if (-not ($ocrSuccessFixture.fields -is [pscustomobject]) -or -not ($ocrSuccessFixture.extracted_terms -is [pscustomobject]) -or -not ($ocrSuccessFixture.negated_terms -is [pscustomobject]) -or -not ($ocrSuccessFixture.case_evidence -is [pscustomobject])) {
    throw "Sanitized successful OCR fixture must preserve object-shaped legacy sections."
}
foreach ($field in @("姓名", "年龄", "检查项目", "检查所见", "诊断意见", "病理结果", "HP结果", "原始建议")) {
    $property = $ocrSuccessFixture.fields.PSObject.Properties[$field]
    if ($null -eq $property -or -not ($property.Value -is [string])) { throw "Sanitized successful OCR fixture is missing string field: $field" }
}
foreach ($field in @("locations", "sizes", "grades", "actions", "counts")) {
    $property = $ocrSuccessFixture.case_evidence.PSObject.Properties[$field]
    if ($null -eq $property -or -not ($property.Value -is [System.Array])) { throw "Sanitized successful OCR fixture is missing array evidence field: $field" }
}
if (-not ($ocrSuccessFixture.report_suggestion -is [System.Array]) -or $ocrSuccessFixture.report_suggestion.Count -lt 1 -or $ocrSuccessFixture.report_suggestion[-1] -ne "AI结果仅供医生复核参考，不作为独立诊断结论。" -or $ocrSuccessFixture.disclaimer -ne "AI结果仅供医生复核参考，不作为独立诊断结论。") {
    throw "Sanitized successful OCR fixture must preserve the mandatory medical notice."
}
if ($ocrSuccessFixture.source -notmatch '^C:\\sanitized\\' -or $ocrSuccessFixture.json_path -notmatch '^C:\\sanitized\\' -or -not ([string]$ocrSuccessFixture.fixture_note).Contains("does not define clinical guidance")) {
    throw "Sanitized successful OCR fixture must retain only sanitized paths and a non-clinical boundary notice."
}
$ocrFixtureTest = Get-Content -LiteralPath (Join-Path $DesktopRoot "..\backend_api\tests\test_legacy_ocr_fixture_contract.py") -Encoding UTF8 -Raw
foreach ($needle in @("normalize_ocr_result", "without_model_loading", "isinstance", "检查所见", "诊断意见", "原始建议", "error_details", "manual_corrected", "C:\\sanitized\\")) {
    if (-not $ocrFixtureTest.Contains($needle)) { throw "Successful OCR fixture adapter test is incomplete: $needle" }
}

$localOnlyTest = Get-Content -LiteralPath (Join-Path $DesktopRoot "..\backend_api\tests\test_local_only_contract.py") -Encoding UTF8 -Raw
foreach ($needle in @("LOCAL_BACKEND_HOST", "build_server_config", "create_app", "app.openapi_url", "CORSMiddleware", "allow_origins", "allow_origin_regex", "cold_start_probe", "blocked_roots", "core.inference_engine", "core.ocr_engine", "fromlist", "sys.modules", '"-I"', "subprocess.run", "import requests", "import httpx", "import openai", "import deepseek", 'const LOCAL_API_BASE = "/api/v1"', "baseUrl?:", "this.baseUrl", "grant_selected_media", 'if __name__ == "__main__":')) {
    if (-not $localOnlyTest.Contains($needle)) { throw "Local-only privacy regression test is incomplete: $needle" }
}

$packageJson = Get-Content -LiteralPath (Join-Path $DesktopRoot "package.json") -Encoding UTF8 -Raw
if (-not $packageJson.Contains('"contracts:phase2:ast": "node scripts/verify_phase2_ast.mjs"')) {
    throw "TypeScript AST contract npm script is missing."
}
$releaseBuilder = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\build_release_on_clean_windows.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("npm.cmd run contracts:phase2:ast", "TypeScript AST contract validation failed")) {
    if (-not $releaseBuilder.Contains($needle)) { throw "Clean Windows release must execute the TypeScript AST contract: $needle" }
}

$backendBuild = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\build_local_backend.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("--collect-all pymupdf", "--collect-all docx", "--collect-all cv2", "--collect-all PIL")) {
    if (-not $backendBuild.Contains($needle)) { throw "Formal document packaging invariant missing: $needle" }
}
foreach ($needle in @("--clean", "3.10|64bit", "WORKSTATION_BUILD_PYTHON", "import cv2, fastapi, fitz, paddleocr, torch, ultralytics, uvicorn")) {
    if (-not $backendBuild.Contains($needle)) { throw "Reproducible backend builder invariant missing: $needle" }
}
foreach ($needle in @('$MetadataCode', 'DEP_SPECS', '--collect-data", "paddlex', '--collect-binaries", "paddle', '--collect-all", "paddleocr', '--copy-metadata', '--runtime-hook', 'preload_torch.py', 'test_packaged_backend_startup.ps1')) {
    if (-not $backendBuild.Contains($needle)) { throw "Proven Paddle/Torch packaging invariant missing: $needle" }
}
$backendStartupTest = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\test_packaged_backend_startup.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("data_at_rest_protection", "data_protection_verified", "windows_user_dpapi_v1", "ENDOSCOPY_AI_REQUIRE_DATA_PROTECTION")) {
    if (-not $backendStartupTest.Contains($needle)) { throw "Packaged backend data-protection gate is incomplete: $needle" }
}
foreach ($needle in @('WORKSTATION_API_READY_FILE', 'WORKSTATION_API_READY_NONCE', '[Guid]::NewGuid()', 'medical-ai-local-backend.exe', '/api/v1/health', 'ready.pid', 'instance_nonce', 'model_loaded', 'PSObject.Properties', 'backend_idle_no_model_load', 'CleanupEvidenceRoot', 'Stop-Process -Id $process.Id', 'could not be stopped', 'still exists after cleanup')) {
    if (-not $backendStartupTest.Contains($needle)) { throw "Packaged backend cold-start test invariant missing: $needle" }
}
$backendAiTest = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\test_packaged_backend_ai.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("ConfirmDeidentifiedSamples", "ExpectedReportImageRule", "ExpectedReportPdfRule", "candidate.source.backend_tree.files", "AI acceptance backend differs from the release candidate", "Get-FileHash", "ExpectedMediaKind", "ReportImage must be a real report image", "/api/v1/media/grants", '/api/v1/analysis/$route/jobs', '/api/v1/analysis/jobs/$TaskId', "CancellationGraceSeconds", "did not reach a terminal state after cancellation", "model_versions", "current_best", "polyp_specialist_v23", "v15_residue_specialist", "matched_rule_ids", "exact expected clinical rule", "semantically identical suggestion lists", "sample =", "task_id =", "Assert-NoSensitiveValue", "absolute local path", "mandatory medical notice", "task-artifacts", "analysisPassed", 'Remove-Item -LiteralPath $runtimeRoot -Recurse -Force')) {
    if (-not $backendAiTest.Contains($needle)) { throw "Packaged AI/OCR acceptance invariant missing: $needle" }
}
$smokeRunner = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\run_clean_windows_smoke.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("build_release_on_clean_windows.ps1", "test_packaged_backend_startup.ps1", "backend_idle_no_model_load", "test_packaged_backend_ai.ps1", "capture_tauri_visual_acceptance.ps1", "initialize_release_evidence.ps1", "ConfirmDeidentifiedSamples", "Acceptance evidence directory must start empty", "Acceptance screenshot directory must start empty", "All remaining installation, report, video, privacy and uninstall checks are still pending")) {
    if (-not $smokeRunner.Contains($needle)) { throw "One-command clean Windows smoke invariant missing: $needle" }
}
if (-not $smokeRunner.Contains("-ReleaseChannel production")) { throw "Clean Windows acceptance must build the signed production release channel." }
foreach ($needle in @("SignToolPath", "SigningCertificateThumbprint", "TimestampServer")) {
    if (-not $smokeRunner.Contains($needle)) { throw "Production smoke signing input missing: $needle" }
}
if ($smokeRunner.Contains('$LASTEXITCODE')) { throw "PowerShell child scripts must propagate terminating errors instead of reusing LASTEXITCODE." }
$visualAcceptance = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\capture_tauri_visual_acceptance.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("npm.cmd", "tauri", "dev", "ui:audit", "OfficialCandidateManifest", "Assert-NoReparsePoints", "Find-VisibleTauriWindow", "MainWindowHandle", "Assert-ScreenshotDimensions", "Publish-AcceptanceLogs", "Publish-VisualEvidenceArtifacts", "Assert-CandidateDirectoryRecord", "frontend_source_tree", "frontend_dist_tree", "tauri_launcher_source_tree", "1366x768", "1920x1080", "2560x1440", "taskkill.exe", '$tauriProcess.Refresh()', 'Get-Process -Id $processId -ErrorAction SilentlyContinue', "react_build--build.log", "tauri_startup--startup.log", "visual_workstation--native-window.png", "Private visual acceptance directory still exists")) {
    if (-not $visualAcceptance.Contains($needle)) { throw "Tauri visual acceptance invariant missing: $needle" }
}
$uiAudit = Get-Content -LiteralPath (Join-Path $DesktopRoot "..\skills\medical-workstation-frontend\scripts\ui_audit.js") -Encoding UTF8 -Raw
if (-not $uiAudit.Contains("fullPage: false")) { throw "Visual acceptance screenshots must use exact viewport dimensions, not full-page capture." }
$evidenceInitializer = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\initialize_release_evidence.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("evidence-template.json", "release-candidate.json", "official workstation desktop root", "official release-candidate.json", "official acceptance\\evidence.json", "production candidate", "Assert-NoReparsePoints", "Read-ExactLogMarkers", "Assert-ExactLogMarker", "Installer files do not match", 'status = "pending"', "Refusing to overwrite", "dedicated evidence directory", "Evidence predates this release candidate", "Required UI screenshot is missing", "Required UI screenshot predates", "requiredAutomatedChecks", "Required automated acceptance evidence is missing", "Required automated evidence log is not bound", "1366x768", "1920x1080", "2560x1440", "Get-FileHash")) {
    if (-not $evidenceInitializer.Contains($needle)) { throw "Fail-closed evidence initialization invariant missing: $needle" }
}
$evidenceFinalizer = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\finalize_release_evidence.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("ConfirmRealExecution", 'status = "passed"', "Get-FileHash", "Evidence artifact escaped", "Assert-PathHasNoReparsePoints", "File]::Replace", "verify_release_evidence.ps1", "verify_phase1_source.ps1", "verify_phase2_source.ps1", "verify_powershell_compat.ps1", "contracts:phase2:ast", "Refusing to overwrite")) {
    if (-not $evidenceFinalizer.Contains($needle)) { throw "Fail-closed evidence finalization invariant missing: $needle" }
}
$releaseVerifier = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\verify_release_evidence.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("Assert-NoReparsePoints", "ReparsePoint", "Current-TreeRecord", "OfficialEvidenceFile", "AllowStagedEvidence", "OfficialScreenshotRoot", "OfficialBundleRoot", "UI screenshot directory", "UI screenshot file")) {
    if (-not $releaseVerifier.Contains($needle)) { throw "Release evidence boundary invariant missing: $needle" }
}
$evidenceRefresher = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\refresh_release_evidence_hashes.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("dedicated evidence directory", "Get-FileHash", "check statuses were not changed")) {
    if (-not $evidenceRefresher.Contains($needle)) { throw "Evidence hash refresh invariant missing: $needle" }
}
$packageJsonSource = Get-Content -LiteralPath (Join-Path $DesktopRoot "package.json") -Encoding UTF8 -Raw
foreach ($needle in @('"release:smoke"', '"acceptance:ui"', '"evidence:refresh"')) { if (-not $packageJsonSource.Contains($needle)) { throw "Clean acceptance package command missing: $needle" } }
if ($backendStartupTest.Contains('/api/v1/analysis/image') -or $backendStartupTest.Contains('/api/v1/analysis/ocr')) {
    throw "Packaged backend cold-start gate must not load models or OCR during the build."
}
$desktopBuild = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\prepare_desktop_build.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("package-lock.json", "Cargo.lock", "build_local_backend.ps1", "exam_context.sqlite3", "npm run build")) {
    if (-not $desktopBuild.Contains($needle)) { throw "Desktop build gate invariant missing: $needle" }
}
foreach ($needle in @("WORKSTATION_CLEAN_RELEASE", "WORKSTATION_RELEASE_SESSION_ID", "The clean-release session file is missing", "session identity does not match", "session belongs to another machine", "allowed four-hour window", "Production Tauri builds must be started through", "verify_dependency_lock_approval.ps1", "forbiddenPackagedDependencyPattern", "PyQt[56]", "PySide[26]", "Qt[56]", "platforms|imageformats", "streamlit", "Refusing to reuse an existing packaged backend")) {
    if (-not $desktopBuild.Contains($needle)) { throw "Clean Tauri build isolation invariant missing: $needle" }
}
foreach ($needle in @('$StagedLegacyRoot', '$StagedRulesRoot', '$legacyFiles', 'core\data_protection.py', 'models\endoscopy_multiclass_current_best.pt', 'ocr_models\ocr_model_manifest.json', 'scripts\endoscopy_v24_ensemble_runtime.py')) {
    if (-not $backendBuild.Contains($needle)) { throw "Backend resource allowlist invariant missing: $needle" }
}
foreach ($needle in @("--hidden-import core.inference_engine", "--hidden-import core.ocr_engine", "--hidden-import core.exam_store", "--hidden-import core.data_protection", "--hidden-import core.clinical_report")) {
    if (-not $backendBuild.Contains($needle)) { throw "Explicit preserved-business hidden import missing: $needle" }
}
if ($backendBuild.Contains("--collect-submodules core")) {
    throw "Backend packaging must not collect every legacy core module."
}
if ($backendBuild.Contains('--add-data "$LegacyRoot;EndoscopyAI_Software"') -or $backendBuild.Contains('--add-data "$ReportRulesRoot;rules"')) {
    throw "Backend packaging must never recursively include the live legacy or rules tree."
}
foreach ($forbidden in @("exam_context.sqlite3", "input_images", "outputs", "review_reports", "logs", ".venv", "dist_pyinstaller")) {
    if ($backendBuild.Contains('"' + $forbidden + '"')) { throw "Sensitive/runtime directory appeared in the backend resource allowlist: $forbidden" }
}
$backendRequirements = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\requirements.txt") -Encoding UTF8 -Raw
foreach ($needle in @("opencv-python==4.10.0.84", "Pillow==11.2.1")) {
    if (-not $backendRequirements.Contains($needle)) { throw "Packaged local backend dependency missing: $needle" }
}
$windowsBuildRequirements = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\requirements-windows-build.txt") -Encoding UTF8 -Raw
foreach ($needle in @("requirements-tauri-backend-win-py310.txt", "fastapi==0.116.1", "starlette==0.47.2", "uvicorn==0.35.0", "python-docx==1.2.0")) {
    if (-not $windowsBuildRequirements.Contains($needle)) { throw "Isolated Windows backend dependency invariant missing: $needle" }
}
foreach ($forbidden in @("PyQt5==", "streamlit==")) {
    if ($windowsBuildRequirements.Contains($forbidden)) { throw "New Tauri build requirements must not directly add a legacy UI dependency: $forbidden" }
}
$tauriRuntimeLock = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\requirements-tauri-backend-win-py310.txt") -Encoding UTF8 -Raw
foreach ($forbidden in @("PyQt5==", "PyQt5-Qt5==", "PyQt5_sip==", "streamlit==")) {
    if ($tauriRuntimeLock.Contains($forbidden)) { throw "Tauri sidecar dependency lock contains a legacy UI package: $forbidden" }
}
$cleanBuild = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\build_release_on_clean_windows.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("3.10|64bit", "python310", "pip check", "--isolated install", "--no-index", "--find-links", "dependency-wheelhouse", "npm.cmd ci --ignore-scripts", "cargo.exe metadata --locked", "WORKSTATION_BUILD_PYTHON", "WORKSTATION_APPROVED_PYTHON", "npm.cmd run tauri -- build", "create_release_candidate_manifest.ps1", "Start-Transcript")) {
    if (-not $cleanBuild.Contains($needle)) { throw "Clean Windows one-command build invariant missing: $needle" }
}
if (-not $cleanBuild.Contains("-m backend_api.tests.test_local_only_contract") -or -not $cleanBuild.Contains("Local-only backend privacy contract failed.")) {
    throw "Clean Windows release must execute the local-only privacy contract."
}
if (-not $cleanBuild.Contains("test_backend_formal_workflows.ps1")) {
    throw "Clean Windows release must execute the formal report and video workflow contracts."
}
$formalWorkflowTests = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\test_backend_formal_workflows.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("test_document_export_contract", "test_report_response_contract", "test_video_contract", "test_video_keyframe_review_contract", "runnerPath", "-I", "WORKSTATION_CONTRACT_ROOT", "model_load_guard", "install_model_load_guard", "assert_no_model_modules_loaded", "result.skipped", "WORKSTATION_BUILD_PYTHON")) {
    if (-not $formalWorkflowTests.Contains($needle)) { throw "Formal workflow contract runner is incomplete: $needle" }
}
$modelLoadGuard = Get-Content -LiteralPath (Join-Path $DesktopRoot "..\backend_api\tests\model_load_guard.py") -Encoding UTF8 -Raw
foreach ($needle in @("torch", "ultralytics", "paddle", "paddleocr", "core.inference_engine", "core.ocr_engine", "core.model_manager", "fromlist", "resolve_name", "importlib.import_module", "sys.modules")) {
    if (-not $modelLoadGuard.Contains($needle)) { throw "Model-free workflow guard is incomplete: $needle" }
}
foreach ($needle in @("WORKSTATION_CLEAN_RELEASE", "WORKSTATION_RELEASE_SESSION_FILE", "WORKSTATION_RELEASE_SESSION_ID", "release-session-", 'Remove-Item -LiteralPath $releaseSession -Force', "A previous Tauri release output exists", "A previous isolated release workspace exists", "Refusing to overwrite an existing build transcript", "Unreviewed build flag", "CARGO_HOME", "NPM_CONFIG_USERCONFIG", "build_transcript", 'Get-FileHash -LiteralPath $transcriptPath')) {
    if (-not $cleanBuild.Contains($needle)) { throw "Fresh release-session invariant missing: $needle" }
}

$tauriConfig = Get-Content -LiteralPath (Join-Path $DesktopRoot "src-tauri\tauri.conf.json") -Encoding UTF8 -Raw | ConvertFrom-Json
if (-not $tauriConfig.app.security.assetProtocol.enable) {
    throw "Asset protocol must stay enabled for explicitly selected local images."
}
if (-not ($tauriConfig.bundle.resources -contains "resources/backend/medical-ai-local-backend/**/*")) {
    throw "The onedir backend resource directory is not configured for Tauri bundling."
}
if ($tauriConfig.bundle.resources -contains "resources/backend/**/*") {
    throw "The Tauri resource glob must not include arbitrary siblings under resources/backend."
}
if (-not $tauriConfig.app.windows[0].dragDropEnabled) {
    throw "Native drag-and-drop is not enabled on the main Tauri window."
}
if (-not $tauriConfig.app.security.csp.Contains("media-src 'self' asset: http://asset.localhost blob:")) {
    throw "Tauri CSP must allow user-selected local video playback through the asset protocol."
}
if (-not $tauriConfig.build.beforeBuildCommand.Contains("prepare_desktop_build.ps1")) {
    throw "Tauri production builds must run the backend and dependency-lock gate."
}
if ($tauriConfig.bundle.publisher -ne "新疆消化内镜AI工作站项目组") {
    throw "The Windows bundle publisher must use the approved Chinese project identity."
}
if ($tauriConfig.bundle.windows.webviewInstallMode.type -ne "offlineInstaller") {
    throw "The Windows release must not depend on downloading WebView2 during installation."
}
if ($tauriConfig.bundle.windows.nsis.installMode -ne "currentUser") {
    throw "The recommended NSIS package must remain installable without administrator privileges."
}
if (@($tauriConfig.bundle.windows.nsis.languages).Count -ne 1 -or $tauriConfig.bundle.windows.nsis.languages[0] -ne "SimpChinese") {
    throw "The recommended NSIS package must be Simplified Chinese."
}
if ($tauriConfig.bundle.windows.wix.language -ne "zh-CN") {
    throw "The secondary MSI package must be Simplified Chinese."
}
$installerHooks = Get-Content -LiteralPath (Join-Path $DesktopRoot "src-tauri\windows\installer-hooks.nsh") -Encoding UTF8 -Raw
$managedBackendCleanup = 'RMDir /r "$INSTDIR\resources\backend\medical-ai-local-backend"'
foreach ($needle in @("NSIS_HOOK_PREINSTALL", $managedBackendCleanup, "NSIS_HOOK_POSTINSTALL", "Call CreateOrUpdateDesktopShortcut")) {
    if (-not $installerHooks.Contains($needle)) { throw "Automatic desktop shortcut installer invariant missing: $needle" }
}
$hooksWithoutManagedCleanup = $installerHooks.Replace($managedBackendCleanup, "")
foreach ($forbidden in @("RMDir /r", "DeleteRegKey", "taskkill", "ExecWait", "PowerShell")) {
    if ($hooksWithoutManagedCleanup.Contains($forbidden)) { throw "Installer hook must not delete data or execute external programs: $forbidden" }
}

$main = Get-Content -LiteralPath (Join-Path $DesktopRoot "src-tauri\src\main.rs") -Encoding UTF8 -Raw
foreach ($needle in @("WORKSTATION_API_TOKEN", "WORKSTATION_API_READY_FILE", "verify_backend_instance", "verify_listener_owner", "GetExtendedTcpTable", "TCP_TABLE_OWNER_PID_LISTENER", "TCP_TABLE_OWNER_PID_ALL", "established_connection_owned_by", "blocking_authenticated_request", "allowed_request", "/api/v1/reports", "/api/v1/video/inspect", "/api/v1/reconstruction/jobs", "/api/v1/capabilities/reconstruction", "local_backend_request", "grant_selected_media", "open_local_log_directory", 'app_data_directory.join("logs")', 'Command::new("explorer.exe")', "asset_protocol_scope().is_allowed", "ENDOSCOPY_AI_APP_ROOT", "resources")) {
    if (-not $main.Contains($needle)) { throw "Tauri launcher invariant missing: $needle" }
}
foreach ($needle in @('windows_subsystem = "windows"', "CommandExt", "CREATE_NO_WINDOW", "command.creation_flags(CREATE_NO_WINDOW)")) {
    if (-not $main.Contains($needle)) { throw "Windows desktop process must not expose a console window: $needle" }
}
foreach ($needle in @('typed_identifier(path, "/api/v1/reports/", "report_")', 'case_action_path(path, "/fusion-confirmations")', "permits_only_audited_report_and_fusion_routes")) {
    if (-not $main.Contains($needle)) { throw "Tauri report/fusion route invariant missing: $needle" }
}
if (-not $main.Contains('assert!(!allowed_request("POST", "/api/v1/media/grants"))')) {
    throw "Generic WebView-to-backend routing must not create local file grants."
}
if ($main.Contains("0.0.0.0")) { throw "The desktop backend must not bind to every network interface." }
$backendApp = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\app.py") -Encoding UTF8 -Raw
if (-not $backendApp.Contains("openapi_url=None")) { throw "Local desktop API schema endpoint must be disabled in production." }
$mediaGrants = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\media_grants.py") -Encoding UTF8 -Raw
foreach ($needle in @("def _file_fingerprint(path: Path)", 'stream.read(4 * 1024 * 1024)', "_file_fingerprint(grant.path)", "_file_fingerprint(snapshot)")) {
    if (-not $mediaGrants.Contains($needle)) { throw "Full-file media identity invariant missing: $needle" }
}
if ($mediaGrants.Contains("full=grant.media_kind") -or $mediaGrants.Contains("equal edge samples")) { throw "Video identity must not rely on bounded edge sampling." }
$mediaGrantTest = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\tests\test_media_grant_contract.py") -Encoding UTF8 -Raw
foreach ($needle in @("middle_only_mutation", "original_stat.st_size", "original_stat.st_mtime_ns", "_file_fingerprint(media) != original")) {
    if (-not $mediaGrantTest.Contains($needle)) { throw "Media fingerprint regression contract missing: $needle" }
}

$app = Get-Content -LiteralPath (Join-Path $DesktopRoot "src\App.tsx") -Encoding UTF8 -Raw
foreach ($needle in @("grantSelectedMedia", "startImageAnalysis", "startOcrAnalysis", "waitForTask", "cancelAnalysisTask", "createCase", "saveDoctorReview", "saveLocalReview", "generateReport", "generateLocalReport", "downloadGeneratedReport", "ReportPreview", "OcrFindings", "DoctorReviewPanel", "importLocalReport", "listCases", "selectSidebarCase", "openLocalLogs", 'kind: "history"', "sourceLabel={desktopRuntime", "SQLite", 'desktopRuntime ? "history"')) {
    if (-not $app.Contains($needle)) { throw "Frontend task or case-binding invariant missing: $needle" }
}
$importOperations = @(
    @{ Name = "importLocalImage"; MediaKind = "endoscopy-image" },
    @{ Name = "importLocalReport"; MediaKind = "report-document" },
    @{ Name = "importLocalVideo"; MediaKind = "endoscopy-video" }
)
foreach ($importOperation in $importOperations) {
    $functionPattern = 'const ' + [regex]::Escape($importOperation.Name) + ' = async \(\) => \{(?<body>.*?)\r?\n  \};'
    $functionMatch = [regex]::Match($app, $functionPattern, [System.Text.RegularExpressions.RegexOptions]::Singleline)
    if (-not $functionMatch.Success) { throw "Import operation not found: $($importOperation.Name)" }
    $body = $functionMatch.Groups["body"].Value
    $pickerNeedle = 'await chooseLocalMedia("' + $importOperation.MediaKind + '")'
    $pickerIndex = $body.IndexOf($pickerNeedle, [System.StringComparison]::Ordinal)
    if ($pickerIndex -lt 0) { throw "Native picker call missing from $($importOperation.Name): $pickerNeedle" }
    foreach ($sequenceNeedle in @("reportGenerationSequence.current += 1", "fusionConfirmationSequence.current += 1", "historicalReportSequence.current += 1")) {
        $sequenceIndex = $body.IndexOf($sequenceNeedle, [System.StringComparison]::Ordinal)
        if ($sequenceIndex -lt 0 -or $sequenceIndex -gt $pickerIndex) {
            throw "$($importOperation.Name) must invalidate $sequenceNeedle before awaiting the native file picker."
        }
    }
    foreach ($loadingCleanup in @("setReportGenerating(false)", "setFusionConfirming(false)", "setHistoricalReportLoadingId(null)")) {
        $cleanupIndex = $body.IndexOf($loadingCleanup, [System.StringComparison]::Ordinal)
        if ($cleanupIndex -lt 0 -or $cleanupIndex -gt $pickerIndex) {
            throw "$($importOperation.Name) must clear $loadingCleanup before awaiting the native file picker."
        }
    }
}
function Get-FunctionBody {
    param(
        [string]$Source,
        [string]$FunctionName
    )
    $pattern = 'const ' + [regex]::Escape($FunctionName) + ' = async.*?\{(?<body>.*?)\r?\n  \};'
    $match = [regex]::Match($Source, $pattern, [System.Text.RegularExpressions.RegexOptions]::Singleline)
    if (-not $match.Success) { throw "Function body not found: $FunctionName" }
    return $match.Groups["body"].Value
}

function Find-ExecutableLineIndex {
    param(
        [string[]]$Lines,
        [string]$Pattern
    )
    for ($index = 0; $index -lt $Lines.Count; $index += 1) {
        if ($Lines[$index] -match $Pattern) { return $index }
    }
    return -1
}

# These checks intentionally require a line beginning with executable code. A copied
# guard inside a comment or string must not satisfy the regression contract.
foreach ($importOperation in $importOperations) {
    $bodyLines = (Get-FunctionBody -Source $app -FunctionName $importOperation.Name) -split "`r?`n"
    $pickerPattern = '^\s*const sourcePath = await chooseLocalMedia\("' + [regex]::Escape($importOperation.MediaKind) + '"\);\s*(?://.*)?$'
    $pickerLine = Find-ExecutableLineIndex -Lines $bodyLines -Pattern $pickerPattern
    if ($pickerLine -lt 0) { throw "Executable native picker call missing from $($importOperation.Name)." }
    foreach ($statement in @(
        'reportGenerationSequence\.current \+= 1;',
        'fusionConfirmationSequence\.current \+= 1;',
        'historicalReportSequence\.current \+= 1;',
        'setReportGenerating\(false\);',
        'setFusionConfirming\(false\);',
        'setHistoricalReportLoadingId\(null\);'
    )) {
        $statementLine = Find-ExecutableLineIndex -Lines $bodyLines -Pattern ('^\s*' + $statement + '\s*(?://.*)?$')
        if ($statementLine -lt 0 -or $statementLine -gt $pickerLine) {
            throw "$($importOperation.Name) must execute $statement before awaiting the native file picker."
        }
    }
}
$asyncGuardContracts = @(
    @{
        Name = "generateLocalReport"
        Required = @(
            "if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current && responseMatchesRequest)",
            "if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current && detail.exam_id === targetExamId)",
            'if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current) notify(',
            'if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current) {',
            'const message = error instanceof Error ? error.message : "无法生成本地复核报告。"',
            'setOperationError({ scope: "report", message })',
            "notify(message)",
            "if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current) setReportGenerating(false)"
        )
    },
    @{
        Name = "confirmCurrentFusion"
        Required = @(
            "if (operation === fusionConfirmationSequence.current && selection === caseSelectionSequence.current && matches)",
            'if (operation === fusionConfirmationSequence.current && selection === caseSelectionSequence.current) {',
            'const message = error instanceof Error ? error.message : "无法确认当前图像与 OCR 报告的关联。"',
            'setOperationError({ scope: "fusion", message })',
            "notify(message)",
            "if (operation === fusionConfirmationSequence.current && selection === caseSelectionSequence.current) setFusionConfirming(false)"
        )
    },
    @{
        Name = "openHistoricalReport"
        Required = @(
            "if (operation === historicalReportSequence.current && selection === caseSelectionSequence.current && matches)",
            'if (operation === historicalReportSequence.current && selection === caseSelectionSequence.current) notify(error instanceof Error ? error.message :',
            "if (operation === historicalReportSequence.current && selection === caseSelectionSequence.current) setHistoricalReportLoadingId(null)"
        )
    }
)
foreach ($guardContract in $asyncGuardContracts) {
    $functionPattern = 'const ' + [regex]::Escape($guardContract.Name) + ' = async.*?\{(?<body>.*?)\r?\n  \};'
    $functionMatch = [regex]::Match($app, $functionPattern, [System.Text.RegularExpressions.RegexOptions]::Singleline)
    if (-not $functionMatch.Success) { throw "Async guard function not found: $($guardContract.Name)" }
    $body = $functionMatch.Groups["body"].Value
    foreach ($requiredGuard in $guardContract.Required) {
        if (-not $body.Contains($requiredGuard)) {
            throw "$($guardContract.Name) is missing an operation-and-selection guard: $requiredGuard"
        }
    }
}
$guardLineContracts = @(
    @{
        Name = "generateLocalReport"
        Patterns = @(
            '^\s*if \(operation === reportGenerationSequence\.current && selection === caseSelectionSequence\.current && responseMatchesRequest\) \{$',
            '^\s*if \(operation === reportGenerationSequence\.current && selection === caseSelectionSequence\.current && detail\.exam_id === targetExamId\) setLocalCase\(detail\);$',
            '^\s*\}\)\.catch\(\(\) => \{ if \(operation === reportGenerationSequence\.current && selection === caseSelectionSequence\.current\) notify\(',
            '^\s*if \(operation === reportGenerationSequence\.current && selection === caseSelectionSequence\.current\) \{$',
            '^\s*const message = error instanceof Error \? error\.message : "无法生成本地复核报告。";$',
            '^\s*setOperationError\(\{ scope: "report", message \}\);$',
            '^\s*notify\(message\);$',
            '^\s*if \(operation === reportGenerationSequence\.current && selection === caseSelectionSequence\.current\) setReportGenerating\(false\);$'
        )
    },
    @{
        Name = "confirmCurrentFusion"
        Patterns = @(
            '^\s*if \(operation === fusionConfirmationSequence\.current && selection === caseSelectionSequence\.current && matches\) \{$',
            '^\s*if \(operation === fusionConfirmationSequence\.current && selection === caseSelectionSequence\.current\) \{$',
            '^\s*const message = error instanceof Error \? error\.message : "无法确认当前图像与 OCR 报告的关联。";$',
            '^\s*setOperationError\(\{ scope: "fusion", message \}\);$',
            '^\s*notify\(message\);$',
            '^\s*if \(operation === fusionConfirmationSequence\.current && selection === caseSelectionSequence\.current\) setFusionConfirming\(false\);$'
        )
    },
    @{
        Name = "openHistoricalReport"
        Patterns = @(
            '^\s*if \(operation === historicalReportSequence\.current && selection === caseSelectionSequence\.current && matches\) \{$',
            '^\s*if \(operation === historicalReportSequence\.current && selection === caseSelectionSequence\.current\) notify\(error instanceof Error \? error\.message :',
            '^\s*if \(operation === historicalReportSequence\.current && selection === caseSelectionSequence\.current\) setHistoricalReportLoadingId\(null\);$'
        )
    }
)
foreach ($guardLineContract in $guardLineContracts) {
    $bodyLines = (Get-FunctionBody -Source $app -FunctionName $guardLineContract.Name) -split "`r?`n"
    foreach ($pattern in $guardLineContract.Patterns) {
        if ((Find-ExecutableLineIndex -Lines $bodyLines -Pattern $pattern) -lt 0) {
            throw "$($guardLineContract.Name) is missing an executable stale-response guard: $pattern"
        }
    }
}
$nativeFilePicker = Get-Content -LiteralPath (Join-Path $DesktopRoot "src\lib\native-file-picker.ts") -Encoding UTF8 -Raw
foreach ($needle in @("PublicErrorBody", "body.message", "detail?.message", "body.code", "detail?.code")) {
    if (-not $nativeFilePicker.Contains($needle)) { throw "Native media authorization error contract missing: $needle" }
}
if (-not $app.Contains("historyAnalysis") -or -not $app.Contains('<AiFindings findings={visualFindings} sourceMode="local" readOnly')) {
    throw "Historical AI results must remain read-only in the desktop UI."
}
if (-not $app.Contains('desktopRuntime && !localPreview')) {
    throw "Desktop empty state must not fall back to prototype case content."
}
foreach ($needle in @("caseSelectionSequence", "caseListSequence", "sequence !== caseListSequence.current", "selection !== caseSelectionSequence.current", 'setSelectedId("")', "historyResultView", "review_draft", "cancellationController", "waitForTask(taskId", "const localAiRunId = caseAnalysisBusy", "const localOcrDocumentId = caseAnalysisBusy", "focusedFindingId", "onLocateFinding={locateFinding}")) {
    if (-not $app.Contains($needle)) { throw "Historical case isolation invariant missing: $needle" }
}
foreach ($needle in @("attempts < 20", "setTimeout(() => void probe(), 750)", 'setServiceState("error")', 'setServiceMessage(', "clearTimeout(retryTimer)")) {
    if (-not $app.Contains($needle)) { throw "Desktop backend cold-start retry invariant missing: $needle" }
}

$analysisPanel = Get-Content -LiteralPath (Join-Path $DesktopRoot "src\components\workstation\analysis.tsx") -Encoding UTF8 -Raw
foreach ($needle in @('ReportFormat>("pdf")', 'value="pdf"', 'value="docx"')) {
    if (-not $app.Contains($needle) -and -not $analysisPanel.Contains($needle)) { throw "Formal document UI invariant missing: $needle" }
}
foreach ($needle in @("targetAiRunId", "targetReviewId", "targetFormat", "targetOcrDocumentId", "confirmCurrentFusion", "api.confirmFusion", "openHistoricalReport", "api.getReport", "historicalReportLoadingId", "report.ai_run_id === targetAiRunId", "report.review_id === targetReviewId", "report.format === targetFormat", "report.ocr_document_id", "report.fusion_confirmation_id", 'crypto.subtle.digest("SHA-256"', "generatedReport.content_sha256")) {
    if (-not $app.Contains($needle)) { throw "Frontend report binding or download-integrity invariant missing: $needle" }
}
if (-not $analysisPanel.Contains('const busy = generating || saving || signing || fusionConfirming || aiAssistBusy') -or -not $analysisPanel.Contains('select value={format} disabled={busy}')) {
    throw "Report format selector must be locked while report generation or fusion confirmation is active."
}
foreach ($needle in @("fusionConfirmed", "fusionConfirming", "onConfirmFusion", "hasOcrDocument")) {
    if (-not $analysisPanel.Contains($needle)) { throw "Explicit image/OCR fusion UI invariant missing: $needle" }
}
foreach ($needle in @("HistoricalReportSummary", "historicalReportLoadingId", "onOpenHistoricalReport", "includes_ocr")) {
    if (-not $analysisPanel.Contains($needle) -and -not $app.Contains($needle)) { throw "Historical report UI invariant missing: $needle" }
}
foreach ($needle in @("loadLocalVideo", 'chooseLocalMedia("endoscopy-video")', "api.inspectVideo", "api.getReconstructionCapability", "reconstructionMessage", "videoInspection", 'sourceMode === "video"', "onVideo={() =>", "onVideoSeek", "videoState")) {
    if (-not $app.Contains($needle) -and -not $analysisPanel.Contains($needle) -and -not (Get-Content -LiteralPath (Join-Path $DesktopRoot "src\components\workstation\timeline.tsx") -Encoding UTF8 -Raw).Contains($needle)) { throw "Real video-workflow frontend invariant missing: $needle" }
}
foreach ($needle in @("OcrFindings", "StructuredRow", "correctedText", "result.matched_rules", "result.notice")) {
    if (-not $analysisPanel.Contains($needle)) { throw "OCR presentation invariant missing: $needle" }
}
foreach ($needle in @("readOnly = false", "finding.box !== null", "onLocateFinding?.(finding)", "readOnly={readOnly}")) {
    if (-not $analysisPanel.Contains($needle)) { throw "Historical result presentation invariant missing: $needle" }
}
foreach ($needle in @("reviewedBy", "conclusion", "onSave", "DoctorReviewPanel")) {
    if (-not $analysisPanel.Contains($needle)) { throw "Doctor review presentation invariant missing: $needle" }
}

$backendRun = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\run.py") -Encoding UTF8 -Raw
foreach ($needle in @('"port": port', '"pid": os.getpid()')) {
    if (-not $backendRun.Contains($needle)) { throw "Backend ready-file invariant missing: $needle" }
}
$backendApp = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\app.py") -Encoding UTF8 -Raw
foreach ($needle in @("case_write_lock", "with app.state.case_write_lock", "has_active_case_task", "has_active_case_task(exam_id)", "ANALYSIS_IN_PROGRESS")) {
    if (-not $backendApp.Contains($needle)) { throw "Case/report write serialization invariant missing: $needle" }
}

$tasks = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\jobs.py") -Encoding UTF8 -Raw
foreach ($needle in @('"component": "local_task"', '"task_id": task.task_id', '"request_id"', '"exam_id"')) {
    if (-not $tasks.Contains($needle)) { throw "Task trace invariant missing: $needle" }
}
if (-not $tasks.Contains("has_active_case_task")) {
    throw "Per-case active task guard invariant missing."
}
if ($tasks.Contains('source_path') -or $tasks.Contains('WORKSTATION_API_TOKEN')) {
    throw "Task trace code must not write source paths or tokens."
}
$publicErrors = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\public_errors.py") -Encoding UTF8 -Raw
if (-not $publicErrors.Contains("public_message") -or -not $publicErrors.Contains("redact_local_paths") -or -not $tasks.Contains("public_message")) {
    throw "Public error sanitization invariant missing."
}
$legacyBridge = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\legacy_bridge.py") -Encoding UTF8 -Raw
foreach ($needle in @("discard_task_artifacts", "task_artifact_root", "scoped_data_root", "if not resolved.exists()")) {
    if (-not $legacyBridge.Contains($needle)) { throw "Task artifact bridge invariant missing: $needle" }
}
if (-not $legacyBridge.Contains("redact_local_paths") -or -not $legacyBridge.Contains("normalize_ocr_result")) {
    throw "OCR result redaction invariant missing."
}
foreach ($needle in @('clean = lambda value: redact_local_paths(value)', '"source_models": [clean(value)', '"notice": MEDICAL_NOTICE')) {
    if (-not $legacyBridge.Contains($needle)) { throw "Image result redaction invariant missing: $needle" }
}
foreach ($needle in @("math.isfinite", "width > 0.0 and height > 0.0", "except (TypeError, ValueError, OverflowError)")) {
    if (-not $legacyBridge.Contains($needle)) { throw "Degenerate image-box guard invariant missing: $needle" }
}
if (-not $tasks.Contains("ARTIFACT_CLEANUP_FAILED")) {
    throw "Task cleanup failure invariant missing."
}
$taskContractTest = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\tests\test_task_cancellation_contract.py") -Encoding UTF8 -Raw
foreach ($needle in @("test_successful_task_discards_patient_artifacts_before_finalize", 'events, ["discard", "finalize"]', "test_cleanup_failure_prevents_case_persistence")) {
    if (-not $taskContractTest.Contains($needle)) { throw "Successful task cleanup contract test missing: $needle" }
}
if (-not $tasks.Contains("cleanup_attempts") -or -not $tasks.Contains("time.sleep")) {
    throw "Task cleanup retry invariant missing."
}
foreach ($needle in @("persistence_started", "cancel_ignored_persisting", "Never hold the task lock while entering the case-store write lock")) {
    if (-not $tasks.Contains($needle)) { throw "Task/case lock-order invariant missing: $needle" }
}
foreach ($needle in @("TaskArtifactCleanupError", "Remove copied patient media before entering SQLite", "cancelled_before_persist", "if not self._discard_artifacts(task)")) {
    if (-not $tasks.Contains($needle)) { throw "Successful task cleanup invariant missing: $needle" }
}
foreach ($needle in @("_TERMINAL_RETENTION_SECONDS = 30 * 60", "_MAX_TERMINAL_TASKS = 128", "def _purge_terminal_locked", "task.terminal_at = time.monotonic()")) {
    if (-not $tasks.Contains($needle)) { throw "Bounded in-memory task retention invariant missing: $needle" }
}
foreach ($needle in @("toastTimer", "window.clearTimeout(toastTimer.current)", "toastTimer.current = null")) {
    if (-not $app.Contains($needle)) { throw "Toast lifecycle invariant missing: $needle" }
}
$schemas = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\schemas.py") -Encoding UTF8 -Raw
$imageResponseStart = $schemas.IndexOf("class ImageAnalysisResponse")
$ocrResponseStart = $schemas.IndexOf("class OcrAnalysisResponse")
$taskResponseStart = $schemas.IndexOf("class AnalysisTaskResponse")
if ($imageResponseStart -lt 0 -or $ocrResponseStart -lt 0 -or $taskResponseStart -lt 0) {
    throw "Analysis response schemas are missing."
}
$imageResponseSchema = $schemas.Substring($imageResponseStart, $ocrResponseStart - $imageResponseStart)
$ocrResponseSchema = $schemas.Substring($ocrResponseStart, $taskResponseStart - $ocrResponseStart)
if ($imageResponseSchema.Contains("source_path") -or $imageResponseSchema.Contains("annotated_image_path") -or $ocrResponseSchema.Contains("source_path")) {
    throw "Public analysis schemas must not return local filesystem paths."
}
if ($schemas.Contains("imported_media_paths") -or $schemas.Contains("output_path: str")) {
    throw "Public case and report schemas must not return local filesystem paths."
}
foreach ($needle in @("class DoctorReview", "conclusion: str", "evidence: str")) {
    if (-not $schemas.Contains($needle)) { throw "Historical doctor-review schema invariant missing: $needle" }
}
foreach ($needle in @('"pdf"', '"docx"')) {
    if (-not $schemas.Contains($needle)) { throw "Formal report schema invariant missing: $needle" }
}
foreach ($needle in @("class FusionConfirmationRequest", "class FusionConfirmationResponse", "class ReportResponse", "format: Literal", "ai_run_id: str", "review_id: str", "ocr_document_id: str", "fusion_confirmation_id: str", "content_sha256: str")) {
    if (-not $schemas.Contains($needle)) { throw "Report response binding schema invariant missing: $needle" }
}
foreach ($needle in @("class HistoricalReportSummary", "reports: list[HistoricalReportSummary]")) {
    if (-not $schemas.Contains($needle)) { throw "Historical report schema invariant missing: $needle" }
}
if (-not $schemas.Contains("integrity_notices: list[str]")) {
    throw "Historical integrity notices are missing from the case-detail contract."
}
foreach ($needle in @("class VideoInspectRequest", "class VideoInspectResponse", "class VideoKeyframe", 'analysis_state: Literal["not_analyzed"]', "class ReconstructionCapabilityResponse", "class ReconstructionJobRequest", "class ReconstructionResponse")) {
    if (-not $schemas.Contains($needle)) { throw "Video/reconstruction schema invariant missing: $needle" }
}
foreach ($needle in @("ReconstructionDialog", "startVideoReconstruction", "isReconstructionResult", "setReconstructionOpen(true)")) {
    if (-not $app.Contains($needle)) { throw "Video reconstruction UI invariant missing: $needle" }
}
foreach ($needle in @("打开视频三维重建", "onOpenReconstruction")) {
    if (-not $analysisPanel.Contains($needle)) { throw "Video reconstruction entry invariant missing: $needle" }
}
foreach ($needle in @("class VideoKeyframeReviewSaveRequest", "class VideoKeyframeReview", "video_keyframe_reviews: list[VideoKeyframeReview]")) {
    if (-not $schemas.Contains($needle)) { throw "Video keyframe review schema invariant missing: $needle" }
}
foreach ($needle in @('field_validator("exam_id")', 're.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}"', '".." in normalized')) {
    if (-not $schemas.Contains($needle)) { throw "Desktop-safe exam identifier invariant missing: $needle" }
}
if (-not $legacyBridge.Contains("generate_clinical_report")) {
    throw "Preserved clinical report bridge invariant missing."
}
$caseService = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\case_service.py") -Encoding UTF8 -Raw
foreach ($needle in @("generate_report", "_report_safe_value", "content_base64", "artifact_hashes", "download_artifact_hash", "REVIEW_NOT_FOUND", "AI_RUN_NOT_FOUND", "AI_RUN_MISMATCH", "REVIEW_TARGET_MISMATCH", "create_report", "current_review_ids")) {
    if (-not $caseService.Contains($needle)) { throw "Clinical report service invariant missing: $needle" }
}
if (-not $caseService.Contains("if isinstance(value, Path):")) {
    throw "Path objects must not survive persisted analysis sanitization."
}
foreach ($needle in @('_report_safe_value(dict(legacy_result))', '"analysis_result": _report_safe_value(dict(legacy_result))')) {
    if (-not $caseService.Contains($needle)) { throw "Persisted analysis path-redaction invariant missing: $needle" }
}
$documentExport = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\document_export.py") -Encoding UTF8 -Raw
foreach ($needle in @("export_report_document", "REPORT_EXPORT_UNAVAILABLE", "_render_pdf", "_render_docx", "os.replace", "_file_hash", "_DISCLAIMER")) {
    if (-not $documentExport.Contains($needle)) { throw "Formal document export invariant missing: $needle" }
}
foreach ($needle in @("document_export.export_report_document", "application/pdf", "officedocument.wordprocessingml.document", "pdf_file_hash", "docx_file_hash")) {
    if (-not $caseService.Contains($needle)) { throw "Formal document service invariant missing: $needle" }
}
foreach ($needle in @('html_path.is_relative_to(output_dir.resolve())', 'sha256(html_bytes).hexdigest() != expected_html_hash')) {
    if (-not $caseService.Contains($needle)) { throw "Report preview integrity invariant missing: $needle" }
}
foreach ($needle in @("output_bytes = output_file.read_bytes()", "output_hash = sha256(output_bytes).hexdigest()", "output_hash != generated_hash", 'base64.b64encode(output_bytes)', '"content_sha256": output_hash')) {
    if (-not $caseService.Contains($needle)) { throw "Formal report byte-snapshot integrity invariant missing: $needle" }
}
foreach ($needle in @("def confirm_fusion", "store.confirm_fusion", "store.validate_fusion_confirmation", "FUSION_CONFIRMATION_REQUIRED", "OCR_RESULT_CHANGED", "ocr_extracted_text_hash", '"ocr_document_id": request.ocr_document_id', '"fusion_confirmation_id": request.fusion_confirmation_id', '"media_id": str(current_media.get', '"exam_info_hash": str(exam.get', '"source_hash": str(current_media.get', "fusion_confirmation_id=request.fusion_confirmation_id", "report_committed = False", "def _cleanup_uncommitted_report", "REPORT_CLEANUP_FAILED", "shutil.rmtree(path)")) {
    if (-not $caseService.Contains($needle)) { throw "Report fusion or transactional-cleanup invariant missing: $needle" }
}
foreach ($needle in @("def _payload_hash", "def _verified_ai_result", "AI_RESULT_INTEGRITY_FAILED", "def _verified_review_evidence", "REVIEW_INTEGRITY_FAILED", "def _verified_report_content", "def _latest_verified", "def _verified_report_binding", "def _verified_bound_reports", "_verified_report_binding(store, stored_report", "def get_report_artifact", "stored_report_id", "store.get_ai_run(ai_run_id)", "store.get_review(review_id)", "REPORT_BINDING_MISMATCH", "_latest_verified(_completed_runs(ai_runs)", "_verified_bound_reports(store, reports)", "_verified_bound_reports(store, store.list_reports", "not ai_run_id", "_EXPORT_ID.fullmatch", "REPORT_ARTIFACT_UNAVAILABLE", "REPORT_ARTIFACT_AMBIGUOUS", "output_hash != expected_hash", '"reports": [self._report_summary', "def _report_summary")) {
    if (-not $caseService.Contains($needle)) { throw "Historical report retrieval invariant missing: $needle" }
}
$backendAppFusion = @("FusionConfirmationRequest", "FusionConfirmationResponse", 'fusion-confirmations', "confirm_case_fusion")
foreach ($needle in $backendAppFusion) {
    if (-not $backendApp.Contains($needle)) { throw "Fusion API invariant missing: $needle" }
}
foreach ($needle in @("VideoInspectRequest", "VideoInspectResponse", "inspect_local_video", "inspect_video(source", "reconstruction_capability", "start_reconstruction", "reconstruct_sparse_point_cloud", "ReconstructionJobRequest", "media_kind=grant.media_kind", "resolve_grant")) {
    if (-not $backendApp.Contains($needle)) { throw "Video API invariant missing: $needle" }
}
foreach ($needle in @("VideoKeyframeReviewSaveRequest", "VideoKeyframeReview", 'video-keyframe-reviews', "video_sessions.resolve", "grant.fingerprint.lower() != session.source_fingerprint", "save_video_keyframe_review")) {
    if (-not $backendApp.Contains($needle)) { throw "Bound video keyframe review API invariant missing: $needle" }
}
foreach ($needle in @('grant.media_kind != "image"', 'grant.media_kind == "video"')) {
    if (-not $backendApp.Contains($needle)) { throw "Media-type isolation invariant missing: $needle" }
}
foreach ($needle in @("materialize_grant(", 'workspace / "authorized-input"', 'expected_source_hash=verified_grant.fingerprint')) {
    if (-not $backendApp.Contains($needle)) { throw "Queued media snapshot invariant missing: $needle" }
}
$videoService = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\video_service.py") -Encoding UTF8 -Raw
foreach ($needle in @('importlib.import_module("cv2")', "CAP_PROP_OPEN_TIMEOUT_MSEC", "CAP_PROP_READ_TIMEOUT_MSEC", "CAP_FFMPEG", "VIDEO_METADATA_INVALID", "VIDEO_DURATION_UNSUPPORTED", "VIDEO_INSPECTION_TIMEOUT", "VIDEO_INSPECTION_FAILED", "raw_actual_position", "actual_frame_index", "width > 4096", "width * height > 16_777_216", "thumbnail_jpeg_base64", '"analysis_state": "not_analyzed"', "capture.release()")) {
    if (-not $videoService.Contains($needle)) { throw "Local video inspection invariant missing: $needle" }
}
foreach ($needle in @("class VideoSessionStore", "VideoKeyframeEvidence", "thumbnail_sha256", "source_fingerprint", "VIDEO_SESSION_EXPIRED", "VIDEO_KEYFRAME_NOT_FOUND", "max_sessions")) {
    if (-not $videoService.Contains($needle)) { throw "Bounded video review session invariant missing: $needle" }
}
foreach ($needle in @("time.monotonic() + 20", "4000")) {
    if (-not $videoService.Contains($needle)) { throw "Bounded video native-call budget invariant missing: $needle" }
}
if ($main -notmatch '(?s)if\s+path\s*==\s*"/api/v1/video/inspect"\s*\{\s*35\s*\}\s*else\s*\{\s*30\s*\}') {
    throw "Tauri video response timeout must exceed the backend inspection budget."
}
$mediaGrants = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\media_grants.py") -Encoding UTF8 -Raw
foreach ($needle in @("media_kind: str", "modified_ns: int", "fingerprint: str", "def resolve_grant", "def materialize_grant", "def _sniff_media_kind", "def _file_fingerprint", "def _preflight_media", "width * height > 40_000_000", "document.page_count > 20", "25 * 1024 * 1024", "80_000_000", "grant.media_kind")) {
    if (-not $mediaGrants.Contains($needle)) { throw "Content-bound media grant invariant missing: $needle" }
}
$ocrEngine = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\ocr_engine.py") -Encoding UTF8 -Raw
foreach ($needle in @("maximum_text_characters = 120_000", "time.monotonic() + 60", "OCR_PDF_TEXT_LIMIT", "OCR_PDF_TIMEOUT")) {
    if (-not $ocrEngine.Contains($needle)) { throw "Bounded PDF OCR invariant missing: $needle" }
}
$fingerprintStart = $mediaGrants.IndexOf("def _file_fingerprint")
$preflightStart = $mediaGrants.IndexOf("def _preflight_media")
if ($fingerprintStart -lt 0 -or $preflightStart -le $fingerprintStart) {
    throw "Media fingerprint implementation boundary is missing."
}
$fingerprintImplementation = $mediaGrants.Substring($fingerprintStart, $preflightStart - $fingerprintStart)
foreach ($forbidden in @("else:", 'digest.update(str(size).encode("ascii"))', "stream.seek")) {
    if ($fingerprintImplementation.Contains($forbidden)) { throw "All authorized media must use full-file standard SHA-256; bounded fingerprint logic remains: $forbidden" }
}
$videoContractTest = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\tests\test_video_contract.py") -Encoding UTF8 -Raw
foreach ($needle in @("VideoContractTests", "test_non_video_grant_uses_standard_sha256_for_case_binding", "sha256(content).hexdigest()", "test_media_grant_rejects_video_renamed_as_image", "test_media_grant_rejects_file_replaced_after_selection", "test_image_grant_full_hash_detects_middle_rewrite_with_preserved_metadata", "not_analyzed", "VIDEO_METADATA_INVALID", "capture.released")) {
    if (-not $videoContractTest.Contains($needle)) { throw "Video contract test invariant missing: $needle" }
}
$reportContractTest = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\tests\test_report_response_contract.py") -Encoding UTF8 -Raw
foreach ($needle in @("AI_RUN_MISMATCH", "REVIEW_TARGET_MISMATCH", "FUSION_CONFIRMATION_MISMATCH", "FUSION_CONFIRMATION_REQUIRED", "OCR_RESULT_CHANGED", "OCR_RESULT_INTEGRITY_FAILED", "REPORT_CLEANUP_FAILED", "REPORT_ARTIFACT_UNAVAILABLE", "REPORT_INTEGRITY_FAILED", "REPORT_BINDING_MISMATCH", "get_report_artifact", "test_historical_report_requires_exact_audited_identity", "test_historical_report_rejects_cross_case_ai_and_review_binding", "content_sha256", "base64.b64decode", "download_artifact_hash", "wrong_hash", "audit write failed", "fusion_confirmation_id=None", "ocr_keys")) {
    if (-not $reportContractTest.Contains($needle)) { throw "Report response contract test invariant missing: $needle" }
}
$localApi = Get-Content -LiteralPath (Join-Path $DesktopRoot "src\lib\local-api.ts") -Encoding UTF8 -Raw
if (-not $localApi.Contains('"code" in value') -or $localApi.Contains('value instanceof Error && typeof value.code')) {
    throw "Strict TypeScript local API error guard invariant missing."
}
foreach ($needle in @("openLogDirectory", 'invoke<void>("open_local_log_directory")')) {
    if (-not $localApi.Contains($needle)) { throw "Local log-directory bridge invariant missing: $needle" }
}
$analysisUi = Get-Content -LiteralPath (Join-Path $DesktopRoot "src\components\workstation\analysis.tsx") -Encoding UTF8 -Raw
if (-not $analysisUi.Contains("打开日志目录")) { throw "Offline/error UI must expose the local log directory." }
$nativePicker = Get-Content -LiteralPath (Join-Path $DesktopRoot "src\lib\native-file-picker.ts") -Encoding UTF8 -Raw
foreach ($needle in @("grantSelectedMedia", 'invoke<GrantBridgeResponse>("grant_selected_media"')) {
    if (-not $nativePicker.Contains($needle)) { throw "Native-picker-bound media grant invariant missing: $needle" }
}
if ($localApi.Contains('this.json("/media/grants"')) {
    throw "The generic frontend API client must not expose local file grant creation."
}
foreach ($needle in @("current_reviews", "signed_review", '"review_draft"')) {
    if (-not $caseService.Contains($needle)) { throw "Case review-status invariant missing: $needle" }
}
foreach ($needle in @('"conclusion": str(review.get("conclusion") or "")', '"evidence": str(evidence.get("doctor_evidence") or "")')) {
    if (-not $caseService.Contains($needle)) { throw "Historical doctor-review hydration invariant missing: $needle" }
}

$legacyGuard = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\safety_guard.py") -Encoding UTF8 -Raw
if (-not $legacyGuard.Contains("ENDOSCOPY_AI_APP_ROOT")) {
    throw "Packaged legacy app root override is missing."
}
$examStore = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\exam_store.py") -Encoding UTF8 -Raw
foreach ($needle in @("embedded_confirmation_id", "FUSION_CONFIRMATION_MISMATCH", "report_text_hash", "confirmed_text_hash", "current_text_hash", "OCR_RESULT_CHANGED")) {
    if (-not $examStore.Contains($needle)) { throw "Real ExamStore report-fusion boundary invariant missing: $needle" }
}
foreach ($needle in @("actual_digest = sha256_file(path)", "digest != actual_digest", "SOURCE_HASH_MISMATCH")) {
    if (-not $examStore.Contains($needle)) { throw "Stored source hash verification invariant missing: $needle" }
}
if ($examStore -notmatch 'SCHEMA_VERSION\s*=\s*"(?<version>\d+)"' -or [int]$Matches.version -lt 6) {
    throw "OCR result integrity requires ExamStore schema version 6 or newer."
}
foreach ($needle in @("result_hash TEXT NOT NULL DEFAULT ''", "result_hash = hash_payload(stored_metadata)", "result_hash = hash_payload(metadata_payload)")) {
    if (-not $examStore.Contains($needle)) { throw "OCR result integrity storage invariant missing: $needle" }
}
foreach ($needle in @("CREATE TABLE IF NOT EXISTS video_keyframe_reviews", "def create_video_keyframe_review", "def list_video_keyframe_reviews", "video_source_hash TEXT NOT NULL", "thumbnail_hash TEXT NOT NULL", "content_hash TEXT NOT NULL", '"video_keyframe_review.created"')) {
    if (-not $examStore.Contains($needle)) { throw "Video keyframe review storage invariant missing: $needle" }
}
foreach ($needle in @("CREATE TABLE IF NOT EXISTS video_sources", "source_hash TEXT NOT NULL UNIQUE", "def create_video_exam", "def assert_video_source_bound", "VIDEO_EXAM_MISMATCH", '"video_source.bound"', "self.assert_video_source_bound(exam_id, source_hash)")) {
    if (-not $examStore.Contains($needle)) { throw "Exam-bound video source invariant missing: $needle" }
}
foreach ($needle in @("def _verified_video_keyframe_review", "VIDEO_REVIEW_INTEGRITY_FAILED", "save_video_keyframe_review", '"video_keyframe_reviews": video_reviews', "training_candidate")) {
    if (-not $caseService.Contains($needle)) { throw "Video keyframe review service invariant missing: $needle" }
}
$videoReviewTest = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\tests\test_video_keyframe_review_contract.py") -Encoding UTF8 -Raw
foreach ($needle in @("VideoKeyframeReviewContractTests", "test_session_binds_server_generated_keyframe_evidence", "test_store_persists_hash_bound_metadata_without_video_bytes_or_path", "test_video_source_cannot_cross_exam_boundary", "thumbnail_jpeg_base64", "hash_payload(payload)")) {
    if (-not $videoReviewTest.Contains($needle)) { throw "Video keyframe review contract test invariant missing: $needle" }
}
foreach ($needle in @("video_session_id: str | None", "resolve_session", "video_source_hash=video_source_hash")) {
    if (-not $schemas.Contains($needle) -and -not $backendApp.Contains($needle) -and -not $caseService.Contains($needle) -and -not $videoService.Contains($needle)) { throw "Atomic video-case binding invariant missing: $needle" }
}
foreach ($needle in @("VideoKeyframeReviewPanel", "selectedVideoKeyframeId", "saveVideoKeyframeReview", "trainingCandidate", 'setTab("doctor")')) {
    if (-not $app.Contains($needle)) { throw "Video keyframe review frontend invariant missing: $needle" }
}
if (-not $localApi.Contains("video-keyframe-reviews") -or -not $main.Contains('case_action_path(path, "/video-keyframe-reviews")')) {
    throw "Desktop bridge allowlist for video keyframe review is missing."
}
$releaseEvidenceScript = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\verify_release_evidence.ps1") -Encoding UTF8 -Raw
$releaseEvidenceTemplate = Get-Content -LiteralPath (Join-Path $DesktopRoot "acceptance\evidence-template.json") -Encoding UTF8 -Raw
foreach ($needle in @("package-lock.json", "Cargo.lock", "1366x768", "1920x1080", "2560x1440", "image_inference", "ocr_pdf", "video_keyframe_review", "privacy_offline", "msi_install", "nsis_install", "nsis_backend_tree", "msi_backend_tree", "nsis_custom_install_location", "offline_webview_install", "no_python_node_rust_required", "legacy_pyqt_models_untouched", "uninstall_preserves_data_choice", "uninstall_deletes_data_choice", "verify_windows_installer_contract.ps1", "RequireGeneratedNsis", "release_id", "NSIS_SHA256", "Get-FileHash", "Resolve-BoundedLeaf", "Resolve-WorkspaceLeaf", "build_transcript", "build_session_id")) {
    if (-not $releaseEvidenceScript.Contains($needle) -and -not $releaseEvidenceTemplate.Contains($needle)) { throw "Clean Windows release evidence invariant missing: $needle" }
}
foreach ($needle in @("HashSet[string]", "One evidence file was reused", "-PathType Leaf", "Group-Object", "Assert-EvidenceFile", '".pdf", ".sha256", ".png"', '".docx", ".sha256", ".png"')) {
    if (-not $releaseEvidenceScript.Contains($needle)) { throw "Strict release evidence validation invariant missing: $needle" }
}
foreach ($needle in @("candidateGeneratedAt", "Evidence predates this release candidate", "Required UI screenshot predates", "mandatoryNotice", "Evidence-JsonPath", "resolvedEvidenceByCheck", "Image-inference evidence lacks", "exact expected rule", "three distinct deidentified samples", "Assert-NoPrivateEvidenceValue", "semantically identical suggestion lists")) {
    if (-not $releaseEvidenceScript.Contains($needle)) { throw "Real AI/OCR evidence content invariant missing: $needle" }
}
if ($releaseEvidenceScript.Contains('AddSeconds(-5)') -or $evidenceInitializer.Contains('AddSeconds(-5)')) {
    throw "Release evidence scripts must use strict candidate timestamps without a stale-evidence grace period."
}
foreach ($needle in @('$global:LASTEXITCODE = 0', 'verify_windows_installer_contract.ps1', 'Windows installer contract verifier returned a non-zero exit code')) {
    if (-not $releaseEvidenceScript.Contains($needle)) { throw "Release evidence child-process failure invariant missing: $needle" }
}
foreach ($needle in @("100MB", "release_id must bind", "COMMAND_EXIT_CODE=0", "PYTHON=NOT_FOUND", "NETWORK=DISCONNECTED", "SHORTCUT_TARGET_EXISTS=true", "INSTALLED_IDENTIFIER=", "APP_DATA_EXISTS_AFTER=true", "APP_DATA_EXISTS_AFTER=false", "requiredLegacyRoots", "before_install", "after_keep_data_uninstall", "after_delete_data_uninstall", "PNG evidence cannot be decoded")) {
    if (-not $releaseEvidenceScript.Contains($needle)) { throw "Windows release proof-strength invariant missing: $needle" }
}
$candidateManifestScript = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\create_release_candidate_manifest.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("package_lock", "cargo_lock", "python_build_requirements", "python_legacy_lock", "python_runtime_lock", "python_wheelhouse_manifest", "lock_approval", "generated_nsis", "backend_executable", "backend_tree", "backend_source_tree", "frontend_source_tree", "frontend_dist_tree", "tauri_launcher_source_tree", "packaging_scripts_tree", "torch_runtime_hook", "packaged_preserved_resources", "Packaged preserved resource differs", "OCR model resource differs from the reviewed manifest", "OCR manifest must contain exactly", "OCR manifest must bind exactly eight", "primary_model", "polyp_specialist_model", "obstruction_model", "ocr_manifest", "clinical_rules", "Directory-Record", "tree_sha256", "WORKSTATION_RELEASE_SESSION_FILE", ".build\isolated-release", "four-hour window", "different machine", "build_session_id", "build_environment", "Candidate artifact predates", "Msi-Property", "ProductName", "ProductVersion", "Manufacturer", "Get-AuthenticodeSignature", "release_channel", "production", "SignerCertificate", "TimeStamperCertificate", "signer_thumbprint", "timestamp_thumbprint", "build_id")) {
    if (-not $candidateManifestScript.Contains($needle) -or -not $releaseEvidenceScript.Contains("candidate")) { throw "Release candidate source/install binding invariant missing: $needle" }
}
$cleanReleaseBuild = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\build_release_on_clean_windows.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("WORKSTATION_SIGNTOOL_PATH", "WORKSTATION_SIGNING_CERT_THUMBPRINT", "WORKSTATION_TIMESTAMP_URL", "signtool.exe", "/sha1", "/fd SHA256", "/tr", "/td SHA256", "nsisInstallers.Count -ne 1", "msiInstallers.Count -ne 1", '-ReleaseChannel $ReleaseChannel')) {
    if (-not $cleanReleaseBuild.Contains($needle)) { throw "Production installer signing workflow missing: $needle" }
}
foreach ($needle in @('release_channel -ne "production"', "currently valid Authenticode signature", "does not have an Authenticode timestamp", "signer identity differs", "timestamp identity differs")) {
    if (-not $releaseEvidenceScript.Contains($needle)) { throw "Production installer signature gate missing: $needle" }
}
$installedTreeVerifier = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\verify_installed_backend_tree.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("medical-ai-local-backend.exe", "backendTree.files", "Get-FileHash", 'Get-ChildItem -LiteralPath $installedRoot', "Forbidden dependency or patient database entered the installation tree", "Installed backend file count differs", "Unapproved file entered", "PySide[26]", "platforms|imageformats", "BACKEND_TREE_SHA256", "INSTALLED_FILE_COUNT")) {
    if (-not $installedTreeVerifier.Contains($needle)) { throw "Installed backend tree comparison invariant missing: $needle" }
}
foreach ($needle in @("Resolve-WorkspaceContainer", "Current-TreeRecord", "candidate.source.PSObject.Properties", "Candidate source tree changed after manifest creation", "packaged_preserved_resources", "Packaged preserved resource changed after manifest creation")) {
    if (-not $releaseEvidenceScript.Contains($needle)) { throw "Release-time source revalidation invariant missing: $needle" }
}
$lockApprovalTemplate = Get-Content -LiteralPath (Join-Path $DesktopRoot "acceptance\lock-approval-template.json") -Encoding UTF8 -Raw
$lockApprovalVerifier = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\verify_dependency_lock_approval.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("python_build_requirements_sha256", "python_legacy_lock_sha256", "python_runtime_lock_sha256", "python_wheelhouse_manifest_sha256")) {
    if (-not $lockApprovalTemplate.Contains($needle) -or -not $lockApprovalVerifier.Contains($needle)) { throw "Python dependency approval invariant missing: $needle" }
}
$lockPreparer = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\prepare_dependency_locks.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("--isolated download", "--only-binary=:all:", "dependency-wheelhouse", "python-wheelhouse-manifest.json", "Get-FileHash", "python_wheelhouse_manifest_sha256")) {
    if (-not $lockPreparer.Contains($needle)) { throw "Python wheelhouse preparation invariant missing: $needle" }
}
foreach ($needle in @("Build tool differs from the reviewed lock environment", "node_version", "npm_version", "cargo_version", "rustc_version", "python_version", "pip_version", "Approved Python wheel changed", "Python wheelhouse contains an unapproved")) {
    if (-not $lockApprovalVerifier.Contains($needle)) { throw "Approved toolchain or wheelhouse verification invariant missing: $needle" }
}
$windowsInstallerContract = Get-Content -LiteralPath (Join-Path $DesktopRoot "scripts\verify_windows_installer_contract.ps1") -Encoding UTF8 -Raw
foreach ($needle in @("activeSource", "Function CreateOrUpdateDesktopShortcut", "uninstallSection", "DeleteAppDataCheckboxState = 1", "INSTALLWEBVIEW2MODE", "MicrosoftEdgeWebView2RuntimeInstaller.exe")) {
    if (-not $windowsInstallerContract.Contains($needle)) { throw "Generated installer structure invariant missing: $needle" }
}
foreach ($needle in @("def _verified_ocr_result", "OCR_RESULT_INTEGRITY_FAILED", "_payload_hash(metadata) != expected_hash", "_verified_ocr_result(bound_document)", "_verified_ocr_result(latest_document)")) {
    if (-not $caseService.Contains($needle)) { throw "OCR result integrity read invariant missing: $needle" }
}
foreach ($needle in @("integrity_notices", "历史 OCR 结果缺少或未通过完整性校验")) {
    if (-not $caseService.Contains($needle) -or -not $app.Contains("integrityNotices")) { throw "Fail-closed historical OCR notice invariant missing: $needle" }
}
$realStoreContractTest = Get-Content -LiteralPath (Join-Path $WorkspaceRoot "backend_api\tests\test_exam_store_report_fusion_contract.py") -Encoding UTF8 -Raw
foreach ($needle in @("ExamStore", "store.confirm_fusion", "store.create_report", "FUSION_CONFIRMATION_MISMATCH", "OCR_RESULT_CHANGED", "fusion_confirmation_id")) {
    if (-not $realStoreContractTest.Contains($needle)) { throw "Real ExamStore fusion contract test invariant missing: $needle" }
}

Write-Host "Phase-two source contract checks passed. This command does not build, start, or validate AI inference." -ForegroundColor Green
