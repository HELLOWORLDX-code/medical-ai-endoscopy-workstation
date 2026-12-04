[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BackendFolder,
    [Parameter(Mandatory = $true)][string]$EvidenceRoot,
    [string]$EvidenceLog = "",
    [string]$ReleaseId = "",
    [string]$NsisSha256 = "",
    [switch]$CleanupEvidenceRoot
)

$ErrorActionPreference = "Stop"
$backendFolderPath = (Resolve-Path -LiteralPath $BackendFolder).Path
$evidenceRootPath = [IO.Path]::GetFullPath($EvidenceRoot)
New-Item -ItemType Directory -Path $evidenceRootPath -Force | Out-Null
$executable = Join-Path $backendFolderPath "medical-ai-local-backend.exe"
if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) { throw "Packaged backend executable is missing: $executable" }
$legacyRoot = Join-Path $backendFolderPath "_internal\EndoscopyAI_Software"
if (-not (Test-Path -LiteralPath $legacyRoot -PathType Container)) { $legacyRoot = Join-Path $backendFolderPath "EndoscopyAI_Software" }
if (-not (Test-Path -LiteralPath $legacyRoot -PathType Container)) { throw "Packaged preserved-business resources are missing." }

$readyFile = Join-Path $evidenceRootPath "backend-ready.json"
$stdout = Join-Path $evidenceRootPath "backend-startup.stdout.log"
$stderr = Join-Path $evidenceRootPath "backend-startup.stderr.log"
$dataRoot = Join-Path $evidenceRootPath "data"
New-Item -ItemType Directory -Path $dataRoot -Force | Out-Null
if ($EvidenceLog) {
    if ([string]::IsNullOrWhiteSpace($ReleaseId) -or $ReleaseId -match '[\r\n]' -or $NsisSha256 -notmatch '^[0-9A-Fa-f]{64}$') {
        throw "Release-bound startup evidence requires a release ID and exact NSIS SHA-256."
    }
    $evidenceLogPath = [IO.Path]::GetFullPath($EvidenceLog)
    $runtimeEvidencePrefix = $evidenceRootPath.TrimEnd([char]'\') + [string][IO.Path]::DirectorySeparatorChar
    if ($evidenceLogPath.StartsWith($runtimeEvidencePrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Startup evidence log must be outside the disposable runtime evidence directory."
    }
    if (Test-Path -LiteralPath $evidenceLogPath) { throw "Refusing to overwrite existing startup evidence log: $evidenceLogPath" }
}
$token = [Guid]::NewGuid().ToString("N")
$nonce = [Guid]::NewGuid().ToString("N")
$oldEnvironment = @{}
$environment = [ordered]@{
    WORKSTATION_API_TOKEN = $token
    WORKSTATION_API_PORT = "0"
    WORKSTATION_API_READY_FILE = $readyFile
    WORKSTATION_API_READY_NONCE = $nonce
    WORKSTATION_EXAM_DATABASE = (Join-Path $dataRoot "exam_context.sqlite3")
    ENDOSCOPY_AI_LEGACY_ROOT = $legacyRoot
    ENDOSCOPY_AI_APP_ROOT = $legacyRoot
    ENDOSCOPY_AI_DATA_DIR = $dataRoot
    ENDOSCOPY_AI_REQUIRE_DATA_PROTECTION = "1"
    YOLO_AUTOINSTALL = "false"
    YOLO_VERBOSE = "false"
}
foreach ($entry in $environment.GetEnumerator()) {
    $oldEnvironment[$entry.Key] = [Environment]::GetEnvironmentVariable($entry.Key, "Process")
    [Environment]::SetEnvironmentVariable($entry.Key, [string]$entry.Value, "Process")
}

$process = $null
$startupPassed = $false
$startupEvidenceLines = $null
try {
    # Start-Process can fail on Windows hosts that expose both Path and PATH.
    # ProcessStartInfo normalizes the inherited environment and is therefore
    # more representative of how the desktop launcher starts the sidecar.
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
    $deadline = [DateTimeOffset]::Now.AddSeconds(30)
    while (-not (Test-Path -LiteralPath $readyFile -PathType Leaf) -and [DateTimeOffset]::Now -lt $deadline) {
        if ($process.HasExited) { throw "Packaged backend exited before writing its ready file. See $stderr" }
        Start-Sleep -Milliseconds 250
    }
    if (-not (Test-Path -LiteralPath $readyFile -PathType Leaf)) { throw "Packaged backend startup timed out before the ready handshake." }
    $ready = Get-Content -LiteralPath $readyFile -Encoding UTF8 -Raw | ConvertFrom-Json
    if ([int]$ready.pid -ne $process.Id -or [int]$ready.port -le 0) { throw "Packaged backend ready-file PID or port is invalid." }
    $health = Invoke-RestMethod -Method Get -Uri ("http://127.0.0.1:{0}/api/v1/health" -f $ready.port) -TimeoutSec 5
    if ([string]$health.status -ne "ok" -or [string]$health.instance_nonce -ne $nonce) { throw "Packaged backend health identity check failed." }
    $modelLoaded = $health.PSObject.Properties["model_loaded"]
    if ($null -eq $modelLoaded -or $modelLoaded.Value -isnot [bool] -or [bool]$modelLoaded.Value) {
        throw "Packaged backend health response must explicitly report model_loaded=false during the idle startup check."
    }
    if ([string]$health.data_at_rest_protection -ne "windows_user_dpapi_v1") {
        throw "Packaged backend must require Windows user-level encryption for clinical data."
    }
    if ($health.data_protection_verified -isnot [bool] -or -not [bool]$health.data_protection_verified) {
        throw "Packaged backend must complete a Windows DPAPI round-trip self-test before reporting ready."
    }
    if ($process.HasExited) { throw "Packaged backend exited immediately after its health check." }
    $startupPassed = $true
    if ($EvidenceLog) {
        $startupEvidenceLines = @(
            "CHECK_ID=backend_idle_no_model_load",
            "STATUS=PASSED",
            "RELEASE_ID=$ReleaseId",
            "NSIS_SHA256=$NsisSha256",
            "MODEL_LOADED=false",
            "HEALTH_STATUS=ok",
            "DATA_PROTECTION=windows_user_dpapi_v1",
            "DATA_PROTECTION_VERIFIED=true",
            "COMMAND_EXIT_CODE=0",
            "OBSERVED_AT=$([DateTimeOffset]::Now.ToString('o'))"
        )
    }
}
finally {
    if ($null -ne $process -and -not $process.HasExited) {
        try { Stop-Process -Id $process.Id -Force -ErrorAction Stop }
        catch { if (-not $process.HasExited) { throw } }
        $process.WaitForExit(5000) | Out-Null
        if (-not $process.HasExited) { throw "Packaged backend could not be stopped before acceptance evidence was recorded." }
    }
    if ($null -ne $process) {
        # A packaged Python process can leave a native child holding an inherited
        # output handle briefly after the main process stops. Keep the evidence
        # logs, but never let that handle prevent a release build from finishing.
        foreach ($stream in @(
            [pscustomobject]@{ Task = $stdoutTask; Path = $stdout; Name = "stdout" },
            [pscustomobject]@{ Task = $stderrTask; Path = $stderr; Name = "stderr" }
        )) {
            if ($null -eq $stream.Task) { continue }
            if ($stream.Task.Wait(5000)) {
                [IO.File]::WriteAllText($stream.Path, $stream.Task.GetAwaiter().GetResult(), (New-Object Text.UTF8Encoding($false)))
            }
            else {
                [IO.File]::WriteAllText($stream.Path, "[$($stream.Name) capture timed out after backend shutdown.]`r`n", (New-Object Text.UTF8Encoding($false)))
            }
        }
        $process.Dispose()
    }
    foreach ($entry in $oldEnvironment.GetEnumerator()) { [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process") }
    if ($CleanupEvidenceRoot -and (Test-Path -LiteralPath $evidenceRootPath)) {
        Remove-Item -LiteralPath $evidenceRootPath -Recurse -Force
        if (Test-Path -LiteralPath $evidenceRootPath) { throw "Disposable startup runtime directory still exists after cleanup." }
    }
}
if (-not $startupPassed) { throw "Packaged backend cold-start health check did not complete." }
if ($EvidenceLog) { [IO.File]::WriteAllLines($evidenceLogPath, $startupEvidenceLines, (New-Object Text.UTF8Encoding($true))) }
Write-Host "Packaged backend cold-start health check passed without invoking model or OCR analysis." -ForegroundColor Green
