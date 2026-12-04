[CmdletBinding()]
param(
    [string]$DesktopRoot = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$WorkspaceRoot = Split-Path -Parent $DesktopRoot

$mainPath = Join-Path $DesktopRoot "src-tauri\src\main.rs"
if (-not (Test-Path -LiteralPath $mainPath -PathType Leaf)) {
    throw "Tauri launcher source is missing: $mainPath"
}

$source = Get-Content -LiteralPath $mainPath -Encoding UTF8 -Raw
$required = @(
    'const REPORT_RULES_PATH_ENV: &str = "ENDOSCOPY_AI_REPORT_RULES_PATH";',
    'report_rules_root.join("rules").join("endoscopy_rules.json")',
    'command.env_remove(REPORT_RULES_PATH_ENV);',
    'command.env(REPORT_RULES_PATH_ENV, &report_rules_path);',
    'bind_report_rules_path(&mut command, &legacy_root)?;',
    'malicious_parent_rule_path_is_not_passed_to_sidecar',
    'report_rules_sidecar_env_probe'
)
foreach ($needle in $required) {
    if (-not $source.Contains($needle)) {
        throw "Report-rules sidecar contract is missing: $needle"
    }
}

$removeIndex = $source.IndexOf('command.env_remove(REPORT_RULES_PATH_ENV);')
$bindIndex = $source.IndexOf('command.env(REPORT_RULES_PATH_ENV, &report_rules_path);')
if ($removeIndex -lt 0 -or $bindIndex -le $removeIndex) {
    throw "The inherited report-rules variable is not removed before the audited path is bound."
}

foreach ($forbiddenRead in @(
    'env::var(REPORT_RULES_PATH_ENV',
    'env::var_os(REPORT_RULES_PATH_ENV',
    'env::var("ENDOSCOPY_AI_REPORT_RULES_PATH"',
    'env::var_os("ENDOSCOPY_AI_REPORT_RULES_PATH"'
)) {
    if ($source.Contains($forbiddenRead)) {
        throw "The Tauri launcher reads a report-rules override from its parent environment: $forbiddenRead"
    }
}

$rulesPath = Join-Path $WorkspaceRoot "rules\endoscopy_rules.json"
if (-not (Test-Path -LiteralPath $rulesPath -PathType Leaf)) {
    throw "Audited report-rules file is missing: $rulesPath"
}
$rules = Get-Content -LiteralPath $rulesPath -Encoding UTF8 -Raw | ConvertFrom-Json
$policy = $rules.priority_policy
if (-not $policy -or [string]::IsNullOrWhiteSpace([string]$policy.version)) {
    throw "Report review priority policy is missing a version."
}
if ([string]$policy.validation_status -cne "internal_validation_only") {
    throw "Report review priority policy must remain marked as internal validation only."
}
if ([string]$policy.scope_code -cne "review_priority_not_clinical_risk") {
    throw "Report review priority policy does not state its non-clinical-risk scope."
}
if ([double]$policy.thresholds.small_single_polyp_max_mm_exclusive -ge [double]$policy.thresholds.large_polyp_review_mm_inclusive) {
    throw "Report review priority thresholds are invalid."
}

Write-Host "Report-rules sidecar environment contract passed." -ForegroundColor Green
