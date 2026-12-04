$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Desktop = [Environment]::GetFolderPath("Desktop")
$ShortcutName = $env:GERD_SHORTCUT_NAME
if ([string]::IsNullOrWhiteSpace($ShortcutName)) {
    $ShortcutName = "Xinjiang Endoscopy AI Workstation.lnk"
}
$ShortcutPath = Join-Path $Desktop $ShortcutName
$TargetPath = Join-Path $ProjectRoot "00_RUN_SOFTWARE.cmd"
$IconPath = Join-Path $ProjectRoot "assets\gerd_icon.ico"

if (!(Test-Path $TargetPath)) { throw "Start file not found: $TargetPath" }

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $TargetPath
$Shortcut.WorkingDirectory = $ProjectRoot
if (Test-Path $IconPath) {
    $Shortcut.IconLocation = "$IconPath,0"
}
$Shortcut.Description = "Xinjiang endoscopy AI workstation"
$Shortcut.WindowStyle = 1
$Shortcut.Save()

Write-Host "Desktop shortcut created: $ShortcutPath"
