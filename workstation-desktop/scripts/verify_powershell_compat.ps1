[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$scriptRoot = $PSScriptRoot
$targets = Get-ChildItem -LiteralPath $scriptRoot -Filter "*.ps1" -File |
    Select-Object -ExpandProperty Name |
    Sort-Object

$failed = $false
foreach ($name in $targets) {
    $path = Join-Path $scriptRoot $name
    $tokens = $null
    $errors = $null
    [System.Management.Automation.Language.Parser]::ParseFile(
        $path,
        [ref]$tokens,
        [ref]$errors
    ) | Out-Null
    if ($errors.Count -gt 0) {
        $failed = $true
        Write-Host "FAIL $name" -ForegroundColor Red
        foreach ($parseError in $errors) {
            Write-Host $parseError.Message -ForegroundColor Red
        }
    }
    else {
        Write-Host "PASS $name" -ForegroundColor Green
    }
}

if ($failed) {
    throw "PowerShell source compatibility check failed."
}
