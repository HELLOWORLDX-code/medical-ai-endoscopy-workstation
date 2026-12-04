[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BackendFolder,
    [Parameter(Mandatory = $true)][string]$EndoscopyImage,
    [Parameter(Mandatory = $true)][string]$ReportImage,
    [Parameter(Mandatory = $true)][string]$ReportPdf,
    [Parameter(Mandatory = $true)][string]$ExpectedReportImageRule,
    [Parameter(Mandatory = $true)][string]$ExpectedReportPdfRule,
    [Parameter(Mandatory = $true)][string]$EvidenceRoot,
    [Parameter(Mandatory = $true)][string]$CandidateManifest,
    [Parameter(Mandatory = $true)][switch]$ConfirmDeidentifiedSamples,
    [int]$ImageTimeoutSeconds = 240,
    [int]$OcrTimeoutSeconds = 300,
    [int]$CancellationGraceSeconds = 120,
    [switch]$PreserveFailureRuntime
)

$ErrorActionPreference = "Stop"
$notice = [Text.Encoding]::UTF8.GetString(
    [Convert]::FromBase64String("QUnnu5Pmnpzku4XkvpvljLvnlJ/lpI3moLjlj4LogIPvvIzkuI3kvZzkuLrni6znq4vor4rmlq3nu5PorrrjgII=")
)
if (-not $ConfirmDeidentifiedSamples) { throw "Only deidentified, authorized acceptance samples may be used." }
if ([string]::IsNullOrWhiteSpace($ExpectedReportImageRule) -or [string]::IsNullOrWhiteSpace($ExpectedReportPdfRule) -or $ExpectedReportImageRule -eq $ExpectedReportPdfRule) {
    throw "Acceptance must use two reports with different expected rule identifiers."
}
$backendFolderPath = (Resolve-Path -LiteralPath $BackendFolder).Path
$candidatePath = (Resolve-Path -LiteralPath $CandidateManifest).Path
$candidate = Get-Content -LiteralPath $candidatePath -Encoding UTF8 -Raw | ConvertFrom-Json
$candidateBackendFiles = @{}
$backendMarker = "medical-ai-local-backend/"
foreach ($record in @($candidate.source.backend_tree.files)) {
    $recordPath = ([string]$record.path).Replace('\', '/')
    $markerIndex = $recordPath.IndexOf($backendMarker, [StringComparison]::OrdinalIgnoreCase)
    if ($markerIndex -lt 0) { throw "Candidate backend record is outside the packaged backend tree." }
    $relative = $recordPath.Substring($markerIndex + $backendMarker.Length)
    if ($candidateBackendFiles.ContainsKey($relative)) { throw "Candidate backend tree contains a duplicate path: $relative" }
    $candidateBackendFiles[$relative] = $record
}
$actualBackendFiles = @(Get-ChildItem -LiteralPath $backendFolderPath -File -Recurse -Force)
if ($actualBackendFiles.Count -ne $candidateBackendFiles.Count) { throw "AI acceptance backend differs from the release candidate file count." }
foreach ($file in $actualBackendFiles) {
    $relative = $file.FullName.Substring($backendFolderPath.Length).TrimStart('\').Replace('\', '/')
    if (-not $candidateBackendFiles.ContainsKey($relative)) { throw "AI acceptance backend contains a file outside the release candidate: $relative" }
    $record = $candidateBackendFiles[$relative]
    if ($file.Length -ne [long]$record.bytes -or (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ne [string]$record.sha256) { throw "AI acceptance backend file differs from the release candidate: $relative" }
}
foreach ($path in @($EndoscopyImage, $ReportImage, $ReportPdf)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Acceptance sample is missing: $path" }
}
$endoscopyPath = (Resolve-Path -LiteralPath $EndoscopyImage).Path
$reportImagePath = (Resolve-Path -LiteralPath $ReportImage).Path
$reportPdfPath = (Resolve-Path -LiteralPath $ReportPdf).Path
if ([IO.Path]::GetExtension($reportPdfPath).ToLowerInvariant() -ne ".pdf") { throw "ReportPdf must be a PDF file." }
$imageExtensions = @(".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")
if ($imageExtensions -notcontains [IO.Path]::GetExtension($endoscopyPath).ToLowerInvariant()) { throw "EndoscopyImage must use a supported image extension." }
if ($imageExtensions -notcontains [IO.Path]::GetExtension($reportImagePath).ToLowerInvariant()) { throw "ReportImage must be a real report image, not a PDF." }

$evidenceRootPath = [IO.Path]::GetFullPath($EvidenceRoot)
if (-not (Test-Path -LiteralPath $evidenceRootPath -PathType Container)) { New-Item -ItemType Directory -Path $evidenceRootPath | Out-Null }
foreach ($name in @("image_inference--result.json", "ocr_image--result.json", "ocr_pdf--result.json")) {
    if (Test-Path -LiteralPath (Join-Path $evidenceRootPath $name)) { throw "Refusing to overwrite existing AI acceptance evidence: $name" }
}
$runtimeRoot = Join-Path $evidenceRootPath "runtime-private"
$runtimeRoot = [IO.Path]::GetFullPath($runtimeRoot)
if (Test-Path -LiteralPath $runtimeRoot) { throw "Private AI acceptance runtime directory already exists: $runtimeRoot" }
$dataRoot = Join-Path $runtimeRoot "data"
New-Item -ItemType Directory -Path $dataRoot -Force | Out-Null
$executable = Join-Path $backendFolderPath "medical-ai-local-backend.exe"
if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) { throw "Packaged backend executable is missing: $executable" }
$legacyRoot = Join-Path $backendFolderPath "_internal\EndoscopyAI_Software"
if (-not (Test-Path -LiteralPath $legacyRoot -PathType Container)) { $legacyRoot = Join-Path $backendFolderPath "EndoscopyAI_Software" }
if (-not (Test-Path -LiteralPath $legacyRoot -PathType Container)) { throw "Packaged AI resources are missing." }

$readyFile = Join-Path $runtimeRoot "backend-ready.json"
$stdout = Join-Path $runtimeRoot "backend.stdout.log"
$stderr = Join-Path $runtimeRoot "backend.stderr.log"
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
    $parameters = @{ Method = $Method; Uri = $Uri; Headers = @{ "X-Workstation-Token" = $token }; TimeoutSec = 20 }
    if ($null -ne $Body) {
        $parameters["ContentType"] = "application/json; charset=utf-8"
        $parameters["Body"] = $Body | ConvertTo-Json -Depth 8 -Compress
    }
    # Windows PowerShell 5.1 may decode UTF-8 JSON as the active ANSI code
    # page when application/json omits a charset. Read response bytes directly
    # so acceptance observes exactly what the React/Tauri fetch client sees.
    $response = Invoke-WebRequest @parameters -UseBasicParsing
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
    $cancelDeadline = [DateTimeOffset]::Now.AddSeconds($CancellationGraceSeconds)
    do {
        try {
            $cancelledTask = Invoke-LocalApi "Get" "$BaseUri/api/v1/analysis/jobs/$TaskId"
            if ([string]$cancelledTask.state -in @("cancelled", "failed", "completed")) { throw "Analysis task exceeded its acceptance timeout and reached terminal state: $($cancelledTask.state)" }
        } catch {
            if ($_.Exception.Message.StartsWith("Analysis task exceeded", [StringComparison]::Ordinal)) { throw }
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTimeOffset]::Now -lt $cancelDeadline)
    throw "Analysis task timed out and did not reach a terminal state after cancellation: $TaskId"
}

function Run-Analysis([string]$BaseUri, [string]$SourcePath, [ValidateSet("image", "ocr")][string]$Kind, [ValidateSet("image", "report")][string]$ExpectedMediaKind, [int]$TimeoutSeconds) {
    $grant = Invoke-LocalApi "Post" "$BaseUri/api/v1/media/grants" @{ source_path = $SourcePath }
    if ([string]::IsNullOrWhiteSpace([string]$grant.grant_id)) { throw "Backend did not create a local-file grant." }
    if ([string]$grant.media_kind -ne $ExpectedMediaKind) { throw "Backend media sniffing did not confirm expected $ExpectedMediaKind input." }
    $route = if ($Kind -eq "image") { "image" } else { "report-ocr" }
    $request = @{ source_grant_id = [string]$grant.grant_id }
    if ($Kind -eq "image") { $request["use_gpu"] = $true }
    $started = Invoke-LocalApi "Post" "$BaseUri/api/v1/analysis/$route/jobs" $request
    if ([string]::IsNullOrWhiteSpace([string]$started.task_id)) { throw "Backend did not create an analysis task." }
    $task = Wait-AnalysisTask $BaseUri ([string]$started.task_id) $TimeoutSeconds
    if ([string]$task.state -ne "completed" -or $null -eq $task.result) {
        $errorCode = if ($null -ne $task.error) { [string]$task.error.code } else { "UNKNOWN" }
        $errorMessage = if ($null -ne $task.error) { [string]$task.error.message } else { [string]$task.message }
        throw "Packaged $Kind analysis failed: $errorCode - $errorMessage"
    }
    if ([string]$task.result.notice -ne $notice) {
        throw "Packaged $Kind result is missing the mandatory medical notice. Observed: $([string]$task.result.notice)"
    }
    return $task
}

function Normalized-SuggestionSignature([object[]]$Suggestions) {
    $normalized = @($Suggestions | ForEach-Object { ([string]$_).ToLowerInvariant() -replace '[\p{P}\p{Z}\s]+', '' } | Where-Object { $_ } | Sort-Object -Unique)
    return $normalized | ConvertTo-Json -Compress
}

function Assert-NoSensitiveValue([object]$Value, [string[]]$Secrets, [string]$Location = "result") {
    if ($null -eq $Value) { return }
    if ($Value -is [string]) {
        foreach ($secret in $Secrets) { if (-not [string]::IsNullOrEmpty($secret) -and $Value.IndexOf($secret, [StringComparison]::OrdinalIgnoreCase) -ge 0) { throw "AI acceptance result leaked a token or local source path at $Location." } }
        if ($Value -match '(?i)(?:[A-Z]:[\\/]|\\\\[^\\]+\\|/Users/|/home/)') { throw "AI acceptance result exposed an absolute local path at $Location." }
        return
    }
    if ($Value -is [System.Collections.IDictionary]) { foreach ($key in $Value.Keys) { Assert-NoSensitiveValue $Value[$key] $Secrets "$Location.$key" }; return }
    if ($Value -is [System.Collections.IEnumerable]) { $index = 0; foreach ($item in $Value) { Assert-NoSensitiveValue $item $Secrets "$Location[$index]"; $index += 1 }; return }
    foreach ($property in @($Value.PSObject.Properties)) { Assert-NoSensitiveValue $property.Value $Secrets "$Location.$($property.Name)" }
}

function Write-EvidenceJson([string]$Name, [object]$Task, [string]$SourcePath, [string]$ExpectedRule = "") {
    $record = [ordered]@{
        check_id = $Name
        release_id = [string]$candidate.build_id
        status = "passed"
        observed_at = [DateTimeOffset]::Now.ToString("o")
        task_id = [string]$Task.task_id
        sample = [ordered]@{ sha256 = (Get-FileHash -LiteralPath $SourcePath -Algorithm SHA256).Hash; bytes = (Get-Item -LiteralPath $SourcePath).Length; extension = [IO.Path]::GetExtension($SourcePath).ToLowerInvariant() }
        expected_rule = $ExpectedRule
        result = $Task.result
    }
    $path = Join-Path $evidenceRootPath "$Name--result.json"
    $record | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $path -Encoding UTF8
    return $path
}

$process = $null
$analysisPassed = $false
$processStartedAt = [DateTime]::MinValue
try {
    # Start-Process can fail when a Windows host exposes both Path and PATH.
    # ProcessStartInfo mirrors the Tauri launcher and normalizes inheritance.
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $executable
    $startInfo.WorkingDirectory = $backendFolderPath
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $startInfo
    if (-not $process.Start()) { throw "Packaged backend process could not be started." }
    $processStartedAt = $process.StartTime
    $stdoutTask = $process.StandardOutput.ReadToEndAsync()
    $stderrTask = $process.StandardError.ReadToEndAsync()
    $deadline = [DateTimeOffset]::Now.AddSeconds(45)
    while (-not (Test-Path -LiteralPath $readyFile -PathType Leaf) -and [DateTimeOffset]::Now -lt $deadline) {
        if ($process.HasExited) { throw "Packaged backend exited during AI acceptance startup. See $stderr" }
        Start-Sleep -Milliseconds 250
    }
    if (-not (Test-Path -LiteralPath $readyFile -PathType Leaf)) { throw "Packaged backend did not publish its ready file." }
    $ready = Get-Content -LiteralPath $readyFile -Encoding UTF8 -Raw | ConvertFrom-Json
    if ([int]$ready.pid -ne $process.Id -or [int]$ready.port -le 0) { throw "Packaged backend ready identity is invalid." }
    $baseUri = "http://127.0.0.1:$([int]$ready.port)"
    $health = Invoke-RestMethod -Method Get -Uri "$baseUri/api/v1/health" -TimeoutSec 5
    if ([string]$health.status -ne "ok" -or [string]$health.instance_nonce -ne $nonce -or [bool]$health.model_loaded) { throw "Idle backend health contract failed before AI acceptance." }

    $imageTask = Run-Analysis $baseUri $endoscopyPath "image" "image" $ImageTimeoutSeconds
    if ([string]$imageTask.result.status -notin @("completed", "no_clear_finding")) { throw "Image analysis returned an invalid clinical status." }
    $modelNames = @($imageTask.result.model_versions | ForEach-Object { [string]$_.name })
    foreach ($requiredModel in @("current_best", "polyp_specialist_v23", "v15_residue_specialist")) {
        if ($modelNames -notcontains $requiredModel) { throw "Image analysis did not execute required model: $requiredModel" }
    }
    if ($modelNames.Count -ne 3) { throw "Image analysis reported an unexpected three-model execution set." }
    foreach ($model in @($imageTask.result.model_versions)) { if (-not [bool]$model.ready -or [string]::IsNullOrWhiteSpace([string]$model.version)) { throw "Image analysis reported a model that is not ready or has no version." } }
    $imageEvidence = Write-EvidenceJson "image_inference" $imageTask $endoscopyPath

    $ocrImageTask = Run-Analysis $baseUri $reportImagePath "ocr" "image" $OcrTimeoutSeconds
    if (([string]$ocrImageTask.result.raw_text).Trim().Length -lt 5 -or @($ocrImageTask.result.suggestions).Count -lt 1) { throw "Report-image OCR produced no usable text or structured suggestion." }
    if (@($ocrImageTask.result.matched_rule_ids) -notcontains $ExpectedReportImageRule) { throw "Report-image OCR did not hit its exact expected clinical rule." }
    $ocrImageEvidence = Write-EvidenceJson "ocr_image" $ocrImageTask $reportImagePath $ExpectedReportImageRule

    $ocrPdfTask = Run-Analysis $baseUri $reportPdfPath "ocr" "report" $OcrTimeoutSeconds
    if (([string]$ocrPdfTask.result.raw_text).Trim().Length -lt 5 -or @($ocrPdfTask.result.suggestions).Count -lt 1) { throw "PDF OCR produced no usable text or structured suggestion." }
    if (@($ocrPdfTask.result.matched_rule_ids) -notcontains $ExpectedReportPdfRule) { throw "PDF OCR did not hit its exact expected clinical rule." }
    if ((Normalized-SuggestionSignature @($ocrImageTask.result.suggestions)) -eq (Normalized-SuggestionSignature @($ocrPdfTask.result.suggestions))) { throw "Different report rules produced semantically identical suggestion lists." }
    $ocrPdfEvidence = Write-EvidenceJson "ocr_pdf" $ocrPdfTask $reportPdfPath $ExpectedReportPdfRule

    foreach ($task in @($imageTask, $ocrImageTask, $ocrPdfTask)) { Assert-NoSensitiveValue $task.result @($token, $endoscopyPath, $reportImagePath, $reportPdfPath) }
    $taskArtifacts = Join-Path $dataRoot "task-artifacts"
    if ((Test-Path -LiteralPath $taskArtifacts -PathType Container) -and @(Get-ChildItem -LiteralPath $taskArtifacts -File -Recurse -Force).Count -gt 0) { throw "AI acceptance left copied patient media in task artifacts." }
    if ($process.HasExited) { throw "Packaged backend exited after AI/OCR acceptance tasks." }
    $analysisPassed = $true
}
finally {
    if ($null -ne $process -and -not $process.HasExited) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        $process.WaitForExit(5000) | Out-Null
    }
    # Frozen AI libraries may create a multiprocessing child before a task
    # fails. Restrict cleanup to this exact executable and this test's start
    # time so inherited output pipes cannot keep acceptance blocked forever.
    if ($processStartedAt -ne [DateTime]::MinValue) {
        foreach ($child in @(Get-Process "medical-ai-local-backend" -ErrorAction SilentlyContinue)) {
            try {
                if ($child.Path -eq $executable -and $child.StartTime -ge $processStartedAt) {
                    Stop-Process -Id $child.Id -Force -ErrorAction SilentlyContinue
                }
            } catch { }
        }
    }
    if ($null -ne $process) {
        if ($null -ne $stdoutTask -and $stdoutTask.Wait(5000)) { [IO.File]::WriteAllText($stdout, $stdoutTask.GetAwaiter().GetResult(), (New-Object Text.UTF8Encoding($false))) }
        if ($null -ne $stderrTask -and $stderrTask.Wait(5000)) { [IO.File]::WriteAllText($stderr, $stderrTask.GetAwaiter().GetResult(), (New-Object Text.UTF8Encoding($false))) }
        $process.Dispose()
    }
    foreach ($entry in $oldEnvironment.GetEnumerator()) { [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process") }
    if (-not $analysisPassed) {
        foreach ($name in @("image_inference--result.json", "ocr_image--result.json", "ocr_pdf--result.json")) { Remove-Item -LiteralPath (Join-Path $evidenceRootPath $name) -Force -ErrorAction SilentlyContinue }
    }
    if ((Test-Path -LiteralPath $runtimeRoot) -and -not ($PreserveFailureRuntime -and -not $analysisPassed)) {
        $removed = $false
        foreach ($delay in @(0, 100, 300, 800)) {
            if ($delay -gt 0) { Start-Sleep -Milliseconds $delay }
            try { Remove-Item -LiteralPath $runtimeRoot -Recurse -Force -ErrorAction Stop; $removed = $true; break } catch { }
        }
        if (-not $removed) {
            foreach ($name in @("image_inference--result.json", "ocr_image--result.json", "ocr_pdf--result.json")) { Remove-Item -LiteralPath (Join-Path $evidenceRootPath $name) -Force -ErrorAction SilentlyContinue }
            throw "Private AI acceptance runtime directory could not be removed."
        }
    }
}

Write-Host "Packaged three-model inference, report-image OCR and PDF OCR acceptance passed." -ForegroundColor Green
