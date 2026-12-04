[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$Python = "",
    [string]$OutputRoot = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$OutputEncoding = [Console]::OutputEncoding
$env:PYTHONUTF8 = "1"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
$evaluator = Join-Path $WorkspaceRoot "tools\evaluate_report_rules.py"
if (-not (Test-Path -LiteralPath $evaluator -PathType Leaf)) {
    throw "Report-rule evaluator is missing: $evaluator"
}

if (-not $Python) {
    $pythonCandidates = @(
        $env:WORKSTATION_RULE_GATE_PYTHON,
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
if (-not $Python -or -not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "A Python runtime with NumPy and Pillow is required for the report-rule release contract."
}

if (-not $OutputRoot) { $OutputRoot = Join-Path $DesktopRoot ".build\report-rule-gate" }
New-Item -ItemType Directory -Path $OutputRoot -Force | Out-Null
$jsonPath = Join-Path $OutputRoot "metrics.json"
$csvPath = Join-Path $OutputRoot "cases.csv"
$reportPath = Join-Path $OutputRoot "report.md"

& $Python $evaluator --json $jsonPath --csv $csvPath --report $reportPath
if ($LASTEXITCODE -ne 0) { throw "Report-rule evaluator rejected one or more engine matrices." }
foreach ($path in @($jsonPath, $csvPath, $reportPath)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Report-rule evidence is missing: $path" }
}

$metrics = Get-Content -LiteralPath $jsonPath -Encoding UTF8 -Raw | ConvertFrom-Json
$required = [ordered]@{
    legacy_ocr_report = [ordered]@{ total = 28; entrypoint = "src.ocr_report.analyze_report_text" }
    desktop_core_rule_engine = [ordered]@{ total = 51; entrypoint = "core.rule_engine.parse_report_text" }
}
$expectedTotal = [int]$required.legacy_ocr_report.total + [int]$required.desktop_core_rule_engine.total
function Assert-IndependentEngineMetrics([object]$Metrics, [switch]$Quiet) {
    if ([int]$Metrics.total -ne $expectedTotal -or [int]$Metrics.passed -ne $expectedTotal -or [int]$Metrics.failed -ne 0) {
        throw "The fixed $expectedTotal-case matrix did not pass in full."
    }
    if (-not $Metrics.acceptance.passed -or -not $Metrics.matrix_contract.passed) {
        throw "Global or fixed-matrix report-rule acceptance failed."
    }
    $actualEngineNames = @($Metrics.engines.PSObject.Properties.Name | Sort-Object)
    $requiredEngineNames = @($required.Keys | Sort-Object)
    if (($actualEngineNames -join '|') -cne ($requiredEngineNames -join '|')) {
        throw "The evaluator did not report exactly the two audited engines."
    }
    foreach ($engineName in $required.Keys) {
        $engine = $Metrics.engines.$engineName
        $expectation = $required[$engineName]
        if (-not $engine) { throw "Required engine result is missing: $engineName" }
        if ([int]$engine.total -ne $expectation.total -or [int]$engine.passed -ne $expectation.total -or [int]$engine.failed -ne 0) {
            throw "Engine did not independently pass its fixed matrix: $engineName"
        }
        if (-not $engine.passed_acceptance -or [string]$engine.entrypoint -cne $expectation.entrypoint) {
            throw "Engine acceptance or entrypoint mismatch: $engineName"
        }
        if ([int]$Metrics.matrix_contract.required_engine_counts.$engineName -ne $expectation.total) {
            throw "Fixed matrix count is not recorded for engine: $engineName"
        }
        if (-not $Quiet) {
            Write-Host ("PASS: {0} [{1}] {2}/{2}" -f $engineName, $expectation.entrypoint, $expectation.total) -ForegroundColor Green
        }
    }
}

Assert-IndependentEngineMetrics $metrics

$maskedFailure = $metrics | ConvertTo-Json -Depth 100 | ConvertFrom-Json
$maskedFailure.engines.desktop_core_rule_engine.passed = [int]$required.desktop_core_rule_engine.total - 1
$maskedFailure.engines.desktop_core_rule_engine.failed = 1
$maskedFailure.engines.desktop_core_rule_engine.passed_acceptance = $false
$maskedFailureRejected = $false
try { Assert-IndependentEngineMetrics $maskedFailure -Quiet } catch { $maskedFailureRejected = $true }
if (-not $maskedFailureRejected) { throw "A failing core engine was masked by the aggregate $expectedTotal/$expectedTotal score." }
Write-Host (
    "PASS: aggregate {0}/{0} cannot mask a core-engine {1}/{2} failure." -f
    $expectedTotal, ([int]$required.desktop_core_rule_engine.total - 1), $required.desktop_core_rule_engine.total
) -ForegroundColor Green

$missingLegacy = $metrics | ConvertTo-Json -Depth 100 | ConvertFrom-Json
$missingLegacy.engines.PSObject.Properties.Remove("legacy_ocr_report")
$missingEngineRejected = $false
try { Assert-IndependentEngineMetrics $missingLegacy -Quiet } catch { $missingEngineRejected = $true }
if (-not $missingEngineRejected) { throw "A missing legacy engine was masked by the aggregate score." }
Write-Host "PASS: aggregate results cannot mask a missing legacy engine." -ForegroundColor Green

$ids = @($metrics.rows | ForEach-Object { [string]$_.id })
if ($ids.Count -ne $expectedTotal -or @($ids | Sort-Object -Unique).Count -ne $expectedTotal) {
    throw "The $expectedTotal report-rule cases must have unique, non-empty IDs."
}
Write-Host "PASS: fixed $expectedTotal-case report-rule matrix is independently green for both engines." -ForegroundColor Green
Write-Host "Evidence: $jsonPath"
