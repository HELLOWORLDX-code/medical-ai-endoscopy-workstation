[CmdletBinding()]
param(
    [string]$Iscc = "",
    [string]$Version = "1.0.0"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProductName = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String("5paw55aG5raI5YyW5YaF6ZWcQUnlt6XkvZznq5k=")
)
$BuildManifestName = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String("5p6E5bu65riF5Y2VLmpzb24=")
)
$SourceDir = Join-Path $Root "dist\$ProductName"
$ReleaseDir = Join-Path $Root "release"
$StagingDir = Join-Path $ReleaseDir "_installer_staging"
$InstallerScript = Join-Path $Root "installer\$ProductName.iss"
$LanguageFile = Join-Path $Root "installer\ChineseSimplified.isl"
$ExpectedInstaller = Join-Path $ReleaseDir "${ProductName}_安装程序.exe"
$StagingInstaller = Join-Path $StagingDir "${ProductName}_安装程序.exe"
$HashFile = Join-Path $ReleaseDir "${ProductName}_安装程序_SHA256.txt"

function Stop-Build {
    param([string]$Message)
    throw "构建失败：$Message"
}

function Get-RelativeBuildPath {
    param([string]$BasePath, [string]$TargetPath)
    $BaseFull = [System.IO.Path]::GetFullPath($BasePath).TrimEnd('\') + '\'
    $TargetFull = [System.IO.Path]::GetFullPath($TargetPath)
    $BaseUri = New-Object System.Uri($BaseFull)
    $TargetUri = New-Object System.Uri($TargetFull)
    return [System.Uri]::UnescapeDataString(
        $BaseUri.MakeRelativeUri($TargetUri).ToString()
    ).Replace('/', '\')
}

function Find-Iscc {
    param([string]$ExplicitPath)

    if ($ExplicitPath) {
        if (Test-Path -LiteralPath $ExplicitPath -PathType Leaf) {
            return (Resolve-Path -LiteralPath $ExplicitPath).Path
        }
        Stop-Build "找不到指定的 Inno Setup 编译器。"
    }

    $Candidates = [System.Collections.Generic.List[string]]::new()
    if ($env:INNO_SETUP_ISCC) {
        $Candidates.Add($env:INNO_SETUP_ISCC)
    }
    if (${env:ProgramFiles(x86)}) {
        $Candidates.Add((Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"))
    }
    if ($env:ProgramFiles) {
        $Candidates.Add((Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"))
    }
    if ($env:LOCALAPPDATA) {
        $Candidates.Add((Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"))
    }

    $RegistryKeys = @(
        "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1",
        "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1",
        "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"
    )
    foreach ($Key in $RegistryKeys) {
        $Install = Get-ItemProperty -LiteralPath $Key -ErrorAction SilentlyContinue
        if ($Install -and $Install.InstallLocation) {
            $Candidates.Add((Join-Path $Install.InstallLocation "ISCC.exe"))
        }
    }

    foreach ($Candidate in $Candidates | Select-Object -Unique) {
        if ($Candidate -and (Test-Path -LiteralPath $Candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $Candidate).Path
        }
    }

    $Command = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
    if ($Command -and $Command.Source) {
        return $Command.Source
    }
    Stop-Build "未找到 Inno Setup 6.5+，请先离线安装。"
}

function Assert-TrustedIscc {
    param([Parameter(Mandatory = $true)][string]$Path)

    $Signature = Get-AuthenticodeSignature -LiteralPath $Path
    $Publisher = if ($Signature.SignerCertificate) {
        [string]$Signature.SignerCertificate.Subject
    }
    else {
        ""
    }
    $VersionInfo = (Get-Item -LiteralPath $Path).VersionInfo
    if ($Signature.Status -ne [System.Management.Automation.SignatureStatus]::Valid) {
        Stop-Build "Inno Setup 编译器数字签名无效，禁止生成安装包：$($Signature.Status)"
    }
    if ($Publisher -notmatch '(^|,\s*)O=Pyrsys B\.V\.(,|$)|CN=Pyrsys B\.V\.') {
        Stop-Build "Inno Setup 编译器发布者不是官方 Pyrsys B.V.，禁止生成安装包。"
    }
    if ([string]$VersionInfo.FileDescription -notlike "Inno Setup*") {
        Stop-Build "指定文件不是官方 Inno Setup 编译器。"
    }
    return [pscustomobject]@{
        Path = (Resolve-Path -LiteralPath $Path).Path
        Sha256 = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
        Publisher = $Publisher
        CertificateThumbprint = [string]$Signature.SignerCertificate.Thumbprint
        SignatureStatus = [string]$Signature.Status
    }
}

function Assert-NoKnownSynapticsFileInfector {
    $IndicatorFile = "C:\ProgramData\Synaptics\Synaptics.exe"
    $RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
    $RunName = "Synaptics Pointing Device Driver"
    $Indicators = [System.Collections.Generic.List[string]]::new()
    if (Get-Process -Name "Synaptics" -ErrorAction SilentlyContinue) {
        $Indicators.Add("运行中的 Synaptics.exe")
    }
    if (Test-Path -LiteralPath $IndicatorFile -PathType Leaf) {
        $Indicators.Add($IndicatorFile)
    }
    $RunProperties = Get-ItemProperty -LiteralPath $RunKey -ErrorAction SilentlyContinue
    $RunValue = if ($RunProperties) { $RunProperties.$RunName } else { "" }
    if ([string]$RunValue -match '\\ProgramData\\Synaptics\\Synaptics\.exe') {
        $Indicators.Add("当前用户 Synaptics 恶意启动项")
    }
    foreach ($Executable in (Get-ChildItem -LiteralPath $SourceDir -Recurse -File -Filter "*.exe" -Force -ErrorAction SilentlyContinue)) {
        if ([string]$Executable.VersionInfo.FileDescription -match '^Synaptics Pointing Device Driver') {
            $Indicators.Add($Executable.FullName)
        }
    }
    if (Test-Path -LiteralPath $ExpectedInstaller -PathType Leaf) {
        $ExistingInfo = (Get-Item -LiteralPath $ExpectedInstaller).VersionInfo
        if ([string]$ExistingInfo.FileDescription -match '^Synaptics Pointing Device Driver') {
            $Indicators.Add($ExpectedInstaller)
        }
    }
    if ($Indicators.Count -gt 0) {
        $Evidence = ($Indicators | Sort-Object -Unique) -join "；"
        Stop-Build "检测到会改写 EXE 的 Synaptics 文件感染器或受感染发布文件，禁止构建：$Evidence"
    }
}

try {
    Assert-NoKnownSynapticsFileInfector
    if ($Version -notmatch '^\d+\.\d+\.\d+(\.\d+)?$') {
        Stop-Build "版本号格式应为 1.0.0。"
    }
    if (-not (Test-Path -LiteralPath $InstallerScript -PathType Leaf)) {
        Stop-Build "缺少安装器工程文件。"
    }
    if (-not (Test-Path -LiteralPath $LanguageFile -PathType Leaf)) {
        Stop-Build "缺少简体中文语言文件。"
    }
    $ExpectedLanguageHash = "6753BE2C5E2740D859900FD902824DB2EC568DA5C5B52486524C9762D778B0B0"
    $LanguageHash = (Get-FileHash -LiteralPath $LanguageFile -Algorithm SHA256).Hash
    if ($LanguageHash -ne $ExpectedLanguageHash) {
        Stop-Build "简体中文语言文件校验失败。"
    }
    if (-not (Test-Path -LiteralPath $SourceDir -PathType Container)) {
        Stop-Build "请先生成 dist\$ProductName。"
    }

    $RequiredFiles = @(
        "$ProductName.exe",
        $BuildManifestName,
        "models\endoscopy_multiclass_current_best.pt",
        "models\endoscopy_polyp_specialist_v23.pt",
        "models\endoscopy_multiclass_v15_recovered_candidate.pt",
        "scripts\endoscopy_v24_ensemble_runtime.py",
        "ocr_models\PP-OCRv5_mobile_det\config.json",
        "ocr_models\PP-OCRv5_mobile_det\inference.json",
        "ocr_models\PP-OCRv5_mobile_det\inference.pdiparams",
        "ocr_models\PP-OCRv5_mobile_det\inference.yml",
        "ocr_models\PP-OCRv5_mobile_rec\config.json",
        "ocr_models\PP-OCRv5_mobile_rec\inference.json",
        "ocr_models\PP-OCRv5_mobile_rec\inference.pdiparams",
        "ocr_models\PP-OCRv5_mobile_rec\inference.yml"
    )
    foreach ($RelativePath in $RequiredFiles) {
        $AssetPath = Join-Path $SourceDir $RelativePath
        $Asset = Get-Item -LiteralPath $AssetPath -ErrorAction SilentlyContinue
        if (-not $Asset -or $Asset.Length -le 0) {
            Stop-Build "发布目录缺少必要文件：$RelativePath"
        }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $SourceDir "_internal") -PathType Container)) {
        Stop-Build "发布目录缺少 _internal，onedir 结构不完整。"
    }

    $ManifestPath = Join-Path $SourceDir $BuildManifestName
    try {
        $BuildManifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    }
    catch {
        Stop-Build "构建清单无法读取，请重新生成 EXE。"
    }
    $TrackedSources = [System.Collections.Generic.List[System.IO.FileInfo]]::new()
    foreach ($Relative in @(
        "main.py",
        "requirements.txt",
        "requirements-lock-win-py310.txt",
        "build_exe.ps1"
    )) {
        $TrackedSources.Add((Get-Item -LiteralPath (Join-Path $Root $Relative)))
    }
    foreach ($Folder in @("core", "ui", "configs", "scripts", "runtime_hooks")) {
        Get-ChildItem -LiteralPath (Join-Path $Root $Folder) -Recurse -File |
            Where-Object { $_.Extension -in @(".py", ".json") } |
            ForEach-Object { $TrackedSources.Add($_) }
    }
    $ManifestHashes = @{}
    foreach ($Property in $BuildManifest.source_hashes.PSObject.Properties) {
        $ManifestHashes[$Property.Name] = [string]$Property.Value
    }
    $CurrentSources = @($TrackedSources | Sort-Object FullName -Unique)
    if ($ManifestHashes.Count -ne $CurrentSources.Count) {
        Stop-Build "源码文件数量与构建清单不一致，禁止把旧 EXE 打进安装包。"
    }
    foreach ($Source in $CurrentSources) {
        $RelativePath = Get-RelativeBuildPath -BasePath $Root -TargetPath $Source.FullName
        $CurrentHash = (Get-FileHash -LiteralPath $Source.FullName -Algorithm SHA256).Hash
        if (-not $ManifestHashes.ContainsKey($RelativePath) -or $ManifestHashes[$RelativePath] -ne $CurrentHash) {
            Stop-Build "源码已在 EXE 构建后变化：$RelativePath。请先重新运行 build_exe.ps1。"
        }
    }
    $DistExe = Join-Path $SourceDir "$ProductName.exe"
    $DistExeHash = (Get-FileHash -LiteralPath $DistExe -Algorithm SHA256).Hash
    if ([string]$BuildManifest.executable_sha256 -ne $DistExeHash) {
        Stop-Build "发布 EXE 与构建清单不一致，禁止生成安装包。"
    }
    $ManifestDistFiles = @{}
    foreach ($Property in $BuildManifest.dist_files.PSObject.Properties) {
        $ManifestDistFiles[$Property.Name] = $Property.Value
    }
    $CurrentDistFiles = @(
        Get-ChildItem -LiteralPath $SourceDir -Recurse -File |
            Where-Object { $_.FullName -ne $ManifestPath } |
            Sort-Object FullName
    )
    if ($ManifestDistFiles.Count -ne $CurrentDistFiles.Count) {
        Stop-Build "onedir 文件数量与构建清单不一致，禁止生成安装包。"
    }
    foreach ($File in $CurrentDistFiles) {
        $RelativePath = Get-RelativeBuildPath -BasePath $SourceDir -TargetPath $File.FullName
        if (-not $ManifestDistFiles.ContainsKey($RelativePath)) {
            Stop-Build "构建清单未记录发布文件：$RelativePath。"
        }
        $ExpectedFile = $ManifestDistFiles[$RelativePath]
        $CurrentHash = (Get-FileHash -LiteralPath $File.FullName -Algorithm SHA256).Hash
        if ([int64]$ExpectedFile.size -ne [int64]$File.Length -or [string]$ExpectedFile.sha256 -ne $CurrentHash) {
            Stop-Build "发布文件与构建清单不一致：$RelativePath。"
        }
    }

    $IsccPath = Find-Iscc -ExplicitPath $Iscc
    $TrustedCompiler = Assert-TrustedIscc -Path $IsccPath
    $VersionInfo = (Get-Item -LiteralPath $IsccPath).VersionInfo
    $IsccVersionText = $VersionInfo.ProductVersion
    if (-not $IsccVersionText) {
        $IsccVersionText = $VersionInfo.FileVersion
    }
    $VersionMatch = [regex]::Match([string]$IsccVersionText, '(\d+)\.(\d+)')
    if ($VersionMatch.Success -and [int]$VersionMatch.Groups[1].Value -gt 0) {
        $DetectedMajor = [int]$VersionMatch.Groups[1].Value
        $DetectedMinor = [int]$VersionMatch.Groups[2].Value
    }
    else {
        # Some per-user installations expose 0.0.0.0 in EXE metadata.
        $HistoryPath = Join-Path (Split-Path -Parent $IsccPath) "whatsnew.htm"
        if (Test-Path -LiteralPath $HistoryPath -PathType Leaf) {
            $History = Get-Content -LiteralPath $HistoryPath -Raw -Encoding UTF8
            $HistoryMatch = [regex]::Match($History, 'class="ver">\s*(\d+)\.(\d+)\.')
            if ($HistoryMatch.Success) {
                $DetectedMajor = [int]$HistoryMatch.Groups[1].Value
                $DetectedMinor = [int]$HistoryMatch.Groups[2].Value
            }
        }
    }
    if ($DetectedMajor -ne 6 -or $DetectedMinor -lt 5) {
        Stop-Build "需要 Inno Setup 6.5 或更高的 6.x 版本。"
    }

    $SourceBytes = (Get-ChildItem -LiteralPath $SourceDir -Recurse -File |
        Measure-Object -Property Length -Sum).Sum
    if (-not $SourceBytes) {
        Stop-Build "发布目录为空。"
    }
    $SourceSizeGiB = [math]::Round([double]$SourceBytes / 1GB, 2)
    if ([int64]$SourceBytes -ge 3800000000L) {
        Write-Warning "源目录未压缩大小约 ${SourceSizeGiB}GB，将以真实 LZMA2 结果判断是否可发布。"
    }

    New-Item -ItemType Directory -Force -Path $StagingDir | Out-Null
    Write-Host "正在生成中文单一安装程序，请耐心等待……" -ForegroundColor Cyan
    Write-Host "源目录未压缩大小：$SourceSizeGiB GB" -ForegroundColor DarkCyan

    $CompilerArguments = @(
        "/Qp",
        "/DSourceDir=$SourceDir",
        "/DOutputDir=$StagingDir",
        "/DAppVersion=$Version",
        "/DLanguageFile=$LanguageFile",
        $InstallerScript
    )
    $CompilerAtExecution = Assert-TrustedIscc -Path $IsccPath
    if ($CompilerAtExecution.Sha256 -ne $TrustedCompiler.Sha256 -or
        $CompilerAtExecution.CertificateThumbprint -ne $TrustedCompiler.CertificateThumbprint) {
        Stop-Build "Inno Setup 编译器在校验后发生变化，禁止执行。"
    }
    & $IsccPath @CompilerArguments
    if ($LASTEXITCODE -ne 0) {
        Stop-Build "Inno Setup 编译未完成；单文件超限时不会静默分卷。"
    }
    if (-not (Test-Path -LiteralPath $StagingInstaller -PathType Leaf)) {
        Stop-Build "未生成预期的安装程序。"
    }

    $InstallerVersionInfo = (Get-Item -LiteralPath $StagingInstaller).VersionInfo
    $ExpectedDescription = "${ProductName}中文安装程序"
    $ExpectedPublisher = "${ProductName}项目组"
    if ([string]$InstallerVersionInfo.ProductName.Trim() -ne $ProductName) {
        Stop-Build "安装程序产品名异常，可能使用了不可信编译器。"
    }
    if ([string]$InstallerVersionInfo.FileDescription.Trim() -ne $ExpectedDescription) {
        Stop-Build "安装程序文件描述异常，可能使用了不可信编译器。"
    }
    if ([string]$InstallerVersionInfo.CompanyName.Trim() -ne $ExpectedPublisher) {
        Stop-Build "安装程序发布组织异常，可能使用了不可信编译器。"
    }

    $SetupExecutables = @(Get-ChildItem -LiteralPath $StagingDir -File -Filter "${ProductName}_安装程序*.exe" -ErrorAction SilentlyContinue)
    if ($SetupExecutables.Count -ne 1) {
        Stop-Build "安装器输出不是唯一的 Setup.exe。"
    }
    $UnexpectedSlices = @(Get-ChildItem -LiteralPath $StagingDir -File -Filter "${ProductName}_安装程序-*.bin" -ErrorAction SilentlyContinue)
    if ($UnexpectedSlices.Count -gt 0) {
        Stop-Build "检测到分卷文件，当前发布要求只允许一个安装程序。"
    }

    $InstallerSize = (Get-Item -LiteralPath $StagingInstaller).Length
    $StagingInstallerHash = (Get-FileHash -LiteralPath $StagingInstaller -Algorithm SHA256).Hash
    $MaxSetupBytes = 4000000000L
    if ([int64]$InstallerSize -ge $MaxSetupBytes) {
        Stop-Build "真实压缩后的单一安装程序必须小于 4GB。"
    }
    Move-Item -LiteralPath $StagingInstaller -Destination $ExpectedInstaller -Force

    # Check immediately and at multiple delayed checkpoints. A clean release host
    # remains mandatory; these checks only make post-build rewriting fail closed.
    $PublishedHash = $null
    $PublishedVersionInfo = $null
    $PreviousCheckpoint = 0
    foreach ($Checkpoint in @(0, 5, 15)) {
        if ($Checkpoint -gt $PreviousCheckpoint) {
            Start-Sleep -Seconds ($Checkpoint - $PreviousCheckpoint)
        }
        $PreviousCheckpoint = $Checkpoint
        $PublishedItem = Get-Item -LiteralPath $ExpectedInstaller -ErrorAction SilentlyContinue
        $PublishedHash = if ($PublishedItem) {
            Get-FileHash -LiteralPath $ExpectedInstaller -Algorithm SHA256
        }
        else {
            $null
        }
        $PublishedVersionInfo = if ($PublishedItem) { $PublishedItem.VersionInfo } else { $null }
        $PublishedIsStable = (
            $PublishedItem -and
            [int64]$PublishedItem.Length -eq [int64]$InstallerSize -and
            $PublishedHash.Hash -eq $StagingInstallerHash -and
            [string]$PublishedVersionInfo.ProductName.Trim() -eq $ProductName -and
            [string]$PublishedVersionInfo.FileDescription.Trim() -eq $ExpectedDescription -and
            [string]$PublishedVersionInfo.CompanyName.Trim() -eq $ExpectedPublisher
        )
        if (-not $PublishedIsStable) {
            $QuarantineDir = Join-Path $ReleaseDir ("旧版隔离_禁止使用_" + (Get-Date -Format "yyyyMMdd_HHmmss") + "_发布后被改写")
            New-Item -ItemType Directory -Force -Path $QuarantineDir | Out-Null
            if (Test-Path -LiteralPath $ExpectedInstaller -PathType Leaf) {
                Move-Item -LiteralPath $ExpectedInstaller -Destination (Join-Path $QuarantineDir (Split-Path -Leaf $ExpectedInstaller)) -Force
            }
            Stop-Build "安装器在生成后被外部进程改写，已隔离并阻止发布；请先完成系统安全清理。"
        }
    }

    $Hash = $PublishedHash
    $InstallerVersionInfo = $PublishedVersionInfo
    $BuildManifestHash = (Get-FileHash -LiteralPath $ManifestPath -Algorithm SHA256).Hash
    $HashText = @(
        "文件：$($Hash.Path)",
        "大小：$InstallerSize 字节",
        "SHA256：$($Hash.Hash)",
        "构建清单SHA256：$BuildManifestHash",
        "产品名：$($InstallerVersionInfo.ProductName.Trim())",
        "文件描述：$($InstallerVersionInfo.FileDescription.Trim())",
        "编译器：$($TrustedCompiler.Path)",
        "编译器SHA256：$($TrustedCompiler.Sha256)",
        "编译器证书指纹：$($TrustedCompiler.CertificateThumbprint)",
        "编译器签名：$($TrustedCompiler.SignatureStatus) / $($TrustedCompiler.Publisher)",
        "生成时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
    )
    Set-Content -LiteralPath $HashFile -Value $HashText -Encoding UTF8

    Start-Sleep -Seconds 2
    $FinalPublishedHash = (Get-FileHash -LiteralPath $ExpectedInstaller -Algorithm SHA256).Hash
    if ($FinalPublishedHash -ne $Hash.Hash) {
        $QuarantineDir = Join-Path $ReleaseDir ("旧版隔离_禁止使用_" + (Get-Date -Format "yyyyMMdd_HHmmss") + "_最终发布前被改写")
        New-Item -ItemType Directory -Force -Path $QuarantineDir | Out-Null
        Move-Item -LiteralPath $ExpectedInstaller -Destination (Join-Path $QuarantineDir (Split-Path -Leaf $ExpectedInstaller)) -Force
        Move-Item -LiteralPath $HashFile -Destination (Join-Path $QuarantineDir (Split-Path -Leaf $HashFile)) -Force
        Stop-Build "安装器在最终发布前再次被外部进程改写，已隔离并阻止发布。"
    }

    Write-Host "安装程序已生成：" -ForegroundColor Green
    Write-Host $ExpectedInstaller -ForegroundColor Cyan
    Write-Host "SHA256：$($Hash.Hash)" -ForegroundColor Green
}
catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
