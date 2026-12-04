[CmdletBinding()]
param([string]$Python = '')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (-not $Python) { $Python = Join-Path $root '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Create .venv and install the documented Python dependencies first, or supply -Python.'
}
$Python = (Resolve-Path -LiteralPath $Python).Path
$env:WORKSTATION_BACKEND_SOURCE_MODE = '1'
$env:WORKSTATION_BACKEND_PYTHON = $Python
$env:YOLO_AUTOINSTALL = 'false'
Push-Location (Join-Path $root 'workstation-desktop')
try {
    & npm.cmd run tauri -- dev
    if ($LASTEXITCODE -ne 0) { throw 'The desktop source process exited with an error.' }
} finally { Pop-Location }
