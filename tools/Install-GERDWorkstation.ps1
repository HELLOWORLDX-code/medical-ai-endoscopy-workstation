$ErrorActionPreference = "Stop"

function Write-Step($Message) {
    Write-Host ""
    Write-Host "==== $Message ====" -ForegroundColor Cyan
}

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

function Get-PythonCommandFromPathOnly {
    $candidates = @(
        @{ Exe = "py"; Args = @("-3") },
        @{ Exe = "python"; Args = @() },
        @{ Exe = "python3"; Args = @() }
    )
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
    Write-Host "Python was not found. Trying to install Python 3.11 by winget..." -ForegroundColor Yellow
    & winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements
    return ($LASTEXITCODE -eq 0)
}

function Copy-ProjectFiles($SourceRoot, $TargetRoot) {
    $source = Resolve-FullPath $SourceRoot
    $target = Resolve-FullPath $TargetRoot
    if ($source.TrimEnd([char]92) -ieq $target.TrimEnd([char]92)) {
        Write-Host "Install folder is the current folder. Skip copying."
        return
    }
    if ($target.TrimEnd([char]92).StartsWith($source.TrimEnd([char]92) + "\", [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Install folder cannot be inside the source folder. Please choose another folder, for example D:\Xinjiang_Endoscopy_AI."
    }

    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Write-Host "Copying files to: $target"
    $args = @(
        $source,
        $target,
        "/E",
        "/XD", ".venv", ".git", ".agents", ".codex", ".pytest_cache", "__pycache__", "runtime",
        "/XF", "*.pyc",
        "/NFL", "/NDL", "/NJH", "/NJS", "/NP"
    )
    & robocopy @args | Out-Null
    if ($LASTEXITCODE -gt 7) {
        throw "File copy failed. robocopy exit code: $LASTEXITCODE"
    }
}

function New-DesktopShortcut($ProjectRoot) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $shortcutName = $env:GERD_SHORTCUT_NAME
    if ([string]::IsNullOrWhiteSpace($shortcutName)) {
        $shortcutName = "Xinjiang Endoscopy AI Workstation.lnk"
    }
    $shortcutPath = Join-Path $desktop $shortcutName
    $targetPath = Join-Path $ProjectRoot "00_RUN_SOFTWARE.cmd"
    $iconPath = Join-Path $ProjectRoot "assets\gerd_icon.ico"

    if (!(Test-Path $targetPath)) { throw "Start file not found: $targetPath" }

    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $targetPath
    $shortcut.WorkingDirectory = $ProjectRoot
    if (Test-Path $iconPath) {
        $shortcut.IconLocation = "$iconPath,0"
    }
    $shortcut.Description = "Xinjiang endoscopy AI workstation"
    $shortcut.WindowStyle = 1
    $shortcut.Save()
    Write-Host "Desktop shortcut created: $shortcutPath" -ForegroundColor Green
}

function Install-Dependencies($VenvPython, $InstallRoot) {
    $requirements = Join-Path $InstallRoot "requirements.txt"
    $wheelDir = Join-Path $InstallRoot "wheels"
    & $VenvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip." }

    if ((Test-Path $wheelDir) -and ((Get-ChildItem -Path $wheelDir -Filter *.whl -File -ErrorAction SilentlyContinue | Measure-Object).Count -gt 0)) {
        Write-Host "Offline wheels found. Installing dependencies from: $wheelDir" -ForegroundColor Cyan
        & $VenvPython -m pip install --no-index --find-links $wheelDir -r $requirements
        if ($LASTEXITCODE -eq 0) { return }
        Write-Host "Offline install failed. Trying online install..." -ForegroundColor Yellow
    }

    Write-Host "Installing dependencies from online Python package index. This may take several minutes..." -ForegroundColor Cyan
    & $VenvPython -m pip install -r $requirements
    if ($LASTEXITCODE -ne 0) { throw "Failed to install dependencies. Please check network or provide a wheels folder." }
}

function Invoke-Preflight($VenvPython, $InstallRoot) {
    Push-Location $InstallRoot
    try {
        & $VenvPython -m src.preflight --root $InstallRoot
        if ($LASTEXITCODE -ne 0) {
            throw "Core AI components are still missing. Please check the preflight list above."
        }
    } finally {
        Pop-Location
    }
}

$SourceRoot = Split-Path -Parent $PSScriptRoot

Write-Step "Choose install folder"
$defaultInstall = Join-Path $env:LOCALAPPDATA "Xinjiang_Endoscopy_AI"
Write-Host "Default install folder: $defaultInstall"
$inputPath = Read-Host "Input install folder, or press Enter for default"
if ([string]::IsNullOrWhiteSpace($inputPath)) {
    $InstallRoot = $defaultInstall
} else {
    $InstallRoot = $inputPath.Trim('"')
}
$InstallRoot = Resolve-FullPath $InstallRoot
Write-Host "Install to: $InstallRoot" -ForegroundColor Green

Write-Step "Copy software files"
Copy-ProjectFiles -SourceRoot $SourceRoot -TargetRoot $InstallRoot

Write-Step "Check Python"
$python = Get-PythonCommand
if (-not $python) {
    $installed = Install-PythonByWinget
    if ($installed) {
        $python = Get-PythonCommand
    }
}
if (-not $python) {
    Write-Host "Python auto install failed. Please install Python 3.10+ and enable Add python.exe to PATH." -ForegroundColor Red
    Write-Host "Download: https://www.python.org/downloads/windows/"
    Start-Process "https://www.python.org/downloads/windows/"
    throw "Python 3 was not found."
}
Write-Host "Python ready: $($python.Exe) $($python.Args -join ' ')" -ForegroundColor Green

Write-Step "Create local runtime"
$venvDir = Join-Path $InstallRoot ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
if (!(Test-Path $venvPython)) {
    & $python.Exe @($python.Args + @("-m", "venv", $venvDir))
    if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }
} else {
    Write-Host "Local runtime already exists. Skip creating."
}

Write-Step "Install dependencies"
Install-Dependencies -VenvPython $venvPython -InstallRoot $InstallRoot

Write-Step "Preflight core AI components"
Invoke-Preflight -VenvPython $venvPython -InstallRoot $InstallRoot

Write-Step "Create desktop shortcut"
New-DesktopShortcut -ProjectRoot $InstallRoot

Write-Step "Done"
Write-Host "You can start the software from the desktop shortcut or 00_RUN_SOFTWARE.cmd." -ForegroundColor Green
$runNow = Read-Host "Start now? Input Y to start, or press Enter to exit"
if ($runNow -match "^[Yy]") {
    Start-Process (Join-Path $InstallRoot "00_RUN_SOFTWARE.cmd") -WorkingDirectory $InstallRoot
}
