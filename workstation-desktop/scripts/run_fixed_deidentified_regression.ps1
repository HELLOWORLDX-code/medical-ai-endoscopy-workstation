[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$BackendFolder = "",
    [Parameter(Mandatory = $true)][switch]$ConfirmDeidentifiedSamples,
    [int]$ImageTimeoutSeconds = 300,
    [int]$OcrTimeoutSeconds = 300,
    [switch]$PreserveFailureRuntime
)

$ErrorActionPreference = "Stop"
if (-not $ConfirmDeidentifiedSamples) {
    throw "Fixed regression is restricted to the reviewed deidentified sample pack."
}
if ([string]::IsNullOrWhiteSpace($DesktopRoot)) {
    $DesktopRoot = Split-Path -Parent $PSScriptRoot
}

$desktopPath = (Resolve-Path -LiteralPath $DesktopRoot).Path
$workspaceRoot = (Resolve-Path -LiteralPath (Join-Path $desktopPath "..")).Path
$packRoot = Join-Path $desktopPath "acceptance\fixed-regression"
$manifestPath = Join-Path $packRoot "manifest.json"
$manifest = Get-Content -LiteralPath $manifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
$mandatoryNotice = [string]$manifest.notice
if ([string]::IsNullOrWhiteSpace($mandatoryNotice)) {
    throw "Fixed regression manifest is missing the medical notice."
}

if ([string]::IsNullOrWhiteSpace($BackendFolder)) {
    $BackendFolder = Join-Path $desktopPath "src-tauri\resources\backend\medical-ai-local-backend"
}
$backendPath = (Resolve-Path -LiteralPath $BackendFolder).Path
$executable = Join-Path $backendPath "medical-ai-local-backend.exe"
if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) {
    throw "Packaged local backend is missing: $executable"
}
$legacyRoot = Join-Path $backendPath "_internal\EndoscopyAI_Software"
if (-not (Test-Path -LiteralPath $legacyRoot -PathType Container)) {
    $legacyRoot = Join-Path $backendPath "EndoscopyAI_Software"
}
if (-not (Test-Path -LiteralPath $legacyRoot -PathType Container)) {
    throw "Packaged three-model resources are missing."
}

$modelPaths = [ordered]@{
    current_best = Join-Path $legacyRoot "models\endoscopy_multiclass_current_best.pt"
    polyp_specialist_v23 = Join-Path $legacyRoot "models\endoscopy_polyp_specialist_v23.pt"
    v15_residue_specialist = Join-Path $legacyRoot "models\endoscopy_multiclass_v15_recovered_candidate.pt"
}
foreach ($entry in $modelPaths.GetEnumerator()) {
    if (-not (Test-Path -LiteralPath $entry.Value -PathType Leaf)) {
        throw "Required packaged model is missing: $($entry.Key)"
    }
}

$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$evidenceRoot = Join-Path $packRoot "evidence\run-$timestamp"
New-Item -ItemType Directory -Path $evidenceRoot -Force | Out-Null
$runtimeRoot = Join-Path $evidenceRoot "runtime-private"
$dataRoot = Join-Path $runtimeRoot "data"
New-Item -ItemType Directory -Path $dataRoot -Force | Out-Null

$readyFile = Join-Path $runtimeRoot "backend-ready.json"
$stdoutPath = Join-Path $runtimeRoot "backend.stdout.log"
$stderrPath = Join-Path $runtimeRoot "backend.stderr.log"
$token = [Guid]::NewGuid().ToString("N")
$nonce = [Guid]::NewGuid().ToString("N")
$oldEnvironment = @{}
$environment = [ordered]@{
    WORKSTATION_API_TOKEN = $token
    WORKSTATION_API_PORT = "0"
    WORKSTATION_API_READY_FILE = $readyFile
    WORKSTATION_API_READY_NONCE = $nonce
    WORKSTATION_EXAM_DATABASE = (Join-Path $dataRoot "exam_context.sqlite3")
    ENDOSCOPY_AI_REQUIRE_DATA_PROTECTION = "1"
    ENDOSCOPY_AI_LEGACY_ROOT = $legacyRoot
    ENDOSCOPY_AI_APP_ROOT = $legacyRoot
    ENDOSCOPY_AI_DATA_DIR = $dataRoot
    YOLO_AUTOINSTALL = "false"
    YOLO_VERBOSE = "false"
}
foreach ($entry in $environment.GetEnumerator()) {
    $oldEnvironment[$entry.Key] = [Environment]::GetEnvironmentVariable($entry.Key, "Process")
    [Environment]::SetEnvironmentVariable($entry.Key, [string]$entry.Value, "Process")
}

function Invoke-LocalApi([string]$Method, [string]$Uri, [object]$Body = $null) {
    $parameters = @{
        Method = $Method
        Uri = $Uri
        Headers = @{ "X-Workstation-Token" = $token }
        TimeoutSec = 30
        UseBasicParsing = $true
    }
    if ($null -ne $Body) {
        $parameters["ContentType"] = "application/json; charset=utf-8"
        $parameters["Body"] = $Body | ConvertTo-Json -Depth 10 -Compress
    }
    $response = Invoke-WebRequest @parameters
    $memory = New-Object IO.MemoryStream
    try {
        $response.RawContentStream.Position = 0
        $response.RawContentStream.CopyTo($memory)
        $json = [Text.Encoding]::UTF8.GetString($memory.ToArray())
    }
    finally {
        $memory.Dispose()
    }
    if ([string]::IsNullOrWhiteSpace($json)) { return $null }
    return $json | ConvertFrom-Json
}

function Wait-AnalysisTask([string]$BaseUri, [string]$TaskId, [int]$TimeoutSeconds) {
    $deadline = [DateTimeOffset]::Now.AddSeconds($TimeoutSeconds)
    do {
        $task = Invoke-LocalApi "Get" "$BaseUri/api/v1/analysis/jobs/$TaskId"
        if ([string]$task.state -in @("completed", "failed", "cancelled")) { return $task }
        Start-Sleep -Milliseconds 500
    } while ([DateTimeOffset]::Now -lt $deadline)
    try { [void](Invoke-LocalApi "Delete" "$BaseUri/api/v1/analysis/jobs/$TaskId") } catch { }
    throw "Fixed regression analysis timed out: $TaskId"
}

function Invoke-Analysis(
    [string]$BaseUri,
    [string]$SourcePath,
    [ValidateSet("image", "report-ocr")][string]$Route,
    [int]$TimeoutSeconds
) {
    $grant = Invoke-LocalApi "Post" "$BaseUri/api/v1/media/grants" @{ source_path = $SourcePath }
    if ([string]::IsNullOrWhiteSpace([string]$grant.grant_id)) {
        throw "Backend did not create a local-file grant."
    }
    $request = @{ source_grant_id = [string]$grant.grant_id }
    if ($Route -eq "image") { $request["use_gpu"] = $true }
    $started = Invoke-LocalApi "Post" "$BaseUri/api/v1/analysis/$Route/jobs" $request
    if ([string]::IsNullOrWhiteSpace([string]$started.task_id)) {
        throw "Backend did not create a $Route task."
    }
    $task = Wait-AnalysisTask $BaseUri ([string]$started.task_id) $TimeoutSeconds
    if ([string]$task.state -ne "completed" -or $null -eq $task.result) {
        $code = if ($null -ne $task.error) { [string]$task.error.code } else { "UNKNOWN" }
        $message = if ($null -ne $task.error) { [string]$task.error.message } else { [string]$task.message }
        throw "Fixed regression $Route task failed: $code - $message"
    }
    if ([string]$task.result.notice -ne $mandatoryNotice) {
        throw "Fixed regression result is missing the mandatory medical notice."
    }
    return [ordered]@{ grant = $grant; task = $task }
}

function Assert-ModelExecution([object]$Result, [string]$Scenario) {
    $models = @($Result.model_versions)
    if ($models.Count -eq 0) {
        if ($Scenario -notin @("severe_blur", "underexposure", "report_misupload")) {
            throw "Image result skipped all three models outside an approved quality-gate scenario."
        }
        if (@($Result.findings).Count -gt 0 -or [string]$Result.status -ne "quality_insufficient") {
            throw "Quality-gated input returned findings or a non-safe status."
        }
        return
    }
    $names = @($models | ForEach-Object { [string]$_.name })
    foreach ($required in $modelPaths.Keys) {
        if ($names -notcontains $required) { throw "Image result did not execute required model: $required" }
    }
    if ($models.Count -ne 3) { throw "Image result reported an unexpected model set." }
    foreach ($model in $models) {
        if (-not [bool]$model.ready -or [string]::IsNullOrWhiteSpace([string]$model.version)) {
            throw "Image result reported an unavailable or unversioned model."
        }
    }
}

function Get-HighConfidencePolyp([object[]]$Findings) {
    return @(
        $Findings | Where-Object {
            ([string]$_.label -match "息肉") -and ([double]$_.confidence -ge 0.70)
        }
    )
}

function Get-ResultSignature([object]$Result) {
    $findingParts = @(
        @($Result.findings) |
            ForEach-Object { "$([string]$_.label):$([Math]::Round([double]$_.confidence, 2))" } |
            Sort-Object
    )
    return "$([string]$Result.status)|$($findingParts -join ',')"
}

function Get-DescendantProcessIds([int]$ParentProcessId) {
    $discovered = New-Object Collections.Generic.List[int]
    $pending = New-Object Collections.Generic.Queue[int]
    $pending.Enqueue($ParentProcessId)
    while ($pending.Count -gt 0) {
        $currentParent = $pending.Dequeue()
        try {
            $children = @(
                Get-CimInstance Win32_Process -Filter "ParentProcessId = $currentParent" -ErrorAction Stop
            )
        }
        catch {
            continue
        }
        foreach ($child in $children) {
            $childId = [int]$child.ProcessId
            if ($childId -le 0 -or $discovered.Contains($childId)) { continue }
            $discovered.Add($childId)
            $pending.Enqueue($childId)
        }
    }
    return @($discovered)
}

$process = $null
$stdoutTask = $null
$stderrTask = $null
$passed = $false
$records = New-Object Collections.Generic.List[object]
try {
    foreach ($case in @($manifest.cases)) {
        $samplePath = [IO.Path]::GetFullPath((Join-Path $packRoot ([string]$case.file)))
        $packBoundary = [IO.Path]::GetFullPath($packRoot).TrimEnd('\') + '\'
        if (-not $samplePath.StartsWith($packBoundary, [StringComparison]::OrdinalIgnoreCase)) {
            throw "Fixed regression sample escapes the reviewed pack: $([string]$case.id)"
        }
        if (-not (Test-Path -LiteralPath $samplePath -PathType Leaf)) {
            throw "Fixed regression sample is missing: $([string]$case.id)"
        }
        $actualHash = (Get-FileHash -LiteralPath $samplePath -Algorithm SHA256).Hash
        if ($actualHash -ne [string]$case.sha256) {
            throw "Fixed regression sample hash changed: $([string]$case.id)"
        }
    }

    $startInfo = New-Object Diagnostics.ProcessStartInfo
    $startInfo.FileName = $executable
    $startInfo.WorkingDirectory = $backendPath
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.WindowStyle = [Diagnostics.ProcessWindowStyle]::Hidden
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $process = New-Object Diagnostics.Process
    $process.StartInfo = $startInfo
    if (-not $process.Start()) { throw "Packaged backend process could not be started." }
    $stdoutTask = $process.StandardOutput.ReadToEndAsync()
    $stderrTask = $process.StandardError.ReadToEndAsync()

    $deadline = [DateTimeOffset]::Now.AddSeconds(60)
    while (-not (Test-Path -LiteralPath $readyFile -PathType Leaf) -and [DateTimeOffset]::Now -lt $deadline) {
        if ($process.HasExited) { throw "Packaged backend exited during fixed regression startup." }
        Start-Sleep -Milliseconds 250
    }
    if (-not (Test-Path -LiteralPath $readyFile -PathType Leaf)) {
        throw "Packaged backend did not publish its ready file."
    }
    $ready = Get-Content -LiteralPath $readyFile -Encoding UTF8 -Raw | ConvertFrom-Json
    if ([int]$ready.pid -ne $process.Id -or [int]$ready.port -le 0) {
        throw "Packaged backend ready identity is invalid."
    }
    $baseUri = "http://127.0.0.1:$([int]$ready.port)"
    $health = Invoke-RestMethod -Method Get -Uri "$baseUri/api/v1/health" -TimeoutSec 10
    if ([string]$health.status -ne "ok" -or [string]$health.instance_nonce -ne $nonce) {
        throw "Packaged backend health contract failed."
    }

    foreach ($case in @($manifest.cases)) {
        Write-Host "Running fixed case $([string]$case.id)..." -ForegroundColor Cyan
        $samplePath = [IO.Path]::GetFullPath((Join-Path $packRoot ([string]$case.file)))
        $imageRun = Invoke-Analysis $baseUri $samplePath "image" $ImageTimeoutSeconds
        $result = $imageRun.task.result
        Assert-ModelExecution $result ([string]$case.scenario)
        if ([string]$result.status -notin @("completed", "no_clear_finding", "quality_insufficient")) {
            throw "Case $([string]$case.id) returned an invalid image status."
        }
        $findings = @($result.findings)
        if ([bool]$case.forbid_high_confidence_polyp -and (Get-HighConfidencePolyp $findings).Count -gt 0) {
            throw "Case $([string]$case.id) produced a high-confidence polyp false positive."
        }
        if (-not [string]::IsNullOrWhiteSpace([string]$case.required_label_pattern)) {
            $matching = @(
                $findings | Where-Object {
                    ([string]$_.label -match [string]$case.required_label_pattern) -and
                    ([double]$_.confidence -ge [double]$case.minimum_confidence)
                }
            )
            if ($matching.Count -eq 0) {
                throw "Case $([string]$case.id) did not produce its required review signal."
            }
        }

        $ocrSummary = $null
        if (-not [string]::IsNullOrWhiteSpace([string]$case.ocr_expected_rule)) {
            $ocrRun = Invoke-Analysis $baseUri $samplePath "report-ocr" $OcrTimeoutSeconds
            $ocrResult = $ocrRun.task.result
            if (@($ocrResult.matched_rule_ids) -notcontains [string]$case.ocr_expected_rule) {
                $observedRules = @($ocrResult.matched_rule_ids) -join ","
                throw "Report-misupload recovery expected rule '$([string]$case.ocr_expected_rule)' but observed '$observedRules'."
            }
            if (([string]$ocrResult.raw_text).Trim().Length -lt 5 -or @($ocrResult.suggestions).Count -lt 1) {
                throw "Report-misupload recovery produced no usable structured result."
            }
            $ocrSummary = [ordered]@{
                matched_rule_ids = @($ocrResult.matched_rule_ids)
                risk_level = [string]$ocrResult.risk_level
                scene_id = [string]$ocrResult.scene_id
                suggestion_count = @($ocrResult.suggestions).Count
            }
        }

        $records.Add([ordered]@{
            id = [string]$case.id
            scenario = [string]$case.scenario
            sha256 = [string]$case.sha256
            bytes = (Get-Item -LiteralPath $samplePath).Length
            image = [ordered]@{
                status = [string]$result.status
                signature = Get-ResultSignature $result
                findings = @(
                    $findings | ForEach-Object {
                        [ordered]@{
                            label = [string]$_.label
                            confidence = [Math]::Round([double]$_.confidence, 5)
                            risk_level = [string]$_.risk_level
                            source_models = @($_.source_models)
                        }
                    }
                )
                model_versions = @(
                    @($result.model_versions) | ForEach-Object {
                        [ordered]@{
                            name = [string]$_.name
                            version = [string]$_.version
                            device = [string]$_.device
                        }
                    }
                )
                notice = [string]$result.notice
            }
            ocr_recovery = $ocrSummary
        })
    }

    $signatures = @($records | ForEach-Object { [string]$_.image.signature } | Sort-Object -Unique)
    if ($signatures.Count -lt 3) {
        throw "Fixed regression produced insufficiently differentiated image results."
    }
    $passed = $true
}
finally {
    if ($null -ne $process) {
        $ownedDescendants = @(Get-DescendantProcessIds $process.Id)
        [array]::Reverse($ownedDescendants)
        foreach ($ownedProcessId in $ownedDescendants) {
            Stop-Process -Id $ownedProcessId -Force -ErrorAction SilentlyContinue
        }
        if (-not $process.HasExited) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
            $process.WaitForExit(5000) | Out-Null
        }
    }
    if ($null -ne $process) {
        if ($null -ne $stdoutTask -and $stdoutTask.Wait(5000)) {
            [IO.File]::WriteAllText($stdoutPath, $stdoutTask.GetAwaiter().GetResult(), (New-Object Text.UTF8Encoding($false)))
        }
        if ($null -ne $stderrTask -and $stderrTask.Wait(5000)) {
            [IO.File]::WriteAllText($stderrPath, $stderrTask.GetAwaiter().GetResult(), (New-Object Text.UTF8Encoding($false)))
        }
        $process.Dispose()
    }
    foreach ($entry in $oldEnvironment.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process")
    }

    $modelEvidence = [ordered]@{}
    foreach ($entry in $modelPaths.GetEnumerator()) {
        $modelEvidence[$entry.Key] = [ordered]@{
            sha256 = (Get-FileHash -LiteralPath $entry.Value -Algorithm SHA256).Hash
            bytes = (Get-Item -LiteralPath $entry.Value).Length
        }
    }
    $summary = [ordered]@{
        schema_version = 1
        check_id = "fixed_deidentified_ai_pipeline_regression"
        status = $(if ($passed) { "passed" } else { "failed" })
        generated_at = [DateTimeOffset]::Now.ToString("o")
        backend = [ordered]@{
            sha256 = (Get-FileHash -LiteralPath $executable -Algorithm SHA256).Hash
            bytes = (Get-Item -LiteralPath $executable).Length
        }
        models = $modelEvidence
        sample_count = $records.Count
        results = $records
        notice = $mandatoryNotice
    }
    $summaryPath = Join-Path $evidenceRoot "summary.json"
    $summary | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $summaryPath -Encoding UTF8

    if ((Test-Path -LiteralPath $runtimeRoot) -and -not ($PreserveFailureRuntime -and -not $passed)) {
        Remove-Item -LiteralPath $runtimeRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if (-not $passed) { exit 1 }
Write-Host "Fixed deidentified AI pipeline regression passed." -ForegroundColor Green
Write-Host "Evidence: $evidenceRoot"
