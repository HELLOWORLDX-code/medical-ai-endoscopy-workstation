[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [int]$Port = 1422,
    [string]$OutputDirectory = "acceptance\screenshots-current",
    [ValidateRange(1.0, 2.5)][double]$DeviceScaleFactor = 1.0,
    [ValidateRange(1.0, 2.5)][double]$LogicalScaleFactor = 1.0
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$workspaceRoot = Split-Path -Parent $DesktopRoot
$staticServer = Join-Path $DesktopRoot "scripts\serve_dist_for_audit.mjs"
$auditScript = Join-Path $workspaceRoot "skills\medical-workstation-frontend\scripts\ui_audit.js"
$node = (Get-Command node.exe -ErrorAction Stop).Source
foreach ($path in @($staticServer, $auditScript)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "UI audit input is missing: $path" }
}

Push-Location $DesktopRoot
try {
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw "Production frontend build failed before UI audit." }
}
finally { Pop-Location }
$distRoot = Join-Path $DesktopRoot "dist"
if (-not (Test-Path -LiteralPath (Join-Path $distRoot "index.html") -PathType Leaf)) { throw "Production dist is missing before UI audit." }

$outputRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot $OutputDirectory))
if (-not $outputRoot.StartsWith($DesktopRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw "UI audit screenshots must stay inside the desktop project."
}
New-Item -ItemType Directory -Path $outputRoot -Force | Out-Null
$runtimeRoot = Join-Path $DesktopRoot (".build\ui-audit-runtime\run-{0}" -f (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Path $runtimeRoot -Force | Out-Null
$serverStdout = Join-Path $runtimeRoot "dist-server.stdout.log"
$serverStderr = Join-Path $runtimeRoot "dist-server.stderr.log"
$backendStdout = Join-Path $runtimeRoot "backend.stdout.log"
$backendStderr = Join-Path $runtimeRoot "backend.stderr.log"
$backendReadyFile = Join-Path $runtimeRoot "backend-ready.json"
$backendDataRoot = Join-Path $runtimeRoot "data"
New-Item -ItemType Directory -Path $backendDataRoot -Force | Out-Null
$backendFolder = Join-Path $DesktopRoot "src-tauri\resources\backend\medical-ai-local-backend"
$backendExecutable = Join-Path $backendFolder "medical-ai-local-backend.exe"
$legacyRoot = Join-Path $backendFolder "_internal\EndoscopyAI_Software"
foreach ($path in @($backendExecutable, $legacyRoot)) {
    if (-not (Test-Path -LiteralPath $path)) { throw "UI workflow audit backend input is missing: $path" }
}
$token = [Guid]::NewGuid().ToString("N")
$nonce = [Guid]::NewGuid().ToString("N")
$oldEnvironment = @{}
$auditEnvironment = [ordered]@{
    WORKSTATION_API_TOKEN = $token
    WORKSTATION_API_PORT = "0"
    WORKSTATION_API_READY_FILE = $backendReadyFile
    WORKSTATION_API_READY_NONCE = $nonce
    WORKSTATION_EXAM_DATABASE = (Join-Path $backendDataRoot "exam_context.sqlite3")
    ENDOSCOPY_AI_REQUIRE_DATA_PROTECTION = "1"
    ENDOSCOPY_AI_LEGACY_ROOT = $legacyRoot
    ENDOSCOPY_AI_APP_ROOT = $legacyRoot
    ENDOSCOPY_AI_DATA_DIR = $backendDataRoot
    YOLO_AUTOINSTALL = "false"
    YOLO_VERBOSE = "false"
}
foreach ($entry in $auditEnvironment.GetEnumerator()) {
    $oldEnvironment[$entry.Key] = [Environment]::GetEnvironmentVariable($entry.Key, "Process")
    [Environment]::SetEnvironmentVariable($entry.Key, [string]$entry.Value, "Process")
}
$url = "http://127.0.0.1:$Port"
$server = $null
$backend = $null

function Get-DescendantProcessIds([int]$ParentProcessId) {
    $discovered = New-Object Collections.Generic.List[int]
    $pending = New-Object Collections.Generic.Queue[int]
    $pending.Enqueue($ParentProcessId)
    while ($pending.Count -gt 0) {
        $currentParent = $pending.Dequeue()
        try {
            $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $currentParent" -ErrorAction Stop)
        } catch { continue }
        foreach ($child in $children) {
            $childId = [int]$child.ProcessId
            if ($childId -le 0 -or $discovered.Contains($childId)) { continue }
            $discovered.Add($childId)
            $pending.Enqueue($childId)
        }
    }
    return @($discovered)
}

function Invoke-AuditApi([string]$Method, [string]$Uri, [object]$Body = $null) {
    $parameters = @{
        Method = $Method
        Uri = $Uri
        Headers = @{ "X-Workstation-Token" = $token }
        TimeoutSec = 30
    }
    if ($null -ne $Body) {
        $parameters["ContentType"] = "application/json; charset=utf-8"
        $parameters["Body"] = $Body | ConvertTo-Json -Depth 10 -Compress
    }
    return Invoke-RestMethod @parameters
}

try {
    $backend = Start-Process -FilePath $backendExecutable `
        -WorkingDirectory $backendFolder `
        -WindowStyle Hidden `
        -RedirectStandardOutput $backendStdout `
        -RedirectStandardError $backendStderr `
        -PassThru

    $deadline = [DateTimeOffset]::Now.AddSeconds(60)
    while (-not (Test-Path -LiteralPath $backendReadyFile -PathType Leaf) -and [DateTimeOffset]::Now -lt $deadline) {
        if ($backend.HasExited) { break }
        Start-Sleep -Milliseconds 250
    }
    if (-not (Test-Path -LiteralPath $backendReadyFile -PathType Leaf)) {
        throw "The isolated UI workflow backend did not publish its ready file."
    }
    $backendReady = Get-Content -LiteralPath $backendReadyFile -Encoding UTF8 -Raw | ConvertFrom-Json
    if ([int]$backendReady.pid -ne $backend.Id) {
        throw "The isolated UI workflow backend identity check failed."
    }
    $backendBaseUri = "http://127.0.0.1:$([int]$backendReady.port)"
    $backendHealth = Invoke-AuditApi "Get" "$backendBaseUri/api/v1/health"
    if ([string]$backendHealth.status -ne "ok" -or [string]$backendHealth.instance_nonce -ne $nonce) {
        throw "The isolated UI workflow backend health identity check failed."
    }

    $seedGuidText = ([Guid]::NewGuid()).ToString("N")
    $seedPrefix = $seedGuidText.Substring(0, 8)
    $seedExamId = "AUDIT-AI-" + $seedPrefix.ToUpperInvariant()
    [void](Invoke-AuditApi "Post" "$backendBaseUri/api/v1/cases" @{
        exam_id = $seedExamId
        patient_id = "脱敏验收-AI"
        exam_type = "结肠镜检查"
        exam_time = (Get-Date -Format "o")
        actor = "ui-audit"
    })
    $seedImage = Join-Path $DesktopRoot "acceptance\fixed-regression\images\polyp-positive.jpg"
    $grant = Invoke-AuditApi "Post" "$backendBaseUri/api/v1/media/grants" @{ source_path = $seedImage }
    $analysisJob = Invoke-AuditApi "Post" "$backendBaseUri/api/v1/analysis/image/jobs" @{
        source_grant_id = [string]$grant.grant_id
        exam_id = $seedExamId
        use_gpu = $true
    }
    $analysisDeadline = (Get-Date).AddSeconds(300)
    do {
        Start-Sleep -Milliseconds 500
        $analysisTask = Invoke-AuditApi "Get" "$backendBaseUri/api/v1/analysis/jobs/$([string]$analysisJob.task_id)"
    } while ([string]$analysisTask.state -in @("queued", "running") -and [DateTimeOffset]::Now -lt $analysisDeadline)
    if ([string]$analysisTask.state -ne "completed") {
        throw "The isolated UI workflow seed analysis did not complete."
    }

    $server = Start-Process -FilePath $node `
        -ArgumentList @($staticServer, "--root", $distRoot, "--port", [string]$Port, "--api-target", $backendBaseUri, "--api-token", $token) `
        -WorkingDirectory $DesktopRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $serverStdout `
        -RedirectStandardError $serverStderr `
        -PassThru

    $ready = $false
    $deadline = [DateTimeOffset]::Now.AddSeconds(20)
    while ([DateTimeOffset]::Now -lt $deadline) {
        if ($server.HasExited) { break }
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 2
            if ($response.StatusCode -eq 200) { $ready = $true; break }
        } catch { Start-Sleep -Milliseconds 250 }
    }
    if (-not $ready) {
        $details = @()
        if (Test-Path -LiteralPath $serverStderr) { $details += Get-Content -LiteralPath $serverStderr -Encoding UTF8 -Raw }
        if (Test-Path -LiteralPath $serverStdout) { $details += Get-Content -LiteralPath $serverStdout -Encoding UTF8 -Raw }
        throw "The production-dist audit server did not become ready. $($details -join ' ')"
    }

    & $node $auditScript --url $url --runtime-url "$url/?__workstation_audit=1" --out $outputRoot --scale ([string]$DeviceScaleFactor) --logical-scale ([string]$LogicalScaleFactor)
    if ($LASTEXITCODE -ne 0) { throw "Playwright UI audit failed with exit code $LASTEXITCODE." }

    Add-Type -AssemblyName System.Drawing
    $screenshots = @()
    foreach ($viewport in @(
        @{ Name = "1366x768"; Width = 1366; Height = 768 },
        @{ Name = "1920x1080"; Width = 1920; Height = 1080 },
        @{ Name = "2560x1440"; Width = 2560; Height = 1440 }
    )) {
        $screenshotPath = Join-Path $outputRoot ("{0}.png" -f $viewport.Name)
        if (-not (Test-Path -LiteralPath $screenshotPath -PathType Leaf)) { throw "Expected UI audit screenshot is missing: $screenshotPath" }
        $image = [System.Drawing.Image]::FromFile($screenshotPath)
        try {
            $expectedWidth = [math]::Floor([double]$viewport.Width / $LogicalScaleFactor) * $DeviceScaleFactor
            $expectedHeight = [math]::Floor([double]$viewport.Height / $LogicalScaleFactor) * $DeviceScaleFactor
            if ($image.Width -ne $expectedWidth -or $image.Height -ne $expectedHeight) {
                throw "UI audit screenshot size does not match requested logical/DPR scale: $screenshotPath"
            }
            $screenshots += [ordered]@{
                name = $viewport.Name
                path = [IO.Path]::GetFileName($screenshotPath)
                width = $image.Width
                height = $image.Height
            }
        }
        finally { $image.Dispose() }
    }
    $manifest = [ordered]@{
        schema_version = 1
        generated_at_utc = [DateTimeOffset]::UtcNow.ToString("o")
        audit_url = $url
        device_scale_factor = $DeviceScaleFactor
        windows_logical_scale_factor = $LogicalScaleFactor
        logical_viewports = @(
            @{ name = "1366x768"; width = [math]::Floor(1366 / $LogicalScaleFactor); height = [math]::Floor(768 / $LogicalScaleFactor) },
            @{ name = "1920x1080"; width = [math]::Floor(1920 / $LogicalScaleFactor); height = [math]::Floor(1080 / $LogicalScaleFactor) },
            @{ name = "2560x1440"; width = [math]::Floor(2560 / $LogicalScaleFactor); height = [math]::Floor(1440 / $LogicalScaleFactor) }
        )
        screenshot_bitmaps = $screenshots
    }
    $manifestPath = Join-Path $outputRoot "ui_audit_manifest.json"
    $manifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $manifestPath -Encoding UTF8
}
finally {
    if ($null -ne $server -and -not $server.HasExited) {
        Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
        $server.WaitForExit(5000) | Out-Null
    }
    if ($null -ne $backend) {
        $ownedDescendants = @(Get-DescendantProcessIds $backend.Id)
        [array]::Reverse($ownedDescendants)
        foreach ($ownedProcessId in $ownedDescendants) {
            Stop-Process -Id $ownedProcessId -Force -ErrorAction SilentlyContinue
        }
        if (-not $backend.HasExited) {
            Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
            $backend.WaitForExit(5000) | Out-Null
        }
    }
    foreach ($entry in $oldEnvironment.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process")
    }
}

Write-Host "Three-resolution Playwright UI audit passed at DPR ${DeviceScaleFactor}x / Windows logical ${LogicalScaleFactor}x: $outputRoot" -ForegroundColor Green
