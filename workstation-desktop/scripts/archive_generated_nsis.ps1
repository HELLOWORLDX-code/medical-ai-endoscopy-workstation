[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$ReleaseRoot,
    [Parameter(Mandatory = $true)][string]$ArchivePath,
    [int]$TimeoutMinutes = 45
)

$ErrorActionPreference = "Stop"
$releaseRootPath = [IO.Path]::GetFullPath($ReleaseRoot)
$archivePathFull = [IO.Path]::GetFullPath($ArchivePath)
$deadline = [DateTimeOffset]::Now.AddMinutes($TimeoutMinutes)

while ([DateTimeOffset]::Now -lt $deadline) {
    $candidate = Get-ChildItem -LiteralPath $releaseRootPath -Filter "installer.nsi" -File -Recurse -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTimeUtc -Descending |
        Select-Object -First 1
    if ($null -eq $candidate) {
        Start-Sleep -Milliseconds 250
        continue
    }

    $previousLength = -1L
    $stableReads = 0
    while ($stableReads -lt 3 -and [DateTimeOffset]::Now -lt $deadline) {
        Start-Sleep -Milliseconds 300
        if (-not (Test-Path -LiteralPath $candidate.FullName -PathType Leaf)) { break }
        $length = (Get-Item -LiteralPath $candidate.FullName).Length
        if ($length -gt 0 -and $length -eq $previousLength) { $stableReads++ } else { $stableReads = 0 }
        $previousLength = $length
    }
    if ($stableReads -lt 3 -or -not (Test-Path -LiteralPath $candidate.FullName -PathType Leaf)) { continue }

    $archiveDirectory = Split-Path -Parent $archivePathFull
    New-Item -ItemType Directory -Path $archiveDirectory -Force | Out-Null
    Copy-Item -LiteralPath $candidate.FullName -Destination $archivePathFull -Force
    if ((Get-Item -LiteralPath $archivePathFull).Length -le 0) { throw "Archived NSIS source is empty." }
    Write-Output $archivePathFull
    exit 0
}

throw "Timed out waiting for Tauri to generate installer.nsi under $releaseRootPath"
