[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$fixtureRoot = Join-Path ([IO.Path]::GetTempPath()) ("workstation-release-contract-" + [Guid]::NewGuid().ToString("N"))
$workspace = Join-Path $fixtureRoot "workspace"
$delivery = Join-Path $workspace "workstation-desktop\release\windows-installer"
$verifier = Join-Path $PSScriptRoot "verify_unique_release_candidate.ps1"

function New-FixtureFile([string]$RelativePath, [string]$Content) {
    $path = Join-Path $workspace $RelativePath
    New-Item -ItemType Directory -Path (Split-Path -Parent $path) -Force | Out-Null
    Set-Content -LiteralPath $path -Value $Content -Encoding UTF8
    return $path
}

function File-Record([string]$Path) {
    return [ordered]@{
        path = $Path.Substring($workspace.Length).TrimStart('\').Replace('\', '/')
        sha256 = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
        bytes = (Get-Item -LiteralPath $Path -Force).Length
    }
}

function Tree-Record([string]$Path) {
    $files = @(Get-ChildItem -LiteralPath $Path -File -Recurse -Force |
        Where-Object { $_.Extension -ne '.pyc' -and $_.FullName -notmatch '[\\/](?:__pycache__|\.pytest_cache)[\\/]' } |
        Sort-Object FullName)
    $records = @($files | ForEach-Object { File-Record $_.FullName })
    $canonical = ($records | ForEach-Object { "{0}|{1}|{2}" -f $_.path, $_.sha256, $_.bytes }) -join "`n"
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $treeHash = ([BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($canonical)))).Replace('-', '') }
    finally { $hasher.Dispose() }
    return [ordered]@{
        path = $Path.Substring($workspace.Length).TrimStart('\').Replace('\', '/')
        file_count = $files.Count
        tree_sha256 = $treeHash
        files = $records
    }
}

function Preserved-Record([string]$SourcePath, [string]$PackagedPath) {
    $source = File-Record $SourcePath
    $packaged = File-Record $PackagedPath
    return [ordered]@{
        path = $packaged.path
        sha256 = $packaged.sha256
        bytes = $packaged.bytes
        source_path = $source.path
        source_sha256 = $source.sha256
        source_bytes = $source.bytes
    }
}

function Invoke-ExpectedFailure([scriptblock]$Action, [string]$Label) {
    $failed = $false
    try { & $Action } catch { $failed = $true; Write-Host "PASS: $Label ($($_.Exception.Message))" -ForegroundColor Green }
    if (-not $failed) { throw "Expected verifier rejection did not occur: $Label" }
}

try {
    New-Item -ItemType Directory -Path $workspace, $delivery -Force | Out-Null
    $frontend = New-FixtureFile "workstation-desktop\src\App.tsx" "fixture frontend"
    $desktopExe = New-FixtureFile "workstation-desktop\src-tauri\target\release\workstation.exe" "desktop binary"
    $nsis = New-FixtureFile "workstation-desktop\src-tauri\target\release\bundle\nsis\workstation-setup.exe" "approved NSIS package"
    $msi = New-FixtureFile "workstation-desktop\src-tauri\target\release\bundle\msi\workstation.msi" "approved MSI package"
    $backendRoot = Join-Path $workspace "workstation-desktop\src-tauri\resources\backend\medical-ai-local-backend"
    $backend = New-FixtureFile "workstation-desktop\src-tauri\resources\backend\medical-ai-local-backend\medical-ai-local-backend.exe" "embedded backend"
    $legacyWorkspaceInstaller = New-FixtureFile "legacy-output\obsolete-installer.exe" "unrelated workspace installer"

    $primary = New-FixtureFile "EndoscopyAI_Software\models\primary.pt" "primary model"
    $polyp = New-FixtureFile "EndoscopyAI_Software\models\polyp.pt" "polyp model"
    $obstruction = New-FixtureFile "EndoscopyAI_Software\models\obstruction.pt" "obstruction model"
    $medicalRules = New-FixtureFile "EndoscopyAI_Software\configs\medical_rules.json" '{"rule":2}'
    $endoscopyRules = New-FixtureFile "rules\endoscopy_rules.json" '{"rule":1}'
    $thresholds = New-FixtureFile "EndoscopyAI_Software\configs\threshold_config.json" '{"threshold":0.5}'
    $v24 = New-FixtureFile "EndoscopyAI_Software\scripts\v24.py" "runtime"
    $ocr = New-FixtureFile "EndoscopyAI_Software\ocr_models\ocr_model_manifest.json" '{"models":{}}'

    $packagedPrimary = New-FixtureFile "workstation-desktop\src-tauri\resources\backend\medical-ai-local-backend\_internal\EndoscopyAI_Software\models\primary.pt" "primary model"
    $packagedPolyp = New-FixtureFile "workstation-desktop\src-tauri\resources\backend\medical-ai-local-backend\_internal\EndoscopyAI_Software\models\polyp.pt" "polyp model"
    $packagedObstruction = New-FixtureFile "workstation-desktop\src-tauri\resources\backend\medical-ai-local-backend\_internal\EndoscopyAI_Software\models\obstruction.pt" "obstruction model"
    $packagedMedicalRules = New-FixtureFile "workstation-desktop\src-tauri\resources\backend\medical-ai-local-backend\_internal\EndoscopyAI_Software\configs\medical_rules.json" '{"rule":2}'
    $packagedEndoscopyRules = New-FixtureFile "workstation-desktop\src-tauri\resources\backend\medical-ai-local-backend\_internal\rules\endoscopy_rules.json" '{"rule":1}'
    $packagedThresholds = New-FixtureFile "workstation-desktop\src-tauri\resources\backend\medical-ai-local-backend\_internal\EndoscopyAI_Software\configs\threshold_config.json" '{"threshold":0.5}'
    $packagedV24 = New-FixtureFile "workstation-desktop\src-tauri\resources\backend\medical-ai-local-backend\_internal\EndoscopyAI_Software\scripts\v24.py" "runtime"
    $packagedOcr = New-FixtureFile "workstation-desktop\src-tauri\resources\backend\medical-ai-local-backend\_internal\EndoscopyAI_Software\ocr_models\ocr_model_manifest.json" '{"models":{}}'

    $nsisRecord = File-Record $nsis
    $manifest = [ordered]@{
        schema_version = 2
        release_channel = 'internal'
        version = "1.2.3"
        build_id = "1.2.3-$($nsisRecord.sha256.Substring(0, 12).ToLowerInvariant())"
        release_bindings = [ordered]@{
            frontend_source = Tree-Record (Split-Path -Parent $frontend)
            artifacts = [ordered]@{ desktop_executable = File-Record $desktopExe; nsis_installer = $nsisRecord; msi_installer = File-Record $msi; embedded_backend = File-Record $backend }
            models = [ordered]@{ primary = File-Record $primary; polyp_specialist = File-Record $polyp; obstruction = File-Record $obstruction }
            rules_and_thresholds = [ordered]@{ clinical_rules = File-Record $endoscopyRules; medical_rules = File-Record $medicalRules; threshold_config = File-Record $thresholds }
        }
        root_delivery = [ordered]@{ file_name = "workstation-setup.exe"; sha256 = $nsisRecord.sha256; bytes = $nsisRecord.bytes; source_path = $nsisRecord.path }
        source = [ordered]@{
            backend_tree = Tree-Record $backendRoot
            backend_executable = File-Record $backend
            primary_model = File-Record $primary
            polyp_specialist_model = File-Record $polyp
            obstruction_model = File-Record $obstruction
            legacy_medical_rules = File-Record $medicalRules
            clinical_rules = File-Record $endoscopyRules
            legacy_threshold_config = File-Record $thresholds
            v24_runtime = File-Record $v24
            ocr_manifest = File-Record $ocr
        }
        packaged_preserved_resources = [ordered]@{
            primary_model = Preserved-Record $primary $packagedPrimary
            polyp_specialist_model = Preserved-Record $polyp $packagedPolyp
            obstruction_model = Preserved-Record $obstruction $packagedObstruction
            medical_rules = Preserved-Record $medicalRules $packagedMedicalRules
            endoscopy_rules = Preserved-Record $endoscopyRules $packagedEndoscopyRules
            threshold_config = Preserved-Record $thresholds $packagedThresholds
            v24_runtime = Preserved-Record $v24 $packagedV24
            ocr_manifest = Preserved-Record $ocr $packagedOcr
        }
    }
    $manifestPath = Join-Path $workspace "workstation-desktop\acceptance\release-candidate.json"
    New-Item -ItemType Directory -Path (Split-Path -Parent $manifestPath) -Force | Out-Null
    $manifest | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $manifestPath -Encoding UTF8
    $designatedPackage = Join-Path $delivery "workstation-setup.exe"
    Copy-Item -LiteralPath $nsis -Destination $designatedPackage

    & $verifier -ManifestPath $manifestPath -WorkspaceRoot $workspace
    Write-Host "PASS: official manifest uses the dedicated delivery by default and ignores unrelated workspace installers." -ForegroundColor Green
    Invoke-ExpectedFailure { & $verifier -ManifestPath $manifestPath -WorkspaceRoot $workspace -DeliveryRoot $workspace } "official manifest rejects WorkspaceRoot as DeliveryRoot"

    $externalManifest = Join-Path $fixtureRoot "external-release-candidate.json"
    Copy-Item -LiteralPath $manifestPath -Destination $externalManifest
    Invoke-ExpectedFailure { & $verifier -ManifestPath $externalManifest -WorkspaceRoot $workspace -DeliveryRoot $delivery } "external manifest rejected without explicit test mode"
    & $verifier -ManifestPath $externalManifest -WorkspaceRoot $workspace -DeliveryRoot $delivery -AllowExternalManifestForTesting
    Write-Host "PASS: internal external manifest accepted only in explicit test mode." -ForegroundColor Green
    $externalObject = Get-Content -LiteralPath $externalManifest -Encoding UTF8 -Raw | ConvertFrom-Json
    $externalObject.release_channel = 'production'
    $externalObject | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $externalManifest -Encoding UTF8
    Invoke-ExpectedFailure { & $verifier -ManifestPath $externalManifest -WorkspaceRoot $workspace -DeliveryRoot $delivery -AllowExternalManifestForTesting } "production external manifest rejected even in test mode"

    $incompleteTree = Get-Content -LiteralPath $manifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
    $incompleteTree.source.backend_tree.files = @($incompleteTree.source.backend_tree.files | Select-Object -Skip 1)
    $incompleteTree | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $externalManifest -Encoding UTF8
    Invoke-ExpectedFailure { & $verifier -ManifestPath $externalManifest -WorkspaceRoot $workspace -DeliveryRoot $delivery -AllowExternalManifestForTesting } "incomplete backend_tree file list rejected"

    $incompletePreserved = Get-Content -LiteralPath $manifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
    $incompletePreserved.packaged_preserved_resources.PSObject.Properties.Remove('threshold_config')
    $incompletePreserved | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $externalManifest -Encoding UTF8
    Invoke-ExpectedFailure { & $verifier -ManifestPath $externalManifest -WorkspaceRoot $workspace -DeliveryRoot $delivery -AllowExternalManifestForTesting } "incomplete packaged_preserved_resources rejected"

    Set-Content -LiteralPath $designatedPackage -Value "stale content" -Encoding UTF8
    Invoke-ExpectedFailure { & $verifier -ManifestPath $manifestPath -WorkspaceRoot $workspace -DeliveryRoot $delivery } "designated package with the wrong content identity rejected"
    Copy-Item -LiteralPath $nsis -Destination $designatedPackage -Force
    [IO.File]::SetLastWriteTimeUtc($designatedPackage, [DateTime]::SpecifyKind([DateTime]'2001-01-01', [DateTimeKind]::Utc))
    & $verifier -ManifestPath $manifestPath -WorkspaceRoot $workspace -DeliveryRoot $delivery
    Write-Host "PASS: matching package accepted without using its timestamp." -ForegroundColor Green

    $nested = Join-Path $delivery "archive\duplicate.msi"
    New-Item -ItemType Directory -Path (Split-Path -Parent $nested) -Force | Out-Null
    Copy-Item -LiteralPath $msi -Destination $nested
    Invoke-ExpectedFailure { & $verifier -ManifestPath $manifestPath -WorkspaceRoot $workspace -DeliveryRoot $delivery } "nested duplicate installer rejected recursively"
    Remove-Item -LiteralPath (Split-Path -Parent $nested) -Recurse -Force

    Set-Content -LiteralPath $packagedThresholds -Value '{"threshold":0.9}' -Encoding UTF8
    Invoke-ExpectedFailure { & $verifier -ManifestPath $manifestPath -WorkspaceRoot $workspace -DeliveryRoot $delivery } "embedded threshold mismatch rejected"
    Copy-Item -LiteralPath $thresholds -Destination $packagedThresholds -Force

    $manifestLink = Join-Path $fixtureRoot "manifest-link.json"
    try {
        New-Item -ItemType SymbolicLink -Path $manifestLink -Target $manifestPath -ErrorAction Stop | Out-Null
        Invoke-ExpectedFailure { & $verifier -ManifestPath $manifestLink -WorkspaceRoot $workspace -DeliveryRoot $delivery -AllowExternalManifestForTesting } "manifest file symbolic link rejected"
        Remove-Item -LiteralPath $manifestLink -Force
    } catch {
        if (Test-Path -LiteralPath $manifestLink) { Remove-Item -LiteralPath $manifestLink -Force -ErrorAction SilentlyContinue }
        Write-Host "SKIP: manifest file symbolic-link fixture could not be created: $($_.Exception.Message)" -ForegroundColor Yellow
    }

    $treeLink = Join-Path $backendRoot "_internal\EndoscopyAI_Software\configs\linked-threshold.json"
    try {
        New-Item -ItemType SymbolicLink -Path $treeLink -Target $thresholds -ErrorAction Stop | Out-Null
        Invoke-ExpectedFailure { & $verifier -ManifestPath $manifestPath -WorkspaceRoot $workspace -DeliveryRoot $delivery } "backend tree file symbolic link rejected"
        Remove-Item -LiteralPath $treeLink -Force
    } catch {
        if (Test-Path -LiteralPath $treeLink) { Remove-Item -LiteralPath $treeLink -Force -ErrorAction SilentlyContinue }
        Write-Host "SKIP: backend-tree file symbolic-link fixture could not be created: $($_.Exception.Message)" -ForegroundColor Yellow
    }

    $junctionTarget = Join-Path $fixtureRoot "junction-target"
    $junction = Join-Path $backendRoot "linked-directory"
    New-Item -ItemType Directory -Path $junctionTarget -Force | Out-Null
    try {
        New-Item -ItemType Junction -Path $junction -Target $junctionTarget -ErrorAction Stop | Out-Null
        Invoke-ExpectedFailure { & $verifier -ManifestPath $manifestPath -WorkspaceRoot $workspace -DeliveryRoot $delivery } "backend tree directory junction rejected"
        Remove-Item -LiteralPath $junction -Force
    } catch {
        if (Test-Path -LiteralPath $junction) { Remove-Item -LiteralPath $junction -Force -ErrorAction SilentlyContinue }
        Write-Host "SKIP: backend-tree directory-junction fixture could not be created: $($_.Exception.Message)" -ForegroundColor Yellow
    }
}
finally {
    $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    $resolvedFixture = [IO.Path]::GetFullPath($fixtureRoot)
    if ($resolvedFixture.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase) -and (Split-Path -Leaf $resolvedFixture) -like 'workstation-release-contract-*') {
        Remove-Item -LiteralPath $resolvedFixture -Recurse -Force -ErrorAction SilentlyContinue
    }
}
