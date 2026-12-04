[CmdletBinding()]
param([string]$OutputFile = "")

$ErrorActionPreference = "Stop"
$DesktopRoot = Split-Path -Parent $PSScriptRoot
if (-not $OutputFile) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $OutputFile = Join-Path $DesktopRoot "acceptance\preflight\host-preflight--$stamp.json"
}
$OutputFile = [IO.Path]::GetFullPath($OutputFile)
if (Test-Path -LiteralPath $OutputFile) { throw "Refusing to overwrite an existing host preflight: $OutputFile" }

function Try-Value([scriptblock]$Action) {
    try { return & $Action } catch { return [ordered]@{ unavailable = $true; reason = $_.Exception.Message } }
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$os = Try-Value { Get-CimInstance Win32_OperatingSystem | Select-Object Caption,Version,BuildNumber,OSArchitecture,InstallDate,LastBootUpTime }
$computer = Try-Value { Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer,Model,HypervisorPresent }
$firewall = Try-Value { @(Get-NetFirewallProfile | Select-Object Name,Enabled,DefaultInboundAction,DefaultOutboundAction) }
$windowsKey = Get-ItemProperty -LiteralPath "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion"
$installDate = if ($windowsKey.InstallDate) { [DateTimeOffset]::FromUnixTimeSeconds([int64]$windowsKey.InstallDate).ToString("o") } else { "" }
$osFallback = [ordered]@{
    product_name = [string]$windowsKey.ProductName
    display_version = [string]$windowsKey.DisplayVersion
    current_build = [string]$windowsKey.CurrentBuild
    ubr = [string]$windowsKey.UBR
    architecture = [string]$env:PROCESSOR_ARCHITECTURE
    install_date = $installDate
    environment_version = [Environment]::OSVersion.VersionString
}
$biosKey = Get-ItemProperty -LiteralPath "HKLM:\HARDWARE\DESCRIPTION\System\BIOS" -ErrorAction SilentlyContinue
$computerFallback = [ordered]@{ manufacturer = [string]$biosKey.SystemManufacturer; model = [string]$biosKey.SystemProductName }
$firewallFallback = Try-Value { @(& "$env:WINDIR\System32\netsh.exe" advfirewall show allprofiles) }
$features = [ordered]@{}
foreach ($name in @("Containers-DisposableClientVM", "Microsoft-Hyper-V-All", "VirtualMachinePlatform")) {
    $features[$name] = Try-Value { Get-WindowsOptionalFeature -Online -FeatureName $name | Select-Object FeatureName,State }
}
$webView = Try-Value {
    $keys = @(
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F1E7E44B-0D99-4F79-8B45-11E8D6C1D770}",
        "HKCU:\Software\Microsoft\EdgeUpdate\Clients\{F1E7E44B-0D99-4F79-8B45-11E8D6C1D770}"
    )
    @($keys | Where-Object { Test-Path -LiteralPath $_ } | ForEach-Object { $item = Get-ItemProperty -LiteralPath $_; [ordered]@{ registry_path = $_; version = [string]$item.pv } })
}
$runtimes = [ordered]@{}
foreach ($name in @("python", "node", "npm", "cargo", "rustc")) {
    $command = Get-Command $name -ErrorAction SilentlyContinue
    $runtimes[$name] = if ($command) { [ordered]@{ present = $true; path = [string]$command.Source } } else { [ordered]@{ present = $false; path = "" } }
}

$record = [ordered]@{
    schema_version = 1
    purpose = "read-only clean Windows acceptance preflight; this record is not acceptance evidence"
    collected_at = [DateTimeOffset]::Now.ToString("o")
    machine = [string]$env:COMPUTERNAME
    current_user = [string]$identity.Name
    elevated_administrator = $isAdmin
    operating_system = $os
    operating_system_fallback = $osFallback
    computer = $computer
    computer_fallback = $computerFallback
    optional_features = $features
    firewall_profiles = $firewall
    firewall_read_only_fallback = $firewallFallback
    webview2_runtime = $webView
    development_runtimes = $runtimes
    safety = [ordered]@{ changed_firewall = $false; changed_security_software = $false; installed_or_removed_software = $false; collected_patient_data = $false }
}
$parent = Split-Path -Parent $OutputFile
if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent | Out-Null }
$record | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $OutputFile -Encoding UTF8
Write-Host "Read-only host preflight written: $OutputFile" -ForegroundColor Green
Write-Host "This file does not prove that the machine is clean or that release acceptance passed." -ForegroundColor Yellow
