[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Installer,
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Fa-f0-9]{64}$')][string]$ExpectedInstallerSha256,
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Fa-f0-9]{64}$')][string]$ExpectedBuildManifestSha256,
    [string]$OcrTestImage = "",
    [string[]]$OcrValidationSources = @(),
    [string]$InferenceTestImage = "",
    [string]$InstallDir = "",
    [switch]$KeepInstalled
)

$ErrorActionPreference = "Stop"
$ProductName = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String("5paw55aG5raI5YyW5YaF6ZWcQUnlt6XkvZznq5k=")
)
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$WorkspaceRoot = Split-Path -Parent $Root
$ValidationRoot = Join-Path $WorkspaceRoot "install_test"
$RunId = Get-Date -Format "yyyyMMdd_HHmmss"
if (-not $InstallDir) {
    $InstallDir = Join-Path $ValidationRoot "release_$RunId"
}
$Installer = [System.IO.Path]::GetFullPath($Installer)
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir)
$ValidationRoot = [System.IO.Path]::GetFullPath($ValidationRoot).TrimEnd('\') + '\'
if (-not $InstallDir.StartsWith($ValidationRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "验收安装目录必须位于工作区 install_test 内。"
}
if (-not (Test-Path -LiteralPath $Installer -PathType Leaf)) {
    throw "找不到待验收安装器：$Installer"
}
if (Test-Path -LiteralPath $InstallDir) {
    throw "验收安装目录已存在，拒绝覆盖：$InstallDir"
}
if ($InferenceTestImage -and -not (Test-Path -LiteralPath $InferenceTestImage -PathType Leaf)) {
    throw "图像验收图片不存在：$InferenceTestImage"
}

New-Item -ItemType Directory -Force -Path $ValidationRoot | Out-Null
$ArtifactRoot = Join-Path $ValidationRoot "release_validation_$RunId"
New-Item -ItemType Directory -Force -Path $ArtifactRoot | Out-Null
$InstallLog = Join-Path $ArtifactRoot "install.log"
$UninstallLog = Join-Path $ArtifactRoot "uninstall.log"
$OcrResultPath = Join-Path $ArtifactRoot "ocr_result.json"
$ImageResultPath = Join-Path $ArtifactRoot "image_result.json"
$SummaryPath = Join-Path $ArtifactRoot "验收结果.json"
$DataRoot = Join-Path $ArtifactRoot "app_data"
$UninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{2C181830-B731-4E07-A6A0-21BE7FE38C90}_is1"
$DesktopShortcut = Join-Path ([Environment]::GetFolderPath("Desktop")) "$ProductName.lnk"
$StartMenuShortcut = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\$ProductName\$ProductName.lnk"
$Exe = Join-Path $InstallDir "$ProductName.exe"
$Uninstaller = Join-Path $InstallDir "unins000.exe"
$UninstallerData = Join-Path $InstallDir "unins000.dat"
$ManifestPath = Join-Path $InstallDir "构建清单.json"
$Installed = $false
$InstallerLock = $null
$Summary = [ordered]@{
    ok = $false
    installer = $Installer
    installer_sha256 = ""
    expected_installer_sha256 = $ExpectedInstallerSha256.ToUpperInvariant()
    expected_build_manifest_sha256 = $ExpectedBuildManifestSha256.ToUpperInvariant()
    install_dir = $InstallDir
    manifest_files = 0
    verified_files = 0
    ocr = $null
    image = $null
    gui_startup_seconds = $null
    uninstall_ok = $false
    error = ""
}

function Assert-NoKnownSynapticsFileInfector {
    $IndicatorFile = "C:\ProgramData\Synaptics\Synaptics.exe"
    $RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
    $RunName = "Synaptics Pointing Device Driver"
    $RunProperties = Get-ItemProperty -LiteralPath $RunKey -ErrorAction SilentlyContinue
    $RunValue = if ($RunProperties) { $RunProperties.$RunName } else { "" }
    $Indicators = @()
    if (Get-Process -Name "Synaptics" -ErrorAction SilentlyContinue) {
        $Indicators += "运行中的 Synaptics.exe"
    }
    if (Test-Path -LiteralPath $IndicatorFile -PathType Leaf) {
        $Indicators += $IndicatorFile
    }
    if ([string]$RunValue -match '\\ProgramData\\Synaptics\\Synaptics\.exe') {
        $Indicators += "当前用户 Synaptics 恶意启动项"
    }
    if ($Indicators.Count -gt 0) {
        throw "验收主机存在 Synaptics 文件感染器，禁止执行任何安装器：$(($Indicators | Sort-Object -Unique) -join '；')"
    }
}

function Invoke-PackagedSelfTest {
    param(
        [Parameter(Mandatory = $true)][ValidateSet("ocr", "image")][string]$Mode,
        [Parameter(Mandatory = $true)][string]$ResultPath,
        [string]$Sample = ""
    )

    $OldValues = @{}
    foreach ($Name in @(
        "ENDOSCOPY_AI_DATA_DIR",
        "ENDOSCOPY_AI_OCR_SELF_TEST",
        "ENDOSCOPY_AI_OCR_SELF_TEST_RESULT",
        "ENDOSCOPY_AI_OCR_SELF_TEST_IMAGE",
        "ENDOSCOPY_AI_IMAGE_SELF_TEST",
        "ENDOSCOPY_AI_IMAGE_SELF_TEST_RESULT",
        "ENDOSCOPY_AI_IMAGE_SELF_TEST_IMAGE",
        "YOLO_CONFIG_DIR",
        "YOLO_AUTOINSTALL",
        "YOLO_VERBOSE"
    )) {
        $OldValues[$Name] = [Environment]::GetEnvironmentVariable($Name, "Process")
        [Environment]::SetEnvironmentVariable($Name, $null, "Process")
    }
    try {
        $env:ENDOSCOPY_AI_DATA_DIR = $DataRoot
        if ($Mode -eq "ocr") {
            $env:ENDOSCOPY_AI_OCR_SELF_TEST = "1"
            $env:ENDOSCOPY_AI_OCR_SELF_TEST_RESULT = $ResultPath
            $env:ENDOSCOPY_AI_OCR_SELF_TEST_IMAGE = $Sample
        }
        else {
            $env:ENDOSCOPY_AI_IMAGE_SELF_TEST = "1"
            $env:ENDOSCOPY_AI_IMAGE_SELF_TEST_RESULT = $ResultPath
            $env:ENDOSCOPY_AI_IMAGE_SELF_TEST_IMAGE = $Sample
        }
        $Process = Start-Process -FilePath $Exe -WindowStyle Hidden -Wait -PassThru
        if ($Process.ExitCode -ne 0) {
            throw "$Mode 自检进程失败，退出码：$($Process.ExitCode)"
        }
        if (-not (Test-Path -LiteralPath $ResultPath -PathType Leaf)) {
            throw "$Mode 自检没有生成结果文件。"
        }
        $Result = Get-Content -LiteralPath $ResultPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if (-not $Result.ok) {
            throw "$Mode 自检未通过。"
        }
        return $Result
    }
    finally {
        foreach ($Name in $OldValues.Keys) {
            [Environment]::SetEnvironmentVariable($Name, $OldValues[$Name], "Process")
        }
    }
}

function Resolve-OcrReleaseSources {
    param([string[]]$Values)

    $ImageExtensions = @(".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")
    $SupportedExtensions = $ImageExtensions + ".pdf"
    $Files = [System.Collections.Generic.List[System.IO.FileInfo]]::new()
    $Seen = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($Value in $Values) {
        if (-not $Value -or -not $Value.Trim()) {
            continue
        }
        $FullPath = [System.IO.Path]::GetFullPath($Value)
        if (-not (Test-Path -LiteralPath $FullPath)) {
            throw "OCR 验收样本不存在：$Value"
        }
        $Candidates = if (Test-Path -LiteralPath $FullPath -PathType Container) {
            Get-ChildItem -LiteralPath $FullPath -File | Sort-Object Name
        }
        else {
            @(Get-Item -LiteralPath $FullPath)
        }
        foreach ($Candidate in $Candidates) {
            if ($Candidate.Extension.ToLowerInvariant() -notin $SupportedExtensions) {
                continue
            }
            if ($Seen.Add($Candidate.FullName)) {
                $Files.Add($Candidate)
            }
        }
    }
    if ($Files.Count -eq 0) {
        throw "必须提供至少 4 张真实中文报告图片和 1 份真实 PDF 作为 OCR 验收样本。"
    }
    $Images = @($Files | Where-Object { $_.Extension.ToLowerInvariant() -in $ImageExtensions })
    $Pdfs = @($Files | Where-Object { $_.Extension.ToLowerInvariant() -eq ".pdf" })
    if ($Images.Count -lt 4 -or $Pdfs.Count -lt 1) {
        throw "OCR 验收样本不足：需要至少 4 张报告图片和 1 份 PDF；实际为 $($Images.Count) 张图片、$($Pdfs.Count) 份 PDF。"
    }
    return @($Files | Sort-Object FullName)
}

$RequestedOcrValidationSources = @($OcrValidationSources)
if ($OcrTestImage) {
    $RequestedOcrValidationSources += $OcrTestImage
}
$OcrReleaseSources = Resolve-OcrReleaseSources -Values $RequestedOcrValidationSources

try {
    Assert-NoKnownSynapticsFileInfector
    # Keep a read-only, non-write-sharing handle open through installation so the
    # verified bytes cannot be replaced between the hash check and CreateProcess.
    $InstallerLock = [System.IO.File]::Open(
        $Installer,
        [System.IO.FileMode]::Open,
        [System.IO.FileAccess]::Read,
        [System.IO.FileShare]::Read
    )
    $ActualInstallerSha256 = (Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash
    $Summary.installer_sha256 = $ActualInstallerSha256
    if ($ActualInstallerSha256 -ne $ExpectedInstallerSha256.ToUpperInvariant()) {
        throw "安装器 SHA256 与外部预期值不一致，禁止执行。"
    }
    $InstallerInfo = (Get-Item -LiteralPath $Installer).VersionInfo
    if ([string]$InstallerInfo.ProductName.Trim() -ne $ProductName -or
        [string]$InstallerInfo.FileDescription.Trim() -ne "${ProductName}中文安装程序" -or
        [string]$InstallerInfo.CompanyName.Trim() -ne "${ProductName}项目组") {
        throw "安装器产品元数据异常，禁止执行。"
    }

    $InstallArguments = @(
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/CURRENTUSER",
        "/TASKS=desktopicon",
        "/DIR=`"$InstallDir`"",
        "/LOG=`"$InstallLog`""
    )
    $InstallProcess = Start-Process -FilePath $Installer -ArgumentList $InstallArguments -WindowStyle Hidden -Wait -PassThru
    if ($InstallProcess.ExitCode -ne 0) {
        throw "静默安装失败，退出码：$($InstallProcess.ExitCode)"
    }
    $InstallerLock.Dispose()
    $InstallerLock = $null
    $Installed = $true

    foreach ($Required in @($Exe, $Uninstaller, $UninstallerData, $ManifestPath, $DesktopShortcut, $StartMenuShortcut)) {
        if (-not (Test-Path -LiteralPath $Required)) {
            throw "安装后缺少必要文件或快捷方式：$Required"
        }
    }
    if (-not (Test-Path -LiteralPath $UninstallKey)) {
        throw "安装后没有写入当前用户卸载注册项。"
    }
    $Shell = New-Object -ComObject WScript.Shell
    foreach ($ShortcutPath in @($DesktopShortcut, $StartMenuShortcut)) {
        $Shortcut = $Shell.CreateShortcut($ShortcutPath)
        if ([System.IO.Path]::GetFullPath($Shortcut.TargetPath) -ne [System.IO.Path]::GetFullPath($Exe)) {
            throw "快捷方式目标不是本次验收安装目录：$ShortcutPath"
        }
    }

    $UninstallerInfo = (Get-Item -LiteralPath $Uninstaller).VersionInfo
    $UninstallerSignature = Get-AuthenticodeSignature -LiteralPath $Uninstaller
    if ([string]$UninstallerInfo.FileDescription -ne "Setup/Uninstall" -or
        [string]$UninstallerInfo.CompanyName -notmatch "jrsoftware\.org" -or
        $UninstallerSignature.Status -ne [System.Management.Automation.SignatureStatus]::Valid -or
        [string]$UninstallerSignature.SignerCertificate.Subject -notmatch "Pyrsys B\.V\.") {
        throw "安装后卸载器来源或签名异常。"
    }

    $InstalledManifestSha256 = (Get-FileHash -LiteralPath $ManifestPath -Algorithm SHA256).Hash
    if ($InstalledManifestSha256 -ne $ExpectedBuildManifestSha256.ToUpperInvariant()) {
        throw "安装后的构建清单与外部预期哈希不一致。"
    }
    $Manifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $ManifestEntries = @($Manifest.dist_files.PSObject.Properties)
    $Summary.manifest_files = $ManifestEntries.Count
    $ExpectedPaths = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($Entry in $ManifestEntries) {
        $RelativePath = ([string]$Entry.Name).Replace('/', '\')
        $null = $ExpectedPaths.Add($RelativePath)
        $InstalledFile = Join-Path $InstallDir $RelativePath
        if (-not (Test-Path -LiteralPath $InstalledFile -PathType Leaf)) {
            throw "安装文件缺失：$($Entry.Name)"
        }
        $FileInfo = Get-Item -LiteralPath $InstalledFile
        if ([int64]$FileInfo.Length -ne [int64]$Entry.Value.size) {
            throw "安装文件大小不一致：$($Entry.Name)"
        }
        $ActualHash = (Get-FileHash -LiteralPath $InstalledFile -Algorithm SHA256).Hash
        if ($ActualHash -ne [string]$Entry.Value.sha256) {
            throw "安装文件哈希不一致：$($Entry.Name)"
        }
        $Summary.verified_files++
    }
    $AllowedInstallerFiles = @("unins000.dat", "unins000.exe", "构建清单.json")
    $UnexpectedFiles = @()
    foreach ($InstalledFile in (Get-ChildItem -LiteralPath $InstallDir -Recurse -File -Force)) {
        $RelativePath = $InstalledFile.FullName.Substring($InstallDir.Length).TrimStart('\')
        if (-not $ExpectedPaths.Contains($RelativePath) -and $RelativePath -notin $AllowedInstallerFiles) {
            $UnexpectedFiles += $RelativePath
        }
    }
    if ($UnexpectedFiles.Count -gt 0) {
        throw "安装目录存在构建清单之外的附加载荷：$(($UnexpectedFiles | Sort-Object) -join '；')"
    }

    $OcrRecords = @()
    $OcrSampleIndex = 0
    foreach ($OcrSample in $OcrReleaseSources) {
        $OcrSampleIndex++
        $OcrResultPath = Join-Path $ArtifactRoot ("ocr_result_{0:D2}.json" -f $OcrSampleIndex)
        $OcrResult = Invoke-PackagedSelfTest -Mode ocr -ResultPath $OcrResultPath -Sample $OcrSample.FullName
        if ([int]$OcrResult.details.chinese_character_count -le 0) {
            throw "OCR 验收样本未识别出中文：$($OcrSample.FullName)"
        }
        $OcrRecords += [ordered]@{
            source = $OcrSample.FullName
            source_type = $OcrSample.Extension.TrimStart('.').ToLowerInvariant()
            passed = $true
            recognized_text_length = [int]$OcrResult.details.recognized_text_length
            chinese_character_count = [int]$OcrResult.details.chinese_character_count
            result_path = $OcrResultPath
        }
    }
    $Summary.ocr = [ordered]@{
        required_report_images = 4
        required_pdfs = 1
        report_image_count = @($OcrReleaseSources | Where-Object { $_.Extension.ToLowerInvariant() -ne ".pdf" }).Count
        pdf_count = @($OcrReleaseSources | Where-Object { $_.Extension.ToLowerInvariant() -eq ".pdf" }).Count
        passed_count = $OcrRecords.Count
        records = $OcrRecords
    }

    if (-not $InferenceTestImage) {
        $InferenceTestImage = Get-ChildItem -LiteralPath (Join-Path $InstallDir "review_reports") -Recurse -File -Include *.jpg,*.jpeg,*.png |
            Select-Object -First 1 -ExpandProperty FullName
    }
    if (-not $InferenceTestImage) {
        throw "找不到三模型推理验收图片。"
    }
    $ImageResult = Invoke-PackagedSelfTest -Mode image -ResultPath $ImageResultPath -Sample $InferenceTestImage
    $RequiredModels = @("current_best", "polyp_specialist_v23", "v15_residue_specialist")
    $ExecutedModels = @($ImageResult.model_execution.models)
    foreach ($Model in $RequiredModels) {
        if ($Model -notin $ExecutedModels) {
            throw "三模型推理缺少：$Model"
        }
    }
    $Summary.image = $ImageResult

    $Started = Get-Date
    $GuiProcess = Start-Process -FilePath $Exe -PassThru
    $Ready = $false
    for ($Attempt = 0; $Attempt -lt 60; $Attempt++) {
        Start-Sleep -Milliseconds 250
        $GuiProcess.Refresh()
        if ($GuiProcess.HasExited) {
            break
        }
        if ($GuiProcess.MainWindowHandle -ne 0 -and $GuiProcess.Responding) {
            $Ready = $true
            break
        }
    }
    if (-not $Ready) {
        throw "安装版 GUI 未在 15 秒内进入可响应状态。"
    }
    $Summary.gui_startup_seconds = [math]::Round(((Get-Date) - $Started).TotalSeconds, 3)
    $null = $GuiProcess.CloseMainWindow()
    if (-not $GuiProcess.WaitForExit(10000)) {
        Stop-Process -Id $GuiProcess.Id -Force
    }

    if (-not $KeepInstalled) {
        $UninstallArguments = @(
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/LOG=`"$UninstallLog`""
        )
        $UninstallProcess = Start-Process -FilePath $Uninstaller -ArgumentList $UninstallArguments -WindowStyle Hidden -Wait -PassThru
        if ($UninstallProcess.ExitCode -ne 0) {
            throw "静默卸载失败，退出码：$($UninstallProcess.ExitCode)"
        }
        for ($Attempt = 0; $Attempt -lt 80; $Attempt++) {
            if (-not (Test-Path -LiteralPath $UninstallKey) -and
                -not (Test-Path -LiteralPath $DesktopShortcut) -and
                -not (Test-Path -LiteralPath $StartMenuShortcut) -and
                -not (Test-Path -LiteralPath $InstallDir)) {
                break
            }
            Start-Sleep -Milliseconds 250
        }
        if ((Test-Path -LiteralPath $UninstallKey) -or
            (Test-Path -LiteralPath $DesktopShortcut) -or
            (Test-Path -LiteralPath $StartMenuShortcut) -or
            (Test-Path -LiteralPath $InstallDir)) {
            throw "卸载完成后仍残留程序目录、注册项或快捷方式。"
        }
        $Installed = $false
        $Summary.uninstall_ok = $true
    }
    else {
        $Summary.uninstall_ok = $null
    }

    $Summary.ok = $true
}
catch {
    $Summary.error = $_.Exception.Message
    throw
}
finally {
    if ($InstallerLock) {
        $InstallerLock.Dispose()
        $InstallerLock = $null
    }
    $Summary | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $SummaryPath -Encoding UTF8
    Write-Host "验收结果：$SummaryPath"
    if ($Installed -and -not $KeepInstalled) {
        Write-Warning "验收失败后仍有安装实例，请使用 $Uninstaller 清理。"
    }
}

Write-Host "安装器发布验收通过。" -ForegroundColor Green
Write-Host ($Summary | ConvertTo-Json -Depth 4)
