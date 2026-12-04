[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BundleRoot,
    [string]$WorkspaceRoot = "",
    [switch]$CompareToWorkspace
)

$ErrorActionPreference = "Stop"
$BundleRoot = (Resolve-Path -LiteralPath $BundleRoot).Path.TrimEnd('\')
if ($CompareToWorkspace) {
    if (-not $WorkspaceRoot) { $WorkspaceRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
    $WorkspaceRoot = (Resolve-Path -LiteralPath $WorkspaceRoot).Path.TrimEnd('\')
}
$manifestPath = Join-Path $BundleRoot "SOURCE_MANIFEST.json"
if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) { throw "Source handoff manifest is missing." }
$manifest = Get-Content -LiteralPath $manifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
if ([int]$manifest.schema_version -ne 1 -or [string]$manifest.purpose -ne "clean_windows_build_source_handoff") {
    throw "Source handoff manifest identity is invalid."
}
if ([string]$manifest.acceptance_status -ne "not_tested") {
    throw "A source handoff must never claim runtime acceptance."
}

$required = @(
    "backend_api/app.py",
    "backend_api/document_export.py",
    "backend_api/video_service.py",
    "backend_api/tests/test_data_protection_health_contract.py",
    "EndoscopyAI_Software/main.py",
    "EndoscopyAI_Software/core/data_protection.py",
    "EndoscopyAI_Software/tests/test_data_protection.py",
    "EndoscopyAI_Software/models/endoscopy_multiclass_current_best.pt",
    "EndoscopyAI_Software/models/endoscopy_polyp_specialist_v23.pt",
    "EndoscopyAI_Software/models/endoscopy_multiclass_v15_recovered_candidate.pt",
    "EndoscopyAI_Software/ocr_models/ocr_model_manifest.json",
    "EndoscopyAI_Software/scripts/endoscopy_v24_ensemble_runtime.py",
    "rules/endoscopy_rules.json",
    "rules/fusion_eval_cases.json",
    "rules/report_rule_eval_cases.json",
    "rules/report_rule_extended_scenario_cases.json",
    "rules/report_rule_ocr_noise_cases.json",
    "rules/report_rule_same_scene_cases.json",
    "src/ocr_report.py",
    "tools/evaluate_report_rules.py",
    "workstation-desktop/package-lock.json",
    "workstation-desktop/design/brand/medical-ai-workstation-icon-master.png",
    "workstation-desktop/public/favicon.ico",
    "workstation-desktop/public/image-3d-demo/images/video_keyframe_16963978-a8e4-4769-a5de-b7585c7323a5.jpg",
    "workstation-desktop/src/App.tsx",
    "workstation-desktop/src-tauri/Cargo.lock",
    "workstation-desktop/src-tauri/tauri.conf.json",
    "workstation-desktop/src-tauri/src/main.rs",
    "workstation-desktop/scripts/build_release_on_clean_windows.ps1",
    "workstation-desktop/scripts/audit_database_protection.py",
    "workstation-desktop/scripts/test_cloud_ai_release_contract.ps1",
    "workstation-desktop/scripts/verify_cloud_ai_contract.mjs",
    "workstation-desktop/scripts/verify_batch_analysis_contract.mjs",
    "workstation-desktop/scripts/verify_medical_scope_contract.mjs",
    "workstation-desktop/scripts/run_ui_audit_with_server.ps1",
    "workstation-desktop/scripts/serve_dist_for_audit.mjs",
    "workstation-desktop/acceptance/lock-approval.json",
    "workstation-desktop/acceptance/python-wheelhouse-manifest.json",
    "skills/medical-workstation-frontend/SKILL.md",
    "skills/medical-workstation-frontend/references/ui-review-checklist.md",
    "skills/medical-workstation-frontend/scripts/ui_audit.js"
)
$forbidden = @(
    '(^|/)(?:node_modules|dist|target|\.build|__pycache__|\.pytest_cache)(/|$)',
    '(^|/)src-tauri/resources/backend(/|$)',
    '(^|/)acceptance/(?:evidence|build-logs|screenshots)(/|$)',
    '(^|/)(?:logs|outputs|input_images)(/|$)',
    '\.(?:pyc|pyo|sqlite|sqlite3|db|log)$',
    '\.(?:exe|msi)$'
)

$seen = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
$records = @($manifest.files)
if ($records.Count -ne [int]$manifest.file_count) { throw "Manifest file count is inconsistent." }
$observedBytes = [long]0
foreach ($record in $records) {
    $relative = ([string]$record.path).Replace('\', '/')
    if ([string]::IsNullOrWhiteSpace($relative) -or $relative.StartsWith('/') -or $relative -match '(^|/)\.\.(/|$)' -or -not $seen.Add($relative)) {
        throw "Unsafe or duplicate source handoff path: $relative"
    }
    foreach ($pattern in $forbidden) {
        if ($relative -match $pattern) { throw "Forbidden generated or private file in source handoff: $relative" }
    }
    $path = [IO.Path]::GetFullPath((Join-Path $BundleRoot $relative.Replace('/', '\')))
    if (-not $path.StartsWith($BundleRoot + '\', [StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Manifest file is missing or escaped the bundle: $relative"
    }
    $item = Get-Item -LiteralPath $path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Reparse points are forbidden in the source handoff: $relative" }
    if ($item.Length -ne [long]$record.bytes -or [string]$record.sha256 -notmatch '^[0-9A-Fa-f]{64}$' -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne [string]$record.sha256) {
        throw "Source handoff file integrity failed: $relative"
    }
    if ($CompareToWorkspace -and $relative -ne "README_CLEAN_WINDOWS_HANDOFF.md") {
        $sourcePath = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot $relative.Replace('/', '\')))
        if (-not $sourcePath.StartsWith($WorkspaceRoot + '\', [StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
            throw "Current workspace source is missing for handoff freshness: $relative"
        }
        if ((Get-Item -LiteralPath $sourcePath).Length -ne $item.Length -or (Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash -ne [string]$record.sha256) {
            throw "Source handoff is stale relative to the current workspace: $relative"
        }
    }
    $observedBytes += $item.Length
}
foreach ($relative in $required) {
    if (-not $seen.Contains($relative)) { throw "Required clean-build input is missing from the handoff: $relative" }
}
if ($observedBytes -ne [long]$manifest.total_bytes) { throw "Manifest total byte count is inconsistent." }

$actualFiles = @(Get-ChildItem -LiteralPath $BundleRoot -File -Recurse -Force)
if ($actualFiles.Count -ne $records.Count + 1) { throw "Source handoff contains an unmanifested or missing file." }
foreach ($file in $actualFiles) {
    if ($file.FullName -eq $manifestPath) { continue }
    $relative = $file.FullName.Substring($BundleRoot.Length + 1).Replace('\', '/')
    if (-not $seen.Contains($relative)) { throw "Unmanifested source handoff file: $relative" }
}

$canonical = ($records | ForEach-Object { "{0}|{1}|{2}" -f ([string]$_.path).Replace('\', '/'), [string]$_.sha256, [long]$_.bytes }) -join "`n"
$hasher = [Security.Cryptography.SHA256]::Create()
try { $treeHash = ([BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($canonical)))).Replace('-', '') }
finally { $hasher.Dispose() }
if ($treeHash -ne [string]$manifest.tree_sha256) { throw "Source handoff tree hash is invalid." }

$wheelManifestPath = Join-Path $BundleRoot "workstation-desktop\acceptance\python-wheelhouse-manifest.json"
$wheelManifest = Get-Content -LiteralPath $wheelManifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
foreach ($wheel in @($wheelManifest.files)) {
    $relative = "workstation-desktop/acceptance/dependency-wheelhouse/$([string]$wheel.name)"
    if (-not $seen.Contains($relative)) { throw "Approved offline wheel is missing from the source handoff: $([string]$wheel.name)" }
}

Write-Host "Clean Windows source handoff integrity passed." -ForegroundColor Green
Write-Host "Files: $($records.Count); bytes: $observedBytes; tree SHA-256: $treeHash" -ForegroundColor Green
Write-Host "Runtime acceptance remains not_tested." -ForegroundColor Yellow
if ($CompareToWorkspace) { Write-Host "Source handoff matches the current workspace allowlist." -ForegroundColor Green }
