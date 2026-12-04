[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$InstalledAppRoot,
    [Parameter(Mandatory = $true)][string]$InstallerPath,
    [Parameter(Mandatory = $true)][string]$EvidencePath
)

$ErrorActionPreference = "Stop"
$installedRoot = (Resolve-Path -LiteralPath $InstalledAppRoot).Path
$installer = (Resolve-Path -LiteralPath $InstallerPath).Path
$appExecutable = Join-Path $installedRoot "medical-ai-workstation.exe"
if (-not (Test-Path -LiteralPath $appExecutable -PathType Leaf)) {
    throw "Installed workstation executable is missing: $appExecutable"
}
$expectedTitle = [string]::Concat(
    [char]0x533B, [char]0x5B66, " AI ", [char]0x80A0, [char]0x9053,
    [char]0x5DE5, [char]0x4F5C, [char]0x7AD9
)

$existingApp = @(Get-Process -Name "medical-ai-workstation" -ErrorAction SilentlyContinue)
$existingBackend = @(Get-Process -Name "medical-ai-local-backend" -ErrorAction SilentlyContinue)
if ($existingApp.Count -gt 0 -or $existingBackend.Count -gt 0) {
    throw "Close existing workstation acceptance processes before running this test."
}

$terminalBefore = @(
    Get-Process -Name "WindowsTerminal" -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Id
)
$app = $null
$backend = $null
try {
    $app = Start-Process -FilePath $appExecutable -PassThru
    $deadline = [DateTimeOffset]::Now.AddSeconds(30)
    do {
        Start-Sleep -Milliseconds 250
        $app.Refresh()
        $backend = @(Get-Process -Name "medical-ai-local-backend" -ErrorAction SilentlyContinue)
    } while (
        -not $app.HasExited -and
        ($app.MainWindowHandle -eq 0 -or $backend.Count -ne 1) -and
        [DateTimeOffset]::Now -lt $deadline
    )

    if ($app.HasExited) { throw "Installed workstation exited during startup." }
    if ($app.MainWindowHandle -eq 0 -or $app.MainWindowTitle -ne $expectedTitle) {
        throw "Installed workstation did not expose the expected desktop window."
    }
    if (-not $app.Responding) { throw "Installed workstation window is not responding." }
    if ($backend.Count -ne 1) { throw "Installed workstation did not start exactly one local backend." }
    if ($backend[0].MainWindowHandle -ne 0 -or -not [string]::IsNullOrEmpty($backend[0].MainWindowTitle)) {
        throw "Local backend exposed a visible console window."
    }

    $terminalAfter = @(
        Get-Process -Name "WindowsTerminal" -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty Id
    )
    $newTerminal = @($terminalAfter | Where-Object { $terminalBefore -notcontains $_ })
    if ($newTerminal.Count -ne 0) {
        throw "Workstation startup created a Windows Terminal process: $($newTerminal -join ',')"
    }

    $installerHash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash
    $lines = @(
        "CHECK_ID=installed_no_console_startup",
        "STATUS=PASSED",
        "INSTALLER_SHA256=$installerHash",
        "APP_PID=$($app.Id)",
        "APP_WINDOW_TITLE=$($app.MainWindowTitle)",
        "APP_WINDOW_HANDLE=$($app.MainWindowHandle)",
        "BACKEND_PID=$($backend[0].Id)",
        "BACKEND_WINDOW_HANDLE=$($backend[0].MainWindowHandle)",
        "NEW_WINDOWS_TERMINAL_COUNT=0",
        "COMMAND_EXIT_CODE=0",
        "OBSERVED_AT=$([DateTimeOffset]::Now.ToString('o'))"
    )
    $evidenceFullPath = [IO.Path]::GetFullPath($EvidencePath)
    New-Item -ItemType Directory -Path (Split-Path -Parent $evidenceFullPath) -Force | Out-Null
    [IO.File]::WriteAllLines($evidenceFullPath, $lines, (New-Object Text.UTF8Encoding($true)))
    Write-Host "Installed workstation startup passed without a console window." -ForegroundColor Green
} finally {
    if ($null -ne $app -and -not $app.HasExited) {
        Stop-Process -Id $app.Id -Force -ErrorAction SilentlyContinue
    }
    if ($null -ne $backend) {
        foreach ($process in @($backend)) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
