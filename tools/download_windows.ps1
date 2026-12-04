param([string]$OutputDirectory = (Join-Path $PSScriptRoot '..\downloads'))
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$manifest = Get-Content -LiteralPath (Join-Path $root 'models\download-parts.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$entry = $manifest.archives | Where-Object { $_.file -eq 'medical-ai-workstation-windows-portable.zip' }
if (-not $entry) { throw 'Windows archive is not listed in the manifest.' }
$output = [IO.Path]::GetFullPath($OutputDirectory)
[IO.Directory]::CreateDirectory($output) | Out-Null
$cache = Join-Path $output '.parts'
[IO.Directory]::CreateDirectory($cache) | Out-Null
$base = 'https://github.com/HELLOWORLDX-code/medical-ai-endoscopy-workstation/releases/download/open-source-20261204-privacy-reviewed/'
foreach ($part in $entry.parts) {
    if ($part.file -notmatch '^[a-zA-Z0-9._-]+$') { throw 'Invalid part filename.' }
    $path = Join-Path $cache $part.file
    if ((Test-Path -LiteralPath $path) -and (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -eq $part.sha256) { continue }
    $partial = $path + '.partial'
    for ($attempt = 1; $attempt -le 4; $attempt++) {
        try {
            Invoke-WebRequest -Uri ($base + $part.file) -OutFile $partial -UseBasicParsing -TimeoutSec 180
            if ((Get-Item -LiteralPath $partial).Length -ne $part.bytes -or (Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash.ToLowerInvariant() -ne $part.sha256) { throw 'Part checksum mismatch.' }
            Move-Item -LiteralPath $partial -Destination $path -Force
            break
        } catch {
            if ($attempt -eq 4) { throw }
            Start-Sleep -Seconds (2 * $attempt)
        }
    }
    Write-Output ('Verified ' + $part.file)
}
$destination = Join-Path $output $entry.file
$combined = $destination + '.partial'
$target = [IO.File]::Create($combined)
try {
    foreach ($part in $entry.parts) {
        $source = [IO.File]::OpenRead((Join-Path $cache $part.file))
        try { $source.CopyTo($target) } finally { $source.Dispose() }
    }
} finally { $target.Dispose() }
if ((Get-Item -LiteralPath $combined).Length -ne $entry.bytes -or (Get-FileHash -LiteralPath $combined -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.sha256) { throw 'Combined archive checksum mismatch.' }
Move-Item -LiteralPath $combined -Destination $destination -Force
Write-Output ('Complete Windows archive: ' + $destination)
