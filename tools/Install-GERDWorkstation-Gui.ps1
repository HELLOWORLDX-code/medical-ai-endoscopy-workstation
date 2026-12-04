$ErrorActionPreference = "Stop"

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

function Resolve-FullPath($Path) {
    $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
}

function Get-PythonCommand {
    $pathCandidates = @(
        @{ Exe = "py"; Args = @("-3") },
        @{ Exe = "python"; Args = @() },
        @{ Exe = "python3"; Args = @() }
    )
    $fixedCandidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
        "C:\Program Files\Python311\python.exe",
        "C:\Program Files\Python312\python.exe"
    ) | Where-Object { Test-Path $_ } | ForEach-Object {
        @{ Exe = $_; Args = @() }
    }
    $candidates = @($pathCandidates) + @($fixedCandidates)
    foreach ($candidate in $candidates) {
        try {
            $output = & $candidate.Exe @($candidate.Args + @("--version")) 2>$null
            if ($LASTEXITCODE -eq 0 -and "$output" -match "Python 3") {
                return $candidate
            }
        } catch {
        }
    }
    return $null
}

function Install-PythonByWinget {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        return $false
    }
    & winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements
    return ($LASTEXITCODE -eq 0)
}

function Copy-ProjectFiles($SourceRoot, $TargetRoot) {
    $source = Resolve-FullPath $SourceRoot
    $target = Resolve-FullPath $TargetRoot
    if ($source.TrimEnd([char]92) -ieq $target.TrimEnd([char]92)) {
        return
    }
    if ($target.TrimEnd([char]92).StartsWith($source.TrimEnd([char]92) + "\", [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "安装目录不能放在安装包临时目录里面。请换到 D:\Xinjiang_Endoscopy_AI 或默认目录。"
    }

    New-Item -ItemType Directory -Force -Path $target | Out-Null
    $args = @(
        $source,
        $target,
        "/E",
        "/XD", ".venv", ".git", ".agents", ".codex", ".pytest_cache", "__pycache__", "runtime",
        "/XF", "*.pyc", "*.pyo",
        "/NFL", "/NDL", "/NJH", "/NJS", "/NP"
    )
    & robocopy @args | Out-Null
    if ($LASTEXITCODE -gt 7) {
        throw "复制软件文件失败。robocopy exit code: $LASTEXITCODE"
    }
}

function New-DesktopShortcut($ProjectRoot) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $shortcutName = $env:GERD_SHORTCUT_NAME
    if ([string]::IsNullOrWhiteSpace($shortcutName)) {
        $shortcutName = "新疆消化内镜AI工作站.lnk"
    }
    $shortcutPath = Join-Path $desktop $shortcutName
    $targetPath = Join-Path $ProjectRoot "00_RUN_SOFTWARE.cmd"
    $iconPath = Join-Path $ProjectRoot "assets\gerd_icon.ico"

    if (!(Test-Path $targetPath)) { throw "找不到启动文件：$targetPath" }

    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $targetPath
    $shortcut.WorkingDirectory = $ProjectRoot
    if (Test-Path $iconPath) {
        $shortcut.IconLocation = "$iconPath,0"
    }
    $shortcut.Description = "新疆消化内镜AI辅助诊疗工作站"
    $shortcut.WindowStyle = 1
    $shortcut.Save()
}

function Install-Dependencies($VenvPython, $InstallRoot) {
    $requirements = Join-Path $InstallRoot "requirements.txt"
    $wheelDir = Join-Path $InstallRoot "wheels"
    & $VenvPython -m pip install --upgrade pip | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "升级 pip 失败。" }

    if ((Test-Path $wheelDir) -and ((Get-ChildItem -Path $wheelDir -Filter *.whl -File -ErrorAction SilentlyContinue | Measure-Object).Count -gt 0)) {
        Add-Log "发现离线依赖包，优先从 wheels 文件夹安装..."
        & $VenvPython -m pip install --no-index --find-links $wheelDir -r $requirements | Out-Null
        if ($LASTEXITCODE -eq 0) { return }
        Add-Log "离线安装失败，正在尝试联网安装..."
    }

    Add-Log "正在联网安装 AI 运行组件，首次可能需要几分钟..."
    & $VenvPython -m pip install -r $requirements | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "安装依赖失败，请检查网络，或把离线 wheel 依赖包放入 wheels 文件夹。" }
}

function Invoke-Preflight($VenvPython, $InstallRoot) {
    Push-Location $InstallRoot
    try {
        $output = & $VenvPython -m src.preflight --root $InstallRoot 2>&1
        foreach ($line in $output) {
            if (-not [string]::IsNullOrWhiteSpace($line)) { Add-Log $line }
        }
        if ($LASTEXITCODE -ne 0) {
            throw "核心AI组件仍未就绪，请查看上方缺失清单。"
        }
    } finally {
        Pop-Location
    }
}

$SourceRoot = Split-Path -Parent $PSScriptRoot
$DefaultInstall = Join-Path $env:LOCALAPPDATA "Xinjiang_Endoscopy_AI"

$form = New-Object System.Windows.Forms.Form
$form.Text = "新疆消化内镜AI工作站 - 一键安装"
$form.StartPosition = "CenterScreen"
$form.Size = New-Object System.Drawing.Size(680, 520)
$form.MinimumSize = New-Object System.Drawing.Size(620, 460)
$form.Font = New-Object System.Drawing.Font("Microsoft YaHei UI", 9)

$title = New-Object System.Windows.Forms.Label
$title.Text = "新疆消化内镜AI辅助诊疗工作站"
$title.Font = New-Object System.Drawing.Font("Microsoft YaHei UI", 16, [System.Drawing.FontStyle]::Bold)
$title.AutoSize = $true
$title.Location = New-Object System.Drawing.Point(24, 20)
$form.Controls.Add($title)

$desc = New-Object System.Windows.Forms.Label
$desc.Text = "选择安装位置后点击开始。安装器会自动检查 Python、安装依赖、创建桌面快捷方式。"
$desc.AutoSize = $true
$desc.Location = New-Object System.Drawing.Point(26, 60)
$form.Controls.Add($desc)

$pathLabel = New-Object System.Windows.Forms.Label
$pathLabel.Text = "安装位置："
$pathLabel.AutoSize = $true
$pathLabel.Location = New-Object System.Drawing.Point(26, 100)
$form.Controls.Add($pathLabel)

$pathBox = New-Object System.Windows.Forms.TextBox
$pathBox.Text = $DefaultInstall
$pathBox.Location = New-Object System.Drawing.Point(100, 96)
$pathBox.Size = New-Object System.Drawing.Size(420, 25)
$form.Controls.Add($pathBox)

$browseButton = New-Object System.Windows.Forms.Button
$browseButton.Text = "选择..."
$browseButton.Location = New-Object System.Drawing.Point(535, 94)
$browseButton.Size = New-Object System.Drawing.Size(90, 30)
$form.Controls.Add($browseButton)

$startCheck = New-Object System.Windows.Forms.CheckBox
$startCheck.Text = "安装完成后立即启动软件"
$startCheck.Checked = $true
$startCheck.AutoSize = $true
$startCheck.Location = New-Object System.Drawing.Point(100, 132)
$form.Controls.Add($startCheck)

$logBox = New-Object System.Windows.Forms.TextBox
$logBox.Multiline = $true
$logBox.ReadOnly = $true
$logBox.ScrollBars = "Vertical"
$logBox.Location = New-Object System.Drawing.Point(28, 170)
$logBox.Size = New-Object System.Drawing.Size(600, 230)
$logBox.Anchor = "Top,Bottom,Left,Right"
$form.Controls.Add($logBox)

$installButton = New-Object System.Windows.Forms.Button
$installButton.Text = "开始安装"
$installButton.Location = New-Object System.Drawing.Point(360, 420)
$installButton.Size = New-Object System.Drawing.Size(120, 36)
$installButton.Anchor = "Bottom,Right"
$form.Controls.Add($installButton)

$closeButton = New-Object System.Windows.Forms.Button
$closeButton.Text = "关闭"
$closeButton.Location = New-Object System.Drawing.Point(500, 420)
$closeButton.Size = New-Object System.Drawing.Size(120, 36)
$closeButton.Anchor = "Bottom,Right"
$form.Controls.Add($closeButton)

function Add-Log($Message) {
    $logBox.AppendText("[$((Get-Date).ToString('HH:mm:ss'))] $Message`r`n")
    $logBox.SelectionStart = $logBox.Text.Length
    $logBox.ScrollToCaret()
    [System.Windows.Forms.Application]::DoEvents()
}

$browseButton.Add_Click({
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = "请选择软件安装位置"
    $dialog.SelectedPath = $pathBox.Text
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $pathBox.Text = $dialog.SelectedPath
    }
})

$closeButton.Add_Click({ $form.Close() })

$installButton.Add_Click({
    $installButton.Enabled = $false
    $browseButton.Enabled = $false
    try {
        $InstallRoot = Resolve-FullPath ($pathBox.Text.Trim('"'))
        Add-Log "安装位置：$InstallRoot"

        Add-Log "正在复制软件文件..."
        Copy-ProjectFiles -SourceRoot $SourceRoot -TargetRoot $InstallRoot

        Add-Log "正在检查 Python 环境..."
        $python = Get-PythonCommand
        if (-not $python) {
            Add-Log "未发现 Python，正在尝试自动安装 Python 3.11..."
            $installed = Install-PythonByWinget
            if ($installed) {
                $python = Get-PythonCommand
            }
        }
        if (-not $python) {
            [System.Windows.Forms.MessageBox]::Show(
                "自动安装 Python 失败。请安装 Python 3.10+ 后重新运行安装器。`n下载页面将自动打开。",
                "需要 Python",
                [System.Windows.Forms.MessageBoxButtons]::OK,
                [System.Windows.Forms.MessageBoxIcon]::Information
            ) | Out-Null
            Start-Process "https://www.python.org/downloads/windows/"
            throw "未找到 Python 3。"
        }
        Add-Log "Python 已就绪。"

        Add-Log "正在创建本地运行环境..."
        $venvDir = Join-Path $InstallRoot ".venv"
        $venvPython = Join-Path $venvDir "Scripts\python.exe"
        if (!(Test-Path $venvPython)) {
            & $python.Exe @($python.Args + @("-m", "venv", $venvDir))
            if ($LASTEXITCODE -ne 0) { throw "创建本地运行环境失败。" }
        }

        Add-Log "正在安装依赖，第一次可能需要几分钟..."
        Install-Dependencies -VenvPython $venvPython -InstallRoot $InstallRoot

        Add-Log "正在检查核心AI组件..."
        Invoke-Preflight -VenvPython $venvPython -InstallRoot $InstallRoot

        Add-Log "正在创建桌面快捷方式..."
        $env:GERD_SHORTCUT_NAME = "新疆消化内镜AI工作站.lnk"
        New-DesktopShortcut -ProjectRoot $InstallRoot

        Add-Log "安装完成。"
        [System.Windows.Forms.MessageBox]::Show(
            "安装完成。桌面已创建快捷方式：新疆消化内镜AI工作站。",
            "安装完成",
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Information
        ) | Out-Null

        if ($startCheck.Checked) {
            Start-Process (Join-Path $InstallRoot "00_RUN_SOFTWARE.cmd") -WorkingDirectory $InstallRoot
        }
    } catch {
        Add-Log "安装失败：$($_.Exception.Message)"
        [System.Windows.Forms.MessageBox]::Show(
            "安装没有完成：`n$($_.Exception.Message)",
            "安装失败",
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Warning
        ) | Out-Null
    } finally {
        $installButton.Enabled = $true
        $browseButton.Enabled = $true
    }
})

Add-Log "准备就绪。点击“开始安装”即可。"
[void]$form.ShowDialog()
