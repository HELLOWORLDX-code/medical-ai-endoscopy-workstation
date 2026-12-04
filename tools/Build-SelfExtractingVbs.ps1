$ErrorActionPreference = "Stop"

function Convert-TextFileToCrlf($Path) {
    $text = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    $text = $text -replace "`r`n", "`n"
    $text = $text -replace "`r", "`n"
    $text = $text -replace "`n", "`r`n"
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $text, $utf8NoBom)
}

function Clean-Payload($Path) {
    Get-ChildItem -LiteralPath $Path -Recurse -Force -Directory | Where-Object {
        $_.Name -eq "__pycache__" -or $_.Name -eq ".pytest_cache"
    } | Remove-Item -Recurse -Force
    Get-ChildItem -LiteralPath $Path -Recurse -Force -File | Where-Object {
        $_.Extension -eq ".pyc" -or $_.Extension -eq ".pyo" -or $_.Name -like "*.bak_*"
    } | Remove-Item -Force
    $datasetsRoot = Join-Path $Path "datasets"
    if (Test-Path -LiteralPath $datasetsRoot) {
        $dataExts = @(".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".csv", ".json", ".jsonl")
        Get-ChildItem -LiteralPath $datasetsRoot -Recurse -Force -File | Where-Object {
            $dataExts -contains $_.Extension.ToLowerInvariant()
        } | Remove-Item -Force
    }
    $datasetRoot = Join-Path $Path "datasets\endoscopy_multiclass"
    foreach ($split in @("train", "val", "test")) {
        $splitPath = Join-Path $datasetRoot $split
        if (Test-Path -LiteralPath $splitPath) {
            Get-ChildItem -LiteralPath $splitPath -Force | Remove-Item -Recurse -Force
            New-Item -ItemType File -Force -Path (Join-Path $splitPath ".gitkeep") | Out-Null
        }
    }
    $manifest = Join-Path $datasetRoot "pilot_manifest.csv"
    if (Test-Path -LiteralPath $manifest) { Remove-Item -LiteralPath $manifest -Force }
}

$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$release = Join-Path $root "release"
New-Item -ItemType Directory -Force -Path $release | Out-Null

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$buildRoot = Join-Path $release "_build_self_extracting_vbs_$stamp"
$payloadRoot = Join-Path $buildRoot "payload"
$payloadZip = Join-Path $buildRoot "payload.zip"
$setupVbs = Join-Path $release "Xinjiang_Endoscopy_AI_Workstation_GUI_Setup_$stamp.vbs"

New-Item -ItemType Directory -Force -Path $payloadRoot | Out-Null

$excludedNames = @(".git", ".agents", ".codex", ".venv", ".pytest_cache", "__pycache__", "release", "runtime", "tests", "work", "outputs")
foreach ($item in Get-ChildItem -LiteralPath $root -Force) {
    if ($excludedNames -contains $item.Name) {
        continue
    }
    Copy-Item -LiteralPath $item.FullName -Destination $payloadRoot -Recurse -Force
}
Clean-Payload $payloadRoot
Get-ChildItem -LiteralPath $payloadRoot -Recurse -Force -File | Where-Object {
    $_.Extension -eq ".cmd" -or $_.Extension -eq ".bat"
} | ForEach-Object {
    Convert-TextFileToCrlf $_.FullName
}

$payloadFileCount = (Get-ChildItem -LiteralPath $payloadRoot -Recurse -File -Force | Measure-Object).Count
if ($payloadFileCount -eq 0) {
    throw "Payload copy produced 0 files."
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($payloadRoot, $payloadZip, [System.IO.Compression.CompressionLevel]::Optimal, $false)

$header = @'
Option Explicit

Dim fso, shell, selfPath, text, marker, idx
Dim tempRoot, b64Path, zipPath, appDir, b64File, cmd

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
selfPath = WScript.ScriptFullName
marker = "-----BEGIN PAYLOAD BASE64-----"

text = fso.OpenTextFile(selfPath, 1, False).ReadAll
idx = InStrRev(text, marker)
If idx <= 0 Then
    MsgBox "安装包数据不完整，请重新下载安装包。", 48, "新疆消化内镜AI工作站"
    WScript.Quit 1
End If

tempRoot = shell.ExpandEnvironmentStrings("%TEMP%") & "\Xinjiang_Endoscopy_AI_Setup_" & Replace(CStr(Timer), ".", "")
b64Path = tempRoot & "\payload.b64"
zipPath = tempRoot & "\payload.zip"
appDir = tempRoot & "\app"

If Not fso.FolderExists(tempRoot) Then fso.CreateFolder(tempRoot)

Set b64File = fso.CreateTextFile(b64Path, True, False)
b64File.Write Mid(text, idx + Len(marker))
b64File.Close

cmd = "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command " & Chr(34) & _
      "$b=[IO.File]::ReadAllText('" & b64Path & "') -replace '[^A-Za-z0-9+/=]','';" & _
      "[IO.File]::WriteAllBytes('" & zipPath & "',[Convert]::FromBase64String($b));" & _
      "Expand-Archive -LiteralPath '" & zipPath & "' -DestinationPath '" & appDir & "' -Force;" & _
      "& '" & appDir & "\tools\Install-GERDWorkstation-Gui.ps1'" & Chr(34)

shell.Run cmd, 0, True

'-----BEGIN PAYLOAD BASE64-----
'@

$base64 = [Convert]::ToBase64String([System.IO.File]::ReadAllBytes($payloadZip))
$wrapped = ($base64 -split "(.{1,76})" | Where-Object { $_ -ne "" } | ForEach-Object { "'" + $_ }) -join "`r`n"
$ansi = [System.Text.Encoding]::Default
[System.IO.File]::WriteAllText($setupVbs, (($header -replace "`n", "`r`n") + $wrapped + "`r`n"), $ansi)

$item = Get-Item -LiteralPath $setupVbs
Write-Host "Done."
Write-Host "Installer: $($item.FullName)"
Write-Host "Size: $([math]::Round($item.Length / 1MB, 2)) MB"
Write-Host "Payload files: $payloadFileCount"
