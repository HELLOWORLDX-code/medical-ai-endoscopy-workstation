[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
if (-not $Python) { $Python = [string]$env:WORKSTATION_BUILD_PYTHON }
if (-not $Python -or -not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Formal workflow contract tests require the isolated clean-build Python executable."
}

$modules = @(
    "backend_api.tests.test_adapter_notice_contract",
    "backend_api.tests.test_unicode_runtime_contract",
    "backend_api.tests.test_document_export_contract",
    "backend_api.tests.test_report_response_contract",
    "backend_api.tests.test_case_storage_contract",
    "backend_api.tests.test_ocr_only_review_contract",
    "backend_api.tests.test_evidence_fusion_contract",
    "backend_api.tests.test_external_ai_audit_contract",
    "backend_api.tests.test_ocr_mode_contract",
    "backend_api.tests.test_legacy_ocr_fixture_contract",
    "backend_api.tests.test_structured_medical_facts_contract",
    "backend_api.tests.test_video_contract",
    "backend_api.tests.test_reconstruction_contract",
    "backend_api.tests.test_video_keyframe_review_contract",
    "backend_api.tests.test_training_candidate_contract",
    "tests.test_clinical_report"
)
$runner = @"
import os
import sys
import unittest
import json

workspace_root = os.environ["WORKSTATION_CONTRACT_ROOT"]
if not os.path.isdir(workspace_root):
    raise SystemExit("Contract workspace root is invalid.")
sys.path.insert(0, workspace_root)
sys.path.insert(0, os.path.join(workspace_root, "EndoscopyAI_Software"))
from backend_api.tests.model_load_guard import assert_no_model_modules_loaded, install_model_load_guard

install_model_load_guard()
modules = json.loads(os.environ["WORKSTATION_CONTRACT_MODULES"])
suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
result = unittest.TextTestRunner(verbosity=2).run(suite)
assert_no_model_modules_loaded()
if result.skipped:
    raise SystemExit("Formal workflow contract tests skipped required coverage.")
raise SystemExit(0 if result.wasSuccessful() else 1)
"@
$previousContractRoot = [Environment]::GetEnvironmentVariable("WORKSTATION_CONTRACT_ROOT", "Process")
$previousContractModules = [Environment]::GetEnvironmentVariable("WORKSTATION_CONTRACT_MODULES", "Process")
$runnerPath = Join-Path ([IO.Path]::GetTempPath()) ("medical-workstation-contract-" + [Guid]::NewGuid().ToString("N") + ".py")
$outputPath = Join-Path ([IO.Path]::GetTempPath()) ("medical-workstation-contract-" + [Guid]::NewGuid().ToString("N") + ".log")
try {
    $env:WORKSTATION_CONTRACT_ROOT = $WorkspaceRoot
    $env:WORKSTATION_CONTRACT_MODULES = ($modules | ConvertTo-Json -Compress)
    Set-Content -LiteralPath $runnerPath -Value $runner -Encoding UTF8
    Push-Location $WorkspaceRoot
    try {
        # unittest writes normal test progress to stderr. Redirect it at the
        # process boundary so successful tests never become PowerShell errors.
        $command = '""{0}" -I "{1}" > "{2}" 2>&1"' -f $Python, $runnerPath, $outputPath
        & cmd.exe /d /c $command
        $exitCode = $LASTEXITCODE
        $output = if (Test-Path -LiteralPath $outputPath) { Get-Content -LiteralPath $outputPath } else { @() }
    }
    finally {
        Pop-Location
    }
}
finally {
    Remove-Item -LiteralPath $runnerPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $outputPath -Force -ErrorAction SilentlyContinue
    if ($null -eq $previousContractRoot) { Remove-Item Env:WORKSTATION_CONTRACT_ROOT -ErrorAction SilentlyContinue }
    else { $env:WORKSTATION_CONTRACT_ROOT = $previousContractRoot }
    if ($null -eq $previousContractModules) { Remove-Item Env:WORKSTATION_CONTRACT_MODULES -ErrorAction SilentlyContinue }
    else { $env:WORKSTATION_CONTRACT_MODULES = $previousContractModules }
}

$output | ForEach-Object { Write-Host $_ }
if ($exitCode -ne 0) { throw "Formal workflow contract tests failed with exit code $exitCode." }
Write-Host "Formal AI adapter, report and video workflow contracts passed." -ForegroundColor Green
