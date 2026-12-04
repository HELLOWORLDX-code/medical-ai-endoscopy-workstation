[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Python
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location -LiteralPath $Root
$env:QT_QPA_PLATFORM = "offscreen"
$env:YOLO_CONFIG_DIR = Join-Path $Root "logs\ultralytics_tests"
New-Item -ItemType Directory -Force -Path $env:YOLO_CONFIG_DIR | Out-Null

$CoreModules = @(
    "tests.test_clinical_report",
    "tests.test_core_contracts",
    "tests.test_exam_context",
    "tests.test_exam_store_entities",
    "tests.test_inference_safety",
    "tests.test_installer_contract",
    "tests.test_ocr_page_self_test",
    "tests.test_ocr_release_validator",
    "tests.test_ocr_runtime",
    "tests.test_quality_gate_layout"
)
$GuiModules = @(
    "tests.test_auxiliary_pages_layout",
    "tests.test_gui_smoke",
    "tests.test_primary_navigation",
    "tests.test_review_workflow",
    "tests.test_signed_report_workflow"
)

Write-Host "Running isolated core release tests..." -ForegroundColor Cyan
& $Python -m unittest -q @CoreModules
if ($LASTEXITCODE -ne 0) {
    throw "Core release tests failed."
}

Write-Host "Running isolated GUI release tests..." -ForegroundColor Cyan
foreach ($Module in $GuiModules) {
    Write-Host "  $Module" -ForegroundColor DarkCyan
    & $Python -m unittest -q $Module
    if ($LASTEXITCODE -ne 0) {
        throw "GUI release test module failed: $Module"
    }
}

Write-Host "All isolated release tests passed." -ForegroundColor Green
