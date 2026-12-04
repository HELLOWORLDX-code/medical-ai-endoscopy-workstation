[CmdletBinding()]
param(
    [switch]$RequireProtectedHost
)

$ErrorActionPreference = "Stop"
$knownContaminant = "C:\ProgramData\Synaptics\Synaptics.exe"

if (-not [Environment]::Is64BitOperatingSystem) { throw "The Windows release builder must be 64-bit." }
if (Test-Path -LiteralPath $knownContaminant -PathType Leaf) { throw "Known build contaminant is present: $knownContaminant" }
if (Get-Process -Name "Synaptics" -ErrorAction SilentlyContinue) { throw "Known build contaminant process is running: Synaptics.exe" }

if ($RequireProtectedHost) {
    $products = @(Get-CimInstance -Namespace "root\SecurityCenter2" -ClassName "AntiVirusProduct" -ErrorAction Stop)
    $enabledProducts = @($products | Where-Object {
        $realTimeState = (([int]$_.productState) -shr 8) -band 0xFF
        $realTimeState -eq 0x10
    })
    if ($enabledProducts.Count -eq 0) { throw "No real-time antivirus product is enabled in Windows Security Center." }

    $profiles = @(Get-NetFirewallProfile -ErrorAction Stop)
    foreach ($requiredName in @("Domain", "Private", "Public")) {
        $profile = @($profiles | Where-Object { $_.Name -eq $requiredName })
        if ($profile.Count -ne 1 -or -not [bool]$profile[0].Enabled) { throw "Windows Firewall profile is not enabled: $requiredName" }
    }
    Write-Host ("Protected host verified. Active antivirus: {0}" -f (($enabledProducts.displayName | Sort-Object -Unique) -join ", ")) -ForegroundColor Green
}

Write-Host "Build environment integrity check passed." -ForegroundColor Green
