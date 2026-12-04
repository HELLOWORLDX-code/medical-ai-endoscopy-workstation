[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [switch]$RequireGeneratedNsis
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }

$configPath = Join-Path $DesktopRoot "src-tauri\tauri.conf.json"
$hookPath = Join-Path $DesktopRoot "src-tauri\windows\installer-hooks.nsh"
$mainPath = Join-Path $DesktopRoot "src-tauri\src\main.rs"
foreach ($path in @($configPath, $hookPath, $mainPath)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Windows installer contract file is missing: $path"
    }
}

$config = Get-Content -LiteralPath $configPath -Encoding UTF8 -Raw | ConvertFrom-Json
if ($config.productName -ne "医学AI肠道工作站") { throw "The Windows product name is not the approved Chinese name." }
$window = @($config.app.windows)[0]
if ([int]$window.minWidth -gt 640 -or [int]$window.minHeight -gt 360) {
    throw "The desktop minimum window size exceeds the verified 1366x768 at Windows 200% logical viewport."
}
if ($config.bundle.publisher -ne "新疆消化内镜AI工作站项目组") { throw "The Windows publisher is missing or unexpected." }
foreach ($target in @("msi", "nsis")) {
    if ($config.bundle.targets -notcontains $target) { throw "Required Windows bundle target is missing: $target" }
}
if ($config.bundle.windows.webviewInstallMode.type -ne "offlineInstaller") {
    throw "The release installer must carry the offline WebView2 installer."
}
$nsis = $config.bundle.windows.nsis
if ($nsis.installMode -ne "currentUser") { throw "NSIS must remain a no-admin current-user installation." }
if (@($nsis.languages).Count -ne 1 -or $nsis.languages[0] -ne "SimpChinese") {
    throw "NSIS must expose one Simplified Chinese installer language."
}
if ($nsis.displayLanguageSelector -ne $false) { throw "The one-language installer must not show a redundant language selector." }
if ($nsis.startMenuFolder -ne "医学AI肠道工作站") { throw "The approved Start menu folder is missing." }
if ($nsis.installerIcon -ne "icons/icon.ico" -or $nsis.uninstallerIcon -ne "icons/icon.ico") {
    throw "NSIS installer and uninstaller must use the same reviewed icon as the desktop application."
}
if ($nsis.installerHooks -ne "./windows/installer-hooks.nsh") { throw "The audited NSIS hook is not configured." }
if ($config.bundle.windows.wix.language -ne "zh-CN") { throw "The MSI language must be Simplified Chinese." }

$hook = Get-Content -LiteralPath $hookPath -Encoding UTF8 -Raw
$managedBackendCleanups = @(
    'RMDir /r "$INSTDIR\medical-ai-local-backend"',
    'RMDir /r "$INSTDIR\resources\backend"'
)
foreach ($needle in @(
    "NSIS_HOOK_PREINSTALL",
    'IfFileExists "$INSTDIR\medical-ai-workstation.exe"',
    "NSIS_HOOK_POSTINSTALL",
    "Call CreateOrUpdateDesktopShortcut"
)) {
    if (-not $hook.Contains($needle)) { throw "Automatic desktop shortcut hook is incomplete: $needle" }
}
$hookWithoutApprovedCleanup = $hook
foreach ($managedBackendCleanup in $managedBackendCleanups) {
    $cleanupCount = ([regex]::Matches($hook, [regex]::Escape($managedBackendCleanup))).Count
    if ($cleanupCount -ne 1) { throw "The installer must contain each audited managed-backend cleanup exactly once: $managedBackendCleanup" }
    $hookWithoutApprovedCleanup = $hookWithoutApprovedCleanup.Replace($managedBackendCleanup, "")
}
foreach ($forbidden in @("RMDir /r", "DeleteRegKey", "taskkill", "nsExec", "ExecWait", "PowerShell")) {
    if ($hookWithoutApprovedCleanup.Contains($forbidden)) { throw "The installer hook contains an unaudited destructive or executable action: $forbidden" }
}

$main = Get-Content -LiteralPath $mainPath -Encoding UTF8 -Raw
foreach ($needle in @(".app_data_dir()", 'app_data_directory.join("exam_context.sqlite3")', 'app_data_directory.join("logs")')) {
    if (-not $main.Contains($needle)) { throw "Installed-data location contract is missing: $needle" }
}

if ($RequireGeneratedNsis) {
    $releaseRoot = Join-Path $DesktopRoot "src-tauri\target\release"
    $generated = @(Get-ChildItem -LiteralPath $releaseRoot -Filter "installer.nsi" -File -Recurse -ErrorAction SilentlyContinue)
    if ($generated.Count -eq 0) {
        $archivedNsis = Join-Path $DesktopRoot "acceptance\generated-installer.nsi"
        if (Test-Path -LiteralPath $archivedNsis -PathType Leaf) {
            $generated = @((Get-Item -LiteralPath $archivedNsis))
        }
    }
    if ($generated.Count -ne 1) {
        throw "Expected exactly one generated or archived Tauri NSIS script; found $($generated.Count)."
    }
    $generatedSource = Get-Content -LiteralPath $generated[0].FullName -Encoding UTF8 -Raw
    $activeSource = (($generatedSource -split "`r?`n") | Where-Object { -not $_.TrimStart().StartsWith(";") }) -join "`n"
    foreach ($needle in @(
        "MUI_PAGE_DIRECTORY",
        "Function CreateOrUpdateDesktopShortcut",
        'CreateShortcut "$DESKTOP\${PRODUCTNAME}.lnk"',
        'Call CreateOrUpdateDesktopShortcut',
        "DeleteAppDataCheckbox",
        '!define INSTALLWEBVIEW2MODE "offlineInstaller"',
        'File "/oname=$TEMP\MicrosoftEdgeWebView2RuntimeInstaller.exe"',
        'RmDir /r "$APPDATA\${BUNDLEID}"',
        'RmDir /r "$LOCALAPPDATA\${BUNDLEID}"'
    )) {
        if (-not $activeSource.Contains($needle)) {
            throw "Generated NSIS template lost a required installation or data-choice capability: $needle"
        }
    }
    $desktopFunction = [regex]::Match($activeSource, '(?ms)^Function CreateOrUpdateDesktopShortcut\s*$.*?^FunctionEnd\s*$')
    if (-not $desktopFunction.Success -or -not $desktopFunction.Value.Contains('CreateShortcut "$DESKTOP\${PRODUCTNAME}.lnk"')) {
        throw "Desktop shortcut creation is not present in the generated callable function."
    }
    $uninstallSection = [regex]::Match($activeSource, '(?ms)^Section Uninstall\s*$.*?^SectionEnd\s*$')
    foreach ($needle in @('DeleteAppDataCheckboxState = 1', 'RmDir /r "$APPDATA\${BUNDLEID}"', 'RmDir /r "$LOCALAPPDATA\${BUNDLEID}"')) {
        if (-not $uninstallSection.Success -or -not $uninstallSection.Value.Contains($needle)) { throw "Generated uninstall section is missing guarded app-data behavior: $needle" }
    }
}

Write-Host "Windows installer source contract passed. Runtime installation still requires clean-Windows evidence." -ForegroundColor Green
