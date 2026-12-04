[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$InstallRoot = "",
    [string]$ShortcutName = ""
)

$ErrorActionPreference = "Stop"
$productName = -join @(
    [char]0x533B,
    [char]0x5B66,
    " AI ",
    [char]0x80A0,
    [char]0x9053,
    [char]0x5DE5,
    [char]0x4F5C,
    [char]0x7AD9
)
if (-not $ShortcutName) { $ShortcutName = ($productName -replace " ", "") + ".lnk" }
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
if (-not $InstallRoot) {
    $InstallRoot = Join-Path $env:LOCALAPPDATA "Programs\MedicalAIWorkstation"
}
$InstallRoot = [IO.Path]::GetFullPath($InstallRoot)

$sourceRoot = Join-Path $DesktopRoot "src-tauri\target\release"
$sourceMain = Join-Path $sourceRoot "medical-ai-workstation.exe"
$sourceBackendRoot = Join-Path $sourceRoot "resources\backend\medical-ai-local-backend"
$sourceBackend = Join-Path $sourceBackendRoot "medical-ai-local-backend.exe"
$targetMain = Join-Path $InstallRoot "medical-ai-workstation.exe"
$targetBackendRoot = Join-Path $InstallRoot "resources\backend\medical-ai-local-backend"
$targetBackend = Join-Path $targetBackendRoot "medical-ai-local-backend.exe"
$shortcutPath = Join-Path ([Environment]::GetFolderPath("Desktop")) $ShortcutName
$evidenceRoot = Join-Path $DesktopRoot "acceptance\internal-builds"

foreach ($path in @($sourceMain, $sourceBackend)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Latest internal build is incomplete: $path"
    }
}
if (-not (Test-Path -LiteralPath $sourceBackendRoot -PathType Container)) {
    throw "Latest internal backend resource directory is missing: $sourceBackendRoot"
}
if (-not (Test-Path -LiteralPath $InstallRoot -PathType Container)) {
    throw "Current-user installation directory is missing: $InstallRoot"
}
foreach ($path in @($targetMain, $targetBackend)) {
    $parent = Split-Path -Parent $path
    if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
        throw "Installed application structure is incomplete: $parent"
    }
}

$running = Get-Process -Name "medical-ai-workstation", "medical-ai-local-backend" -ErrorAction SilentlyContinue
if ($running) {
    throw "Please close the medical AI workstation before synchronizing the internal build."
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$stageRoot = Join-Path $InstallRoot ".update-staging-$stamp-$PID"
$resolvedInstall = $InstallRoot.TrimEnd(
    [IO.Path]::DirectorySeparatorChar,
    [IO.Path]::AltDirectorySeparatorChar
)
$installPrefix = $resolvedInstall + [IO.Path]::DirectorySeparatorChar
$resolvedStage = [IO.Path]::GetFullPath($stageRoot)
$backupBackendRoot = Join-Path $InstallRoot ".backend-backup-$stamp-$PID"
$resolvedBackupBackend = [IO.Path]::GetFullPath($backupBackendRoot)
if (-not $resolvedStage.StartsWith($installPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to use an update staging directory outside the installation root: $resolvedStage"
}
if (-not $resolvedBackupBackend.StartsWith($installPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to use a backend backup directory outside the installation root: $resolvedBackupBackend"
}

function Get-VerifiedTreeManifest {
    param([Parameter(Mandatory = $true)][string]$Root)
    $resolvedRoot = [IO.Path]::GetFullPath($Root).TrimEnd('\')
    $records = @{}
    foreach ($file in @(Get-ChildItem -LiteralPath $resolvedRoot -File -Recurse -Force)) {
        $relative = $file.FullName.Substring($resolvedRoot.Length).TrimStart('\').Replace('\', '/')
        $records[$relative] = [ordered]@{
            bytes = $file.Length
            sha256 = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
        }
    }
    return $records
}

function Assert-MatchingTree {
    param(
        [Parameter(Mandatory = $true)][hashtable]$Expected,
        [Parameter(Mandatory = $true)][string]$ActualRoot,
        [Parameter(Mandatory = $true)][string]$Label
    )
    $actual = Get-VerifiedTreeManifest -Root $ActualRoot
    if ($actual.Count -ne $Expected.Count) {
        throw "$Label backend file count mismatch: expected=$($Expected.Count), actual=$($actual.Count)"
    }
    foreach ($relative in $Expected.Keys) {
        if (-not $actual.ContainsKey($relative)) {
            throw "$Label backend file is missing: $relative"
        }
        if (
            [long]$actual[$relative].bytes -ne [long]$Expected[$relative].bytes -or
            [string]$actual[$relative].sha256 -ne [string]$Expected[$relative].sha256
        ) {
            throw "$Label backend file verification failed: $relative"
        }
    }
}

$backendSwapCommitted = $false
try {
    New-Item -ItemType Directory -Path $resolvedStage -Force | Out-Null
    $stagedMain = Join-Path $resolvedStage "medical-ai-workstation.exe"
    $stagedBackendRoot = Join-Path $resolvedStage "medical-ai-local-backend"
    Copy-Item -LiteralPath $sourceMain -Destination $stagedMain -Force
    Copy-Item -LiteralPath $sourceBackendRoot -Destination $stagedBackendRoot -Recurse -Force

    $sourceMainHash = (Get-FileHash -LiteralPath $sourceMain -Algorithm SHA256).Hash
    $sourceBackendManifest = Get-VerifiedTreeManifest -Root $sourceBackendRoot
    $sourceBackendHash = [string]$sourceBackendManifest["medical-ai-local-backend.exe"].sha256
    if ((Get-FileHash -LiteralPath $stagedMain -Algorithm SHA256).Hash -ne $sourceMainHash) {
        throw "Staged desktop executable hash verification failed."
    }
    Assert-MatchingTree -Expected $sourceBackendManifest -ActualRoot $stagedBackendRoot -Label "Staged"

    Move-Item -LiteralPath $stagedMain -Destination $targetMain -Force
    Move-Item -LiteralPath $targetBackendRoot -Destination $resolvedBackupBackend
    try {
        Move-Item -LiteralPath $stagedBackendRoot -Destination $targetBackendRoot
    }
    catch {
        if (
            -not (Test-Path -LiteralPath $targetBackendRoot) -and
            (Test-Path -LiteralPath $resolvedBackupBackend)
        ) {
            Move-Item -LiteralPath $resolvedBackupBackend -Destination $targetBackendRoot
        }
        throw
    }

    if ((Get-FileHash -LiteralPath $targetMain -Algorithm SHA256).Hash -ne $sourceMainHash) {
        throw "Installed desktop executable hash verification failed."
    }
    Assert-MatchingTree -Expected $sourceBackendManifest -ActualRoot $targetBackendRoot -Label "Installed"
    $backendSwapCommitted = $true
    Remove-Item -LiteralPath $resolvedBackupBackend -Recurse -Force

    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $targetMain
    $shortcut.WorkingDirectory = $InstallRoot
    $shortcut.IconLocation = "$targetMain,0"
    $shortcut.Description = $productName
    $shortcut.Save()

    New-Item -ItemType Directory -Path $evidenceRoot -Force | Out-Null
    $evidencePath = Join-Path $evidenceRoot "current-user-sync-$stamp.json"
    [ordered]@{
        schema_version = 1
        status = "passed"
        install_root = $InstallRoot
        desktop_executable = $targetMain
        desktop_sha256 = $sourceMainHash
        backend_executable = $targetBackend
        backend_sha256 = $sourceBackendHash
        backend_file_count = $sourceBackendManifest.Count
        shortcut = $shortcutPath
        shortcut_target = $targetMain
        synchronized_at = [DateTimeOffset]::Now.ToString("o")
    } | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $evidencePath -Encoding UTF8

    Write-Host "Current-user desktop synchronization passed." -ForegroundColor Green
    Write-Host "EXE: $targetMain"
    Write-Host "Shortcut: $shortcutPath"
    Write-Host "Evidence: $evidencePath"
}
finally {
    if (-not $backendSwapCommitted -and (Test-Path -LiteralPath $resolvedBackupBackend)) {
        if (Test-Path -LiteralPath $targetBackendRoot) {
            Remove-Item -LiteralPath $targetBackendRoot -Recurse -Force
        }
        Move-Item -LiteralPath $resolvedBackupBackend -Destination $targetBackendRoot
    }
    if (Test-Path -LiteralPath $resolvedStage) {
        $checkedStage = [IO.Path]::GetFullPath($resolvedStage)
        if ($checkedStage.StartsWith($installPrefix, [StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $checkedStage -Recurse -Force
        }
    }
    if ($backendSwapCommitted -and (Test-Path -LiteralPath $resolvedBackupBackend)) {
        Remove-Item -LiteralPath $resolvedBackupBackend -Recurse -Force
    }
}
