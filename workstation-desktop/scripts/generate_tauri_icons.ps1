[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$iconSource = Join-Path $projectRoot "design\brand\medical-ai-workstation-icon-master.png"

if (-not (Test-Path -LiteralPath $iconSource)) {
    throw "缺少图标源文件：$iconSource"
}

Push-Location $projectRoot
try {
    npm run tauri -- icon $iconSource
} finally {
    Pop-Location
}

Write-Host "Tauri 图标集已生成到 src-tauri\icons。" -ForegroundColor Green
