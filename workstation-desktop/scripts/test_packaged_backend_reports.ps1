[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BackendFolder,
    [Parameter(Mandatory = $true)][string]$EndoscopyImage,
    [Parameter(Mandatory = $true)][string]$EvidenceRoot,
    [Parameter(Mandatory = $true)][string]$CandidateManifest,
    [Parameter(Mandatory = $true)][switch]$ConfirmDeidentifiedSample,
    [int]$AnalysisTimeoutSeconds = 240
)

$ErrorActionPreference = "Stop"
if (-not $ConfirmDeidentifiedSample) { throw "Only a deidentified, authorized acceptance image may be used." }
$notice = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String("QUnnu5Pmnpzku4XkvpvljLvnlJ/lpI3moLjlj4LogIPvvIzkuI3kvZzkuLrni6znq4vor4rmlq3nu5PorrrjgII="))
$backendFolderPath = (Resolve-Path -LiteralPath $BackendFolder).Path
$imagePath = (Resolve-Path -LiteralPath $EndoscopyImage).Path
$candidatePath = (Resolve-Path -LiteralPath $CandidateManifest).Path
$candidate = Get-Content -LiteralPath $candidatePath -Encoding UTF8 -Raw | ConvertFrom-Json

$candidateFiles = @{}
$marker = "medical-ai-local-backend/"
foreach ($record in @($candidate.source.backend_tree.files)) {
    $recordPath = ([string]$record.path).Replace('\', '/')
    $index = $recordPath.IndexOf($marker, [StringComparison]::OrdinalIgnoreCase)
    if ($index -lt 0) { throw "Candidate backend record is outside the packaged backend tree." }
    $relative = $recordPath.Substring($index + $marker.Length)
    if ($candidateFiles.ContainsKey($relative)) { throw "Candidate backend tree contains a duplicate path: $relative" }
    $candidateFiles[$relative] = $record
}
$actualFiles = @(Get-ChildItem -LiteralPath $backendFolderPath -File -Recurse -Force)
if ($actualFiles.Count -ne $candidateFiles.Count) { throw "Report acceptance backend differs from the candidate file count." }
foreach ($file in $actualFiles) {
    $relative = $file.FullName.Substring($backendFolderPath.Length).TrimStart('\').Replace('\', '/')
    if (-not $candidateFiles.ContainsKey($relative)) { throw "Report acceptance backend contains an unexpected file: $relative" }
    $record = $candidateFiles[$relative]
    if ($file.Length -ne [long]$record.bytes -or (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ne [string]$record.sha256) {
        throw "Report acceptance backend differs from the candidate: $relative"
    }
}

$evidenceRootPath = [IO.Path]::GetFullPath($EvidenceRoot)
if (Test-Path -LiteralPath $evidenceRootPath) { throw "Refusing to overwrite report acceptance evidence: $evidenceRootPath" }
New-Item -ItemType Directory -Path $evidenceRootPath -Force | Out-Null
$runtimeRoot = Join-Path $evidenceRootPath "runtime-private"
$dataRoot = Join-Path $runtimeRoot "data"
New-Item -ItemType Directory -Path $dataRoot -Force | Out-Null
$executable = Join-Path $backendFolderPath "medical-ai-local-backend.exe"
$legacyRoot = Join-Path $backendFolderPath "_internal\EndoscopyAI_Software"
if (-not (Test-Path -LiteralPath $legacyRoot -PathType Container)) { $legacyRoot = Join-Path $backendFolderPath "EndoscopyAI_Software" }
foreach ($path in @($executable, $imagePath)) { if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required report acceptance input is missing: $path" } }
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
    $parameters = @{ Method = $Method; Uri = $Uri; Headers = @{ "X-Workstation-Token" = $token }; TimeoutSec = 30; UseBasicParsing = $true }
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
    finally { $memory.Dispose() }
    return $json | ConvertFrom-Json
}

function Wait-Task([string]$BaseUri, [string]$TaskId) {
    $deadline = [DateTimeOffset]::Now.AddSeconds($AnalysisTimeoutSeconds)
    do {
        $task = Invoke-LocalApi "Get" "$BaseUri/api/v1/analysis/jobs/$TaskId"
        if ([string]$task.state -in @("completed", "failed", "cancelled")) { return $task }
        Start-Sleep -Milliseconds 500
    } while ([DateTimeOffset]::Now -lt $deadline)
    try { [void](Invoke-LocalApi "Delete" "$BaseUri/api/v1/analysis/jobs/$TaskId") } catch { }
    throw "Packaged report acceptance image analysis timed out."
}

function Save-Artifact([object]$Response, [string]$Format) {
    if ([string]$Response.notice -ne $notice -or [string]$Response.format -ne $Format) { throw "Packaged $Format report response violated its medical contract." }
    $bytes = [Convert]::FromBase64String([string]$Response.content_base64)
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $hash = ([BitConverter]::ToString($hasher.ComputeHash($bytes))).Replace('-', '') }
    finally { $hasher.Dispose() }
    if ($hash -ne [string]$Response.content_sha256) { throw "Packaged $Format report content hash is invalid." }
    if ($Format -eq "pdf" -and ([Text.Encoding]::ASCII.GetString($bytes, 0, [Math]::Min(5, $bytes.Length))) -ne "%PDF-") { throw "Packaged PDF does not have a PDF signature." }
    if ($Format -eq "docx" -and ($bytes.Length -lt 2 -or $bytes[0] -ne 80 -or $bytes[1] -ne 75)) { throw "Packaged DOCX does not have a ZIP signature." }
    if ([string]$Response.preview_html -notlike "*$notice*") { throw "Packaged $Format report preview omitted the medical notice." }
    $artifact = Join-Path $evidenceRootPath ("{0}_export--report.{0}" -f $Format)
    [IO.File]::WriteAllBytes($artifact, $bytes)
    [IO.File]::WriteAllText("$artifact.sha256", "$hash  $([IO.Path]::GetFileName($artifact))`r`n", (New-Object Text.UTF8Encoding($false)))
    return [ordered]@{ report_id = [string]$Response.report_id; export_id = [string]$Response.export_id; format = $Format; file_name = [string]$Response.file_name; bytes = $bytes.Length; sha256 = $hash; report_status = [string]$Response.report_status }
}

$process = $null
$passed = $false
try {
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
    $stdoutTask = $process.StandardOutput.ReadToEndAsync()
    $stderrTask = $process.StandardError.ReadToEndAsync()

    $deadline = [DateTimeOffset]::Now.AddSeconds(45)
    while (-not (Test-Path -LiteralPath $readyFile -PathType Leaf) -and [DateTimeOffset]::Now -lt $deadline) {
        if ($process.HasExited) { throw "Packaged backend exited before report acceptance startup completed." }
        Start-Sleep -Milliseconds 250
    }
    if (-not (Test-Path -LiteralPath $readyFile -PathType Leaf)) { throw "Packaged backend did not publish its ready file." }
    $ready = Get-Content -LiteralPath $readyFile -Encoding UTF8 -Raw | ConvertFrom-Json
    if ([int]$ready.pid -ne $process.Id -or [int]$ready.port -le 0) { throw "Packaged backend ready identity is invalid." }
    $baseUri = "http://127.0.0.1:$([int]$ready.port)"
    $health = Invoke-RestMethod -Method Get -Uri "$baseUri/api/v1/health" -TimeoutSec 5
    if ([string]$health.status -ne "ok" -or [string]$health.instance_nonce -ne $nonce -or [bool]$health.model_loaded) { throw "Idle backend health contract failed before report acceptance." }

    $examId = "ACCEPTANCE-$([Guid]::NewGuid().ToString('N'))"
    $case = Invoke-LocalApi "Post" "$baseUri/api/v1/cases" @{ exam_id = $examId; patient_id = "DEIDENTIFIED-ACCEPTANCE"; accession_number = ""; exam_type = "Endoscopy review"; exam_time = [DateTimeOffset]::Now.ToString("o"); actor = "acceptance-tester" }
    if ([string]$case.exam_id -ne $examId) { throw "Packaged backend did not create the acceptance case." }
    $grant = Invoke-LocalApi "Post" "$baseUri/api/v1/media/grants" @{ source_path = $imagePath }
    if ([string]$grant.media_kind -ne "image") { throw "Acceptance image grant has the wrong media kind." }
    $started = Invoke-LocalApi "Post" "$baseUri/api/v1/analysis/image/jobs" @{ source_grant_id = [string]$grant.grant_id; exam_id = $examId; use_gpu = $true }
    $task = Wait-Task $baseUri ([string]$started.task_id)
    if ([string]$task.state -ne "completed" -or $null -eq $task.result.persistence -or -not [bool]$task.result.persistence.stored) { throw "Packaged image analysis was not persisted to SQLite." }
    if (@($task.result.model_versions).Count -ne 3) { throw "Packaged report acceptance did not execute all three models." }
    $aiRunId = [string]$task.result.persistence.ai_run_id
    if ([string]::IsNullOrWhiteSpace($aiRunId)) { throw "Persisted image analysis has no AI run ID." }

    $review = Invoke-LocalApi "Put" "$baseUri/api/v1/cases/$examId/review" @{ ai_run_id = $aiRunId; decision = "confirmed"; note = "Deidentified acceptance doctor review."; reviewed_by = "acceptance-doctor"; conclusion = "Report pipeline acceptance only; review the complete examination before clinical use."; evidence = "The deidentified image and AI overlay were reviewed for this acceptance run."; external_ai_draft_ids = @() }
    if ([string]$review.exam_id -ne $examId -or [string]$review.sign_status -ne "draft") { throw "Packaged backend did not save a draft doctor review." }
    $signed = Invoke-LocalApi "Post" "$baseUri/api/v1/cases/$examId/review/sign" @{ ai_run_id = $aiRunId; review_id = [string]$review.review_id; signer = "acceptance-doctor" }
    if ([string]$signed.sign_status -ne "signed") { throw "Packaged backend did not sign the doctor review." }

    $reportRecords = @()
    foreach ($format in @("pdf", "docx")) {
        $report = Invoke-LocalApi "Post" "$baseUri/api/v1/reports" @{ exam_id = $examId; ai_run_id = $aiRunId; review_id = [string]$signed.review_id; format = $format }
        $record = Save-Artifact $report $format
        $historical = Invoke-LocalApi "Get" "$baseUri/api/v1/reports/$([string]$report.report_id)"
        if ([string]$historical.content_sha256 -ne [string]$report.content_sha256 -or [string]$historical.report_id -ne [string]$report.report_id) { throw "Historical $format report did not match the generated artifact." }
        $reportRecords += ,$record
    }
    $storedCase = Invoke-LocalApi "Get" "$baseUri/api/v1/cases/$examId"
    if (@($storedCase.reports).Count -lt 2 -or [string]$storedCase.review.sign_status -ne "signed") { throw "SQLite case history did not retain the signed review and both reports." }
    if (-not (Test-Path -LiteralPath (Join-Path $dataRoot "exam_context.sqlite3") -PathType Leaf)) { throw "Packaged report workflow did not create its SQLite database." }

    $summary = [ordered]@{ check_id = "packaged_report_exports"; release_id = [string]$candidate.build_id; status = "passed"; observed_at = [DateTimeOffset]::Now.ToString("o"); exam_id = $examId; ai_run_id = $aiRunId; review_id = [string]$signed.review_id; review_status = [string]$signed.sign_status; model_names = @($task.result.model_versions | ForEach-Object { [string]$_.name }); reports = $reportRecords; notice = $notice }
    $summary | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $evidenceRootPath "packaged_reports--summary.json") -Encoding UTF8
    $passed = $true
}
finally {
    if ($null -ne $process -and -not $process.HasExited) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        $process.WaitForExit(5000) | Out-Null
    }
    if ($null -ne $process) {
        if ($null -ne $stdoutTask) { [IO.File]::WriteAllText($stdout, $stdoutTask.GetAwaiter().GetResult(), (New-Object Text.UTF8Encoding($false))) }
        if ($null -ne $stderrTask) { [IO.File]::WriteAllText($stderr, $stderrTask.GetAwaiter().GetResult(), (New-Object Text.UTF8Encoding($false))) }
        $process.Dispose()
    }
    foreach ($entry in $oldEnvironment.GetEnumerator()) { [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process") }
    if (Test-Path -LiteralPath $runtimeRoot) { Remove-Item -LiteralPath $runtimeRoot -Recurse -Force }
    if (-not $passed) {
        Get-ChildItem -LiteralPath $evidenceRootPath -File -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
    }
}

Write-Host "Packaged SQLite review, signed report, PDF and DOCX export acceptance passed." -ForegroundColor Green
