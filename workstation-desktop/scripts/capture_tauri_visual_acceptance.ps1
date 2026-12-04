[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$CandidateManifest = "",
    [int]$StartupTimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$OfficialCandidateManifest = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\release-candidate.json"))
if (-not $CandidateManifest) { $CandidateManifest = $OfficialCandidateManifest }
$CandidateManifest = [IO.Path]::GetFullPath($CandidateManifest)
$EvidenceRoot = Join-Path $DesktopRoot "acceptance\evidence"
$ScreenshotRoot = Join-Path $DesktopRoot "acceptance\screenshots"
$StartupLog = Join-Path $EvidenceRoot "tauri_startup--startup.log"
$BuildLog = Join-Path $EvidenceRoot "react_build--build.log"
$NativeWindowProof = Join-Path $ScreenshotRoot "tauri-native-window.png"
$VisualEvidenceArtifacts = @(
    [pscustomobject]@{ Source = $NativeWindowProof; Destination = (Join-Path $EvidenceRoot "visual_workstation--native-window.png") },
    [pscustomobject]@{ Source = (Join-Path $ScreenshotRoot "1366x768.png"); Destination = (Join-Path $EvidenceRoot "visual_workstation--1366x768.png") },
    [pscustomobject]@{ Source = (Join-Path $ScreenshotRoot "1920x1080.png"); Destination = (Join-Path $EvidenceRoot "visual_workstation--1920x1080.png") },
    [pscustomobject]@{ Source = (Join-Path $ScreenshotRoot "2560x1440.png"); Destination = (Join-Path $EvidenceRoot "visual_workstation--2560x1440.png") }
)
$PrivateRoot = Join-Path $DesktopRoot ("acceptance\ui-audit-private-" + [Guid]::NewGuid().ToString("N"))
$TauriStdout = Join-Path $PrivateRoot "tauri.stdout.log"
$TauriStderr = Join-Path $PrivateRoot "tauri.stderr.log"
$UiAuditLog = Join-Path $PrivateRoot "playwright-ui-audit.log"

function Assert-NoReparsePoints([string]$Path, [string]$AllowedRoot, [string]$Label) {
    $root = [IO.Path]::GetFullPath($AllowedRoot).TrimEnd('\')
    $resolved = [IO.Path]::GetFullPath($Path)
    $prefix = $root + '\'
    if ($resolved -ne $root -and -not $resolved.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { throw "$Label escaped its approved directory: $resolved" }
    $current = $root
    foreach ($segment in ($resolved.Substring($root.Length).TrimStart('\') -split '[\\/]')) {
        if ([string]::IsNullOrWhiteSpace($segment)) { continue }
        $current = Join-Path $current $segment
        $item = Get-Item -LiteralPath $current -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "$Label must not traverse a symbolic link, junction, or other reparse point: $current" }
    }
}

function Get-ProcessTreeIds([int]$RootProcessId) {
    $children = @{}
    foreach ($record in @(Get-CimInstance -ClassName Win32_Process)) {
        $parent = [int]$record.ParentProcessId
        if (-not $children.ContainsKey($parent)) { $children[$parent] = @() }
        $children[$parent] += [int]$record.ProcessId
    }
    $queue = [System.Collections.Generic.Queue[int]]::new()
    $queue.Enqueue($RootProcessId)
    $seen = New-Object 'System.Collections.Generic.HashSet[int]'
    while ($queue.Count -gt 0) {
        $processId = $queue.Dequeue()
        if (-not $seen.Add($processId)) { continue }
        foreach ($childId in @($children[$processId])) { $queue.Enqueue([int]$childId) }
    }
    return @($seen | Sort-Object)
}

function Find-VisibleTauriWindow([int]$RootProcessId) {
    foreach ($processId in @(Get-ProcessTreeIds $RootProcessId)) {
        if ($processId -ne $RootProcessId) {
            try {
                $process = Get-Process -Id $processId -ErrorAction Stop
                if ($process.ProcessName -eq "medical-ai-workstation" -and $process.MainWindowHandle -ne [IntPtr]::Zero) { return $process }
            }
            catch { }
        }
    }
    return $null
}

function Assert-ScreenshotDimensions([string]$Path, [int]$ExpectedWidth, [int]$ExpectedHeight) {
    Add-Type -AssemblyName System.Drawing
    $image = [Drawing.Image]::FromFile($Path)
    try {
        if ($image.Width -ne $ExpectedWidth -or $image.Height -ne $ExpectedHeight) {
            throw "UI screenshot has the wrong dimensions: $Path (expected ${ExpectedWidth}x${ExpectedHeight}, got $($image.Width)x$($image.Height))"
        }
    }
    finally { $image.Dispose() }
}

function Capture-NativeWindowProof([Diagnostics.Process]$Process, [string]$Path) {
    if (-not ("MedicalWorkstationNativeCapture" -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class MedicalWorkstationNativeCapture {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
    [DllImport("user32.dll", SetLastError=true)] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
}
'@
    }
    $rect = New-Object MedicalWorkstationNativeCapture+RECT
    if (-not [MedicalWorkstationNativeCapture]::GetWindowRect($Process.MainWindowHandle, [ref]$rect)) { throw "Unable to read the native Tauri window bounds." }
    $width = $rect.Right - $rect.Left
    $height = $rect.Bottom - $rect.Top
    if ($width -lt 320 -or $height -lt 240) { throw "Native Tauri window is implausibly small for visual acceptance." }
    Add-Type -AssemblyName System.Drawing
    $bitmap = New-Object Drawing.Bitmap $width, $height
    try {
        $graphics = [Drawing.Graphics]::FromImage($bitmap)
        try { $graphics.CopyFromScreen($rect.Left, $rect.Top, 0, 0, $bitmap.Size) }
        finally { $graphics.Dispose() }
        $bitmap.Save($Path, [Drawing.Imaging.ImageFormat]::Png)
    }
    finally { $bitmap.Dispose() }
    Assert-ScreenshotDimensions $Path $width $height
    return @{ Width = $width; Height = $height; Sha256 = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash }
}

function Publish-AcceptanceLogs([object[]]$Entries) {
    $temporary = @()
    $published = @()
    try {
        foreach ($entry in $Entries) {
            $temp = "$($entry.Path).tmp-" + [Guid]::NewGuid().ToString("N")
            $stream = [IO.File]::Open($temp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
            try {
                $writer = New-Object IO.StreamWriter($stream, (New-Object Text.UTF8Encoding($true)))
                try { foreach ($line in @($entry.Lines)) { $writer.WriteLine([string]$line) } }
                finally { $writer.Dispose() }
            }
            finally { $stream.Dispose() }
            $temporary += [pscustomobject]@{ Path = $temp; FinalPath = [string]$entry.Path }
        }
        foreach ($entry in $temporary) {
            [IO.File]::Move($entry.Path, $entry.FinalPath)
            $published += $entry.FinalPath
        }
    }
    catch {
        $failure = $_
        foreach ($path in $published) { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue }
        throw $failure
    }
    finally {
        foreach ($entry in $temporary) { if (Test-Path -LiteralPath $entry.Path) { Remove-Item -LiteralPath $entry.Path -Force } }
    }
}

function Current-FileRecord([string]$Path, [string]$Root) {
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    return [ordered]@{
        path = $resolved.Substring($Root.Length).TrimStart('\').Replace('\', '/')
        sha256 = (Get-FileHash -LiteralPath $resolved -Algorithm SHA256).Hash
        bytes = (Get-Item -LiteralPath $resolved).Length
    }
}

function Current-DirectoryRecord([string]$Path, [string]$Root) {
    $resolvedRoot = (Resolve-Path -LiteralPath $Path).Path
    $files = @(Get-ChildItem -LiteralPath $resolvedRoot -File -Recurse -Force | Sort-Object FullName)
    if ($files.Count -eq 0) { throw "Visual acceptance source directory is empty: $resolvedRoot" }
    $records = @()
    foreach ($file in $files) { $records += ,(Current-FileRecord $file.FullName $Root) }
    $canonical = ($records | ForEach-Object { "{0}|{1}|{2}" -f $_.path, $_.sha256, $_.bytes }) -join "`n"
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $treeHash = ([BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($canonical)))).Replace("-", "") }
    finally { $hasher.Dispose() }
    return [ordered]@{ path = $resolvedRoot.Substring($Root.Length).TrimStart('\').Replace('\', '/'); file_count = $files.Count; tree_sha256 = $treeHash }
}

function Assert-CandidateFileRecord([object]$Expected, [string]$Path, [string]$Root, [string]$Label) {
    if ($null -eq $Expected -or [string]::IsNullOrWhiteSpace([string]$Expected.sha256)) { throw "Release candidate is missing $Label file record." }
    $actual = Current-FileRecord $Path $Root
    if ($actual.path -ne [string]$Expected.path -or $actual.sha256 -ne [string]$Expected.sha256 -or $actual.bytes -ne [int64]$Expected.bytes) {
        throw "Current $Label differs from the production release candidate; rebuild before visual acceptance."
    }
}

function Assert-CandidateDirectoryRecord([object]$Expected, [string]$Path, [string]$Root, [string]$Label) {
    if ($null -eq $Expected -or [string]::IsNullOrWhiteSpace([string]$Expected.tree_sha256)) { throw "Release candidate is missing $Label directory record." }
    $actual = Current-DirectoryRecord $Path $Root
    if ($actual.path -ne [string]$Expected.path -or $actual.file_count -ne [int]$Expected.file_count -or $actual.tree_sha256 -ne [string]$Expected.tree_sha256) {
        throw "Current $Label differs from the production release candidate; rebuild before visual acceptance."
    }
}

function Publish-VisualEvidenceArtifacts([object[]]$Artifacts) {
    $published = @()
    try {
        foreach ($artifact in $Artifacts) {
            if (-not (Test-Path -LiteralPath $artifact.Source -PathType Leaf)) { throw "Visual evidence source is missing: $($artifact.Source)" }
            if (Test-Path -LiteralPath $artifact.Destination -PathType Leaf) { throw "Refusing to overwrite visual evidence artifact: $($artifact.Destination)" }
            [IO.File]::Copy([string]$artifact.Source, [string]$artifact.Destination, $false)
            $published += [string]$artifact.Destination
            if ((Get-FileHash -LiteralPath $artifact.Source -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath $artifact.Destination -Algorithm SHA256).Hash) {
                throw "Published visual evidence hash differs from its captured screenshot: $($artifact.Destination)"
            }
        }
    }
    catch {
        $failure = $_
        foreach ($path in $published) { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue }
        throw $failure
    }
}

if ($StartupTimeoutSeconds -lt 15 -or $StartupTimeoutSeconds -gt 180) { throw "StartupTimeoutSeconds must be between 15 and 180." }
if ($CandidateManifest -ne $OfficialCandidateManifest) { throw "Visual acceptance only accepts the official release-candidate.json record." }
foreach ($required in @($CandidateManifest, (Join-Path $DesktopRoot "package-lock.json"), (Join-Path $DesktopRoot "src-tauri\Cargo.lock"))) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "Visual acceptance input is missing: $required" }
}
Assert-NoReparsePoints $CandidateManifest $DesktopRoot "Release candidate"
if (Test-Path -LiteralPath $EvidenceRoot -PathType Container) { Assert-NoReparsePoints $EvidenceRoot $DesktopRoot "Visual evidence directory" }
if (Test-Path -LiteralPath $ScreenshotRoot -PathType Container) { Assert-NoReparsePoints $ScreenshotRoot $DesktopRoot "Visual screenshot directory" }
if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) { throw "npm.cmd is required for Tauri visual acceptance." }
if (Test-Path -LiteralPath $StartupLog -PathType Leaf) { throw "Refusing to overwrite existing Tauri startup evidence: $StartupLog" }
if (Test-Path -LiteralPath $BuildLog -PathType Leaf) { throw "Refusing to overwrite existing React build evidence: $BuildLog" }
if (Test-Path -LiteralPath $NativeWindowProof -PathType Leaf) { throw "Refusing to overwrite existing native Tauri window proof: $NativeWindowProof" }
foreach ($artifact in $VisualEvidenceArtifacts) {
    if (Test-Path -LiteralPath $artifact.Destination -PathType Leaf) { throw "Refusing to overwrite existing visual evidence artifact: $($artifact.Destination)" }
}
foreach ($resolution in @("1366x768", "1920x1080", "2560x1440")) {
    $screenshot = Join-Path $ScreenshotRoot ($resolution + ".png")
    if (Test-Path -LiteralPath $screenshot -PathType Leaf) { throw "Refusing to overwrite existing UI screenshot: $screenshot" }
}

$candidate = Get-Content -LiteralPath $CandidateManifest -Encoding UTF8 -Raw | ConvertFrom-Json
if ([string]::IsNullOrWhiteSpace([string]$candidate.build_id) -or [string]$candidate.installers.nsis.sha256 -notmatch '^[0-9A-Fa-f]{64}$') {
    throw "Release candidate does not contain a bound build ID and NSIS SHA-256."
}
$nsisRelative = [string]$candidate.installers.nsis.path
if ([string]::IsNullOrWhiteSpace($nsisRelative) -or [IO.Path]::IsPathRooted($nsisRelative)) { throw "Release candidate has no valid NSIS installer path." }
$nsisRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "src-tauri\target\release\bundle\nsis")).TrimEnd('\') + '\'
$nsisInstaller = [IO.Path]::GetFullPath((Join-Path $DesktopRoot $nsisRelative))
if (-not $nsisInstaller.StartsWith($nsisRoot, [StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $nsisInstaller -PathType Leaf)) {
    throw "Release candidate NSIS installer escaped the approved bundle directory."
}
Assert-NoReparsePoints $nsisInstaller $DesktopRoot "Release candidate NSIS installer"
if ((Get-FileHash -LiteralPath $nsisInstaller -Algorithm SHA256).Hash -ne [string]$candidate.installers.nsis.sha256) {
    throw "Release candidate NSIS installer hash does not match the actual installer."
}
$transcriptRelative = [string]$candidate.build_transcript.path
if ([string]::IsNullOrWhiteSpace($transcriptRelative) -or [IO.Path]::IsPathRooted($transcriptRelative)) { throw "Release candidate has no valid build transcript path." }
$transcriptRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\build-logs")).TrimEnd('\') + '\'
$transcript = [IO.Path]::GetFullPath((Join-Path $DesktopRoot $transcriptRelative))
if (-not $transcript.StartsWith($transcriptRoot, [StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $transcript -PathType Leaf)) {
    throw "Release candidate build transcript escaped the approved build-log directory."
}
Assert-NoReparsePoints $transcript $DesktopRoot "Release build transcript"
$transcriptHash = (Get-FileHash -LiteralPath $transcript -Algorithm SHA256).Hash
if ($transcriptHash -ne [string]$candidate.build_transcript.sha256) { throw "Release candidate build transcript hash does not match." }
if ([string]$candidate.release_channel -ne "production") { throw "Visual acceptance requires a production release candidate." }
foreach ($needle in @("npm.cmd run tauri -- build", "Clean Windows release candidate build completed.", "Release channel: production")) {
    if (-not (Select-String -LiteralPath $transcript -SimpleMatch $needle -Quiet)) {
    throw "Release build transcript does not show the audited Tauri production build command."
    }
}

$WorkspaceRoot = Split-Path -Parent $DesktopRoot
Assert-CandidateFileRecord $candidate.source.package_lock (Join-Path $DesktopRoot "package-lock.json") $WorkspaceRoot "package-lock"
Assert-CandidateFileRecord $candidate.source.cargo_lock (Join-Path $DesktopRoot "src-tauri\Cargo.lock") $WorkspaceRoot "Cargo.lock"
Assert-CandidateDirectoryRecord $candidate.source.frontend_source_tree (Join-Path $DesktopRoot "src") $WorkspaceRoot "frontend source tree"
Assert-CandidateDirectoryRecord $candidate.source.frontend_dist_tree (Join-Path $DesktopRoot "dist") $WorkspaceRoot "frontend distribution tree"
Assert-CandidateDirectoryRecord $candidate.source.tauri_launcher_source_tree (Join-Path $DesktopRoot "src-tauri\src") $WorkspaceRoot "Tauri launcher source tree"

New-Item -ItemType Directory -Path $EvidenceRoot, $ScreenshotRoot, $PrivateRoot -Force | Out-Null
Assert-NoReparsePoints $EvidenceRoot $DesktopRoot "Visual evidence directory"
$tauriProcess = $null
$desktopWindow = $null
$nativeWindowRecord = $null
$tauriTreeIds = @()
$auditPassed = $false
try {
    $tauriProcess = Start-Process -FilePath "npm.cmd" -ArgumentList @("run", "tauri", "--", "dev") -WorkingDirectory $DesktopRoot -RedirectStandardOutput $TauriStdout -RedirectStandardError $TauriStderr -WindowStyle Hidden -PassThru
    $tauriTreeIds = @(Get-ProcessTreeIds $tauriProcess.Id)
    $deadline = [DateTimeOffset]::Now.AddSeconds($StartupTimeoutSeconds)
    $frontendReady = $false
    while ([DateTimeOffset]::Now -lt $deadline) {
        if ($tauriProcess.HasExited) { throw "Tauri development command exited before the visual acceptance surface was available. See $TauriStderr" }
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:1420" -TimeoutSec 2
            if ($response.StatusCode -eq 200) { $frontendReady = $true; break }
        }
        catch { }
        Start-Sleep -Milliseconds 500
    }
    if (-not $frontendReady) { throw "Tauri development surface did not become available on 127.0.0.1:1420 within the timeout. See $TauriStderr" }
    while ([DateTimeOffset]::Now -lt $deadline) {
        if ($tauriProcess.HasExited) { throw "Tauri development command exited before the native workstation window was available. See $TauriStderr" }
        $desktopWindow = Find-VisibleTauriWindow $tauriProcess.Id
        if ($null -ne $desktopWindow) { break }
        Start-Sleep -Milliseconds 500
    }
    if ($null -eq $desktopWindow) { throw "Tauri development command did not create a visible medical workstation window within the timeout. See $TauriStderr" }
    $nativeWindowRecord = Capture-NativeWindowProof $desktopWindow $NativeWindowProof

    $uiAuditOutput = & npm.cmd run ui:audit 2>&1
    $uiAuditExit = $LASTEXITCODE
    $uiAuditOutput | Set-Content -LiteralPath $UiAuditLog -Encoding UTF8
    if ($uiAuditExit -ne 0) { throw "Playwright visual audit failed with exit code $uiAuditExit. See $UiAuditLog" }
    if ($tauriProcess.HasExited) { throw "Tauri development command exited during the visual audit. See $TauriStderr" }
    $desktopWindow.Refresh()
    if ($desktopWindow.HasExited -or $desktopWindow.MainWindowHandle -eq [IntPtr]::Zero) { throw "The native Tauri workstation window was not available after the visual audit." }
    foreach ($resolution in @("1366x768", "1920x1080", "2560x1440")) {
        $screenshot = Join-Path $ScreenshotRoot ($resolution + ".png")
        if (-not (Test-Path -LiteralPath $screenshot -PathType Leaf) -or (Get-Item -LiteralPath $screenshot).Length -lt 10240) {
            throw "Playwright did not produce a usable UI screenshot: $screenshot"
        }
        $parts = $resolution.Split("x")
        Assert-ScreenshotDimensions $screenshot ([int]$parts[0]) ([int]$parts[1])
    }
    $tauriTreeIds = @($tauriTreeIds + @(Get-ProcessTreeIds $tauriProcess.Id) | Sort-Object -Unique)
    $auditPassed = $true
}
finally {
    $cleanupFailure = $null
    try {
        if ($null -ne $tauriProcess -and -not $tauriProcess.HasExited) {
            & taskkill.exe /PID $tauriProcess.Id /T /F | Out-Null
            if ($LASTEXITCODE -ne 0) {
                $tauriProcess.Refresh()
                if (-not $tauriProcess.HasExited) { throw "Tauri development command could not be stopped after visual acceptance." }
            }
            if (-not $tauriProcess.HasExited) { $tauriProcess.WaitForExit(10000) | Out-Null }
            if (-not $tauriProcess.HasExited) { throw "Tauri development command could not be stopped after visual acceptance." }
        }
        foreach ($processId in @($tauriTreeIds)) {
            $remainingProcess = Get-Process -Id $processId -ErrorAction SilentlyContinue
            if ($null -ne $remainingProcess) { throw "A Tauri visual-acceptance process is still running after taskkill: $processId" }
        }
    }
    catch { $cleanupFailure = $_ }

    if ($null -ne $cleanupFailure -or -not $auditPassed) {
        foreach ($path in @($NativeWindowProof) + @($VisualEvidenceArtifacts | ForEach-Object { [string]$_.Source })) {
            if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path -Force }
        }
        if (Test-Path -LiteralPath $PrivateRoot) {
            Write-Warning "Visual acceptance diagnostics were retained after failure: $PrivateRoot"
        }
    }
    elseif (Test-Path -LiteralPath $PrivateRoot) {
        Remove-Item -LiteralPath $PrivateRoot -Recurse -Force
        if (Test-Path -LiteralPath $PrivateRoot) { throw "Private visual acceptance directory still exists after cleanup." }
    }
    if ($null -ne $cleanupFailure) { throw $cleanupFailure }
}

if (-not $auditPassed) { throw "Tauri visual acceptance did not complete." }
try {
    Publish-VisualEvidenceArtifacts $VisualEvidenceArtifacts
}
catch {
    foreach ($path in @($NativeWindowProof) + @($VisualEvidenceArtifacts | ForEach-Object { [string]$_.Source })) {
        if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path -Force }
    }
    throw
}
$observedAt = [DateTimeOffset]::Now.ToString("o")
$common = @(
    "STATUS=PASSED",
    "RELEASE_ID=$($candidate.build_id)",
    "NSIS_SHA256=$($candidate.installers.nsis.sha256)",
    "FRONTEND_SOURCE_TREE_SHA256=$($candidate.source.frontend_source_tree.tree_sha256)",
    "FRONTEND_DIST_TREE_SHA256=$($candidate.source.frontend_dist_tree.tree_sha256)",
    "COMMAND_EXIT_CODE=0",
    "OBSERVED_AT=$observedAt"
)
Publish-AcceptanceLogs @(
    [pscustomobject]@{ Path = $BuildLog; Lines = @(
        "CHECK_ID=react_build",
        "RELEASE_BUILD_TRANSCRIPT_SHA256=$transcriptHash",
        "RELEASE_BUILD_TRANSCRIPT=$transcriptRelative"
    ) + $common },
    [pscustomobject]@{ Path = $StartupLog; Lines = @(
        "CHECK_ID=tauri_startup",
        "TAURI_DEV_URL=http://127.0.0.1:1420",
        "TAURI_WINDOW_PID=$($desktopWindow.Id)",
        "TAURI_WINDOW_HANDLE=$($desktopWindow.MainWindowHandle)",
        "TAURI_WINDOW_PROOF_SHA256=$($nativeWindowRecord.Sha256)",
        "TAURI_WINDOW_PROOF_DIMENSIONS=$($nativeWindowRecord.Width)x$($nativeWindowRecord.Height)",
        "PLAYWRIGHT_AUDIT=PASSED",
        "SCREENSHOTS=1366x768,1920x1080,2560x1440"
    ) + $common }
)
Write-Host "Real Tauri startup and three-resolution Playwright visual acceptance completed." -ForegroundColor Green
