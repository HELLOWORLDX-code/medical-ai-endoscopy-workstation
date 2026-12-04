[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$OutputFile = "",
    [ValidateSet("internal", "production")][string]$ReleaseChannel = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$ReleaseChannel = if ($ReleaseChannel) { $ReleaseChannel } elseif ($env:WORKSTATION_RELEASE_CHANNEL) { [string]$env:WORKSTATION_RELEASE_CHANNEL } else { "internal" }
if ($ReleaseChannel -notin @("internal", "production")) { throw "ReleaseChannel must be internal or production." }
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
if (-not $OutputFile) { $OutputFile = Join-Path $DesktopRoot "acceptance\release-candidate.json" }
$bundleRoot = Join-Path $DesktopRoot "src-tauri\target\release\bundle"
$releaseRoot = Join-Path $DesktopRoot "src-tauri\target\release"

& (Join-Path $PSScriptRoot "verify_dependency_lock_approval.ps1") -DesktopRoot $DesktopRoot
if ($LASTEXITCODE -ne 0) { throw "Dependency lock approval failed before manifest creation." }
& (Join-Path $PSScriptRoot "verify_windows_installer_contract.ps1") -DesktopRoot $DesktopRoot -RequireGeneratedNsis
if ($LASTEXITCODE -ne 0) { throw "Generated installer contract failed before manifest creation." }

function One-File([string]$Root, [string]$Filter, [string]$Label) {
    $items = @(Get-ChildItem -LiteralPath $Root -Filter $Filter -File -Recurse -ErrorAction SilentlyContinue)
    if ($items.Count -ne 1) { throw "Expected exactly one $Label under $Root; found $($items.Count)." }
    return $items[0]
}

function Assert-NoReparsePath([string]$Path, [string]$Root, [string]$Label, [switch]$Recurse) {
    $rootPath = [IO.Path]::GetFullPath($Root).TrimEnd('\')
    $resolved = [IO.Path]::GetFullPath($Path)
    if ($resolved -ne $rootPath -and -not $resolved.StartsWith($rootPath + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "$Label escaped its approved root: $resolved"
    }
    $current = $rootPath
    foreach ($segment in ($resolved.Substring($rootPath.Length).TrimStart('\') -split '[\\/]')) {
        if ([string]::IsNullOrWhiteSpace($segment)) { continue }
        $current = Join-Path $current $segment
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "$Label must not use a reparse point: $current" }
        }
    }
    $rootItem = Get-Item -LiteralPath $rootPath -Force
    if (($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "$Label root must not be a reparse point: $rootPath" }
    if ($Recurse) {
        foreach ($entry in @(Get-ChildItem -LiteralPath $resolved -Force -Recurse)) {
            if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "$Label tree contains a reparse point: $($entry.FullName)" }
        }
    }
}

function File-Record([string]$Path, [string]$Root) {
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    Assert-NoReparsePath $resolved $Root "Release candidate file" 
    $hash = $null
    for ($attempt = 1; $attempt -le 10; $attempt += 1) {
        try {
            $hash = (Get-FileHash -LiteralPath $resolved -Algorithm SHA256 -ErrorAction Stop).Hash
            break
        } catch [System.IO.IOException] {
            if ($attempt -eq 10) { throw }
            Start-Sleep -Seconds 2
        }
    }
    return [ordered]@{
        path = $resolved.Substring($Root.Length).TrimStart('\').Replace('\', '/')
        sha256 = $hash
        bytes = (Get-Item -LiteralPath $resolved).Length
    }
}

function Directory-Record([string]$Path, [string]$Root) {
    $resolvedRoot = (Resolve-Path -LiteralPath $Path).Path
    Assert-NoReparsePath $resolvedRoot $Root "Release candidate directory" -Recurse
    $files = @(Get-ChildItem -LiteralPath $resolvedRoot -File -Recurse -Force |
        Where-Object { $_.Extension -ne ".pyc" -and $_.FullName -notmatch '[\\/](?:__pycache__|\.pytest_cache)[\\/]' } |
        Sort-Object FullName)
    if ($files.Count -eq 0) { throw "Release candidate directory is empty: $resolvedRoot" }
    $records = @()
    foreach ($file in $files) { $records += ,(File-Record $file.FullName $Root) }
    $canonical = ($records | ForEach-Object { "{0}|{1}|{2}" -f $_.path, $_.sha256, $_.bytes }) -join "`n"
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $treeHash = ([BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($canonical)))).Replace("-", "") }
    finally { $hasher.Dispose() }
    return [ordered]@{ path = $resolvedRoot.Substring($Root.Length).TrimStart('\').Replace('\', '/'); file_count = $files.Count; tree_sha256 = $treeHash; files = $records }
}

function Msi-Property([string]$Path, [string]$Name) {
    $installer = New-Object -ComObject WindowsInstaller.Installer
    $database = $installer.OpenDatabase($Path, 0)
    $view = $database.OpenView("SELECT `Value` FROM `Property` WHERE `Property`='$Name'")
    $view.Execute()
    $record = $view.Fetch()
    if ($null -eq $record) { return "" }
    return [string]$record.StringData(1)
}

$configPath = Join-Path $DesktopRoot "src-tauri\tauri.conf.json"
$config = Get-Content -LiteralPath $configPath -Encoding UTF8 -Raw | ConvertFrom-Json
$nsis = One-File (Join-Path $bundleRoot "nsis") "*.exe" "NSIS installer"
$msi = One-File (Join-Path $bundleRoot "msi") "*.msi" "MSI installer"
$desktopExecutables = @(Get-ChildItem -LiteralPath $releaseRoot -Filter "*.exe" -File -ErrorAction SilentlyContinue)
if ($desktopExecutables.Count -ne 1) { throw "Expected exactly one desktop executable directly under $releaseRoot; found $($desktopExecutables.Count)." }
$desktopExecutable = $desktopExecutables[0]
& (Join-Path $PSScriptRoot "verify_installer_binary_identity.ps1") -InstallerPath $nsis.FullName -DesktopRoot $DesktopRoot
if ($LASTEXITCODE -ne 0) { throw "NSIS binary identity verification failed." }
$nsisVersion = $nsis.VersionInfo
if ([string]$nsisVersion.ProductName -ne [string]$config.productName) { throw "NSIS ProductName does not match the reviewed Tauri configuration." }
if ([string]$nsisVersion.FileDescription -ne [string]$config.productName) { throw "NSIS FileDescription does not match the reviewed Tauri configuration." }
if (-not ([string]$nsisVersion.ProductVersion).StartsWith([string]$config.version, [StringComparison]::Ordinal)) { throw "NSIS ProductVersion does not match the reviewed Tauri configuration." }
$generatedNsisItems = @(Get-ChildItem -LiteralPath $releaseRoot -Filter "installer.nsi" -File -Recurse -ErrorAction SilentlyContinue)
if ($generatedNsisItems.Count -eq 1) {
    $generatedNsis = $generatedNsisItems[0]
} elseif ($generatedNsisItems.Count -eq 0) {
    $generatedNsisPath = Join-Path $DesktopRoot "acceptance\generated-installer.nsi"
    if (-not (Test-Path -LiteralPath $generatedNsisPath -PathType Leaf)) { throw "Generated NSIS source and its build-time archive are both missing." }
    $generatedNsis = Get-Item -LiteralPath $generatedNsisPath
} else {
    throw "Expected no more than one generated NSIS source under $releaseRoot; found $($generatedNsisItems.Count)."
}
$backend = Join-Path $DesktopRoot "src-tauri\resources\backend\medical-ai-local-backend\medical-ai-local-backend.exe"
$backendRoot = Split-Path -Parent $backend

if ([string]::IsNullOrWhiteSpace($env:WORKSTATION_RELEASE_SESSION_FILE) -or -not (Test-Path -LiteralPath $env:WORKSTATION_RELEASE_SESSION_FILE -PathType Leaf)) {
    throw "Release manifest creation is allowed only inside the clean release build session."
}
$sessionPath = (Resolve-Path -LiteralPath $env:WORKSTATION_RELEASE_SESSION_FILE).Path
$expectedSessionRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot ".build\isolated-release"))
if (-not $sessionPath.StartsWith($expectedSessionRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Release build session file is outside the isolated release directory."
}
$session = Get-Content -LiteralPath $sessionPath -Encoding UTF8 -Raw | ConvertFrom-Json
try { $sessionStarted = [DateTimeOffset]::Parse([string]$session.started_at) } catch { throw "Release build session has an invalid start time." }
if ([string]::IsNullOrWhiteSpace([string]$session.build_session_id)) { throw "Release build session identity is missing." }
if ([string]$session.build_session_id -ne [string]$env:WORKSTATION_RELEASE_SESSION_ID) { throw "Release build session identity does not match this process." }
if ($sessionStarted -gt [DateTimeOffset]::Now.AddMinutes(5) -or $sessionStarted -lt [DateTimeOffset]::Now.AddHours(-4)) { throw "Release build session is outside the allowed four-hour window." }
if ([string]$session.machine -ne [string]$env:COMPUTERNAME) { throw "Release build session belongs to a different machine." }

$sourcePaths = [ordered]@{
    package_lock = Join-Path $DesktopRoot "package-lock.json"
    cargo_lock = Join-Path $DesktopRoot "src-tauri\Cargo.lock"
    lock_approval = Join-Path $DesktopRoot "acceptance\lock-approval.json"
    python_build_requirements = Join-Path $WorkspaceRoot "backend_api\requirements-windows-build.txt"
    python_legacy_lock = Join-Path $WorkspaceRoot "EndoscopyAI_Software\requirements-lock-win-py310.txt"
    python_runtime_lock = Join-Path $WorkspaceRoot "backend_api\requirements-tauri-backend-win-py310.txt"
    python_wheelhouse_manifest = Join-Path $DesktopRoot "acceptance\python-wheelhouse-manifest.json"
    package_json = Join-Path $DesktopRoot "package.json"
    tauri_config = $configPath
    cargo_toml = Join-Path $DesktopRoot "src-tauri\Cargo.toml"
    rust_launcher = Join-Path $DesktopRoot "src-tauri\src\main.rs"
    backend_entry = Join-Path $WorkspaceRoot "backend_api\desktop_server_entry.py"
    backend_app = Join-Path $WorkspaceRoot "backend_api\app.py"
    backend_bridge = Join-Path $WorkspaceRoot "backend_api\legacy_bridge.py"
    backend_builder = Join-Path $DesktopRoot "scripts\build_local_backend.ps1"
    release_builder = Join-Path $DesktopRoot "scripts\build_release_on_clean_windows.ps1"
    build_environment_verifier = Join-Path $DesktopRoot "scripts\verify_build_environment_integrity.ps1"
    installer_identity_verifier = Join-Path $DesktopRoot "scripts\verify_installer_binary_identity.ps1"
    deepseek_contract_verifier = Join-Path $DesktopRoot "scripts\verify_deepseek_contract.mjs"
    deepseek_bridge = Join-Path $DesktopRoot "src\lib\deepseek-api.ts"
    deepseek_settings = Join-Path $DesktopRoot "src\components\workstation\settings.tsx"
    primary_model = Join-Path $WorkspaceRoot "EndoscopyAI_Software\models\endoscopy_multiclass_current_best.pt"
    polyp_specialist_model = Join-Path $WorkspaceRoot "EndoscopyAI_Software\models\endoscopy_polyp_specialist_v23.pt"
    obstruction_model = Join-Path $WorkspaceRoot "EndoscopyAI_Software\models\endoscopy_multiclass_v15_recovered_candidate.pt"
    ocr_manifest = Join-Path $WorkspaceRoot "EndoscopyAI_Software\ocr_models\ocr_model_manifest.json"
    clinical_rules = Join-Path $WorkspaceRoot "rules\endoscopy_rules.json"
    v24_runtime = Join-Path $WorkspaceRoot "EndoscopyAI_Software\scripts\endoscopy_v24_ensemble_runtime.py"
    inference_engine = Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\inference_engine.py"
    ocr_engine = Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\ocr_engine.py"
    exam_store = Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\exam_store.py"
    rule_engine = Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\rule_engine.py"
    clinical_report = Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\clinical_report.py"
    report_generator = Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\report_generator.py"
    review_manager = Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\review_manager.py"
    safety_guard = Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\safety_guard.py"
    fusion_engine = Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\fusion_engine.py"
    model_manager = Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\model_manager.py"
    torch_runtime_hook = Join-Path $WorkspaceRoot "EndoscopyAI_Software\runtime_hooks\preload_torch.py"
    legacy_app_config = Join-Path $WorkspaceRoot "EndoscopyAI_Software\configs\app_config.json"
    legacy_medical_rules = Join-Path $WorkspaceRoot "EndoscopyAI_Software\configs\medical_rules.json"
    legacy_model_config = Join-Path $WorkspaceRoot "EndoscopyAI_Software\configs\model_config.json"
    legacy_threshold_config = Join-Path $WorkspaceRoot "EndoscopyAI_Software\configs\threshold_config.json"
    backend_executable = $backend
    generated_nsis = $generatedNsis.FullName
}
foreach ($entry in $sourcePaths.GetEnumerator()) {
    if (-not (Test-Path -LiteralPath $entry.Value -PathType Leaf)) { throw "Release candidate input is missing: $($entry.Key) = $($entry.Value)" }
}

$nsisRecord = File-Record $nsis.FullName $WorkspaceRoot
$msiRecord = File-Record $msi.FullName $WorkspaceRoot
$desktopExecutableRecord = File-Record $desktopExecutable.FullName $WorkspaceRoot
$buildId = "{0}-{1}" -f $config.version, $nsisRecord.sha256.Substring(0, 12).ToLowerInvariant()
$sourceRecords = [ordered]@{}
foreach ($entry in $sourcePaths.GetEnumerator()) { $sourceRecords[$entry.Key] = File-Record $entry.Value $WorkspaceRoot }
$sourceRecords["backend_tree"] = Directory-Record $backendRoot $WorkspaceRoot
$sourceRecords["backend_source_tree"] = Directory-Record (Join-Path $WorkspaceRoot "backend_api") $WorkspaceRoot
$sourceRecords["frontend_source_tree"] = Directory-Record (Join-Path $DesktopRoot "src") $WorkspaceRoot
$sourceRecords["frontend_dist_tree"] = Directory-Record (Join-Path $DesktopRoot "dist") $WorkspaceRoot
$sourceRecords["tauri_launcher_source_tree"] = Directory-Record (Join-Path $DesktopRoot "src-tauri\src") $WorkspaceRoot
$sourceRecords["packaging_scripts_tree"] = Directory-Record (Join-Path $DesktopRoot "scripts") $WorkspaceRoot

$packagedLegacyRoot = Join-Path $backendRoot "_internal\EndoscopyAI_Software"
$packagedRulesRoot = Join-Path $backendRoot "_internal\rules"
if (-not (Test-Path -LiteralPath $packagedLegacyRoot -PathType Container)) { $packagedLegacyRoot = Join-Path $backendRoot "EndoscopyAI_Software" }
if (-not (Test-Path -LiteralPath $packagedRulesRoot -PathType Container)) { $packagedRulesRoot = Join-Path $backendRoot "rules" }
$preservedPairs = [ordered]@{
    primary_model = @($sourcePaths.primary_model, (Join-Path $packagedLegacyRoot "models\endoscopy_multiclass_current_best.pt"))
    polyp_specialist_model = @($sourcePaths.polyp_specialist_model, (Join-Path $packagedLegacyRoot "models\endoscopy_polyp_specialist_v23.pt"))
    obstruction_model = @($sourcePaths.obstruction_model, (Join-Path $packagedLegacyRoot "models\endoscopy_multiclass_v15_recovered_candidate.pt"))
    medical_rules = @($sourcePaths.legacy_medical_rules, (Join-Path $packagedLegacyRoot "configs\medical_rules.json"))
    endoscopy_rules = @($sourcePaths.clinical_rules, (Join-Path $packagedRulesRoot "endoscopy_rules.json"))
    threshold_config = @($sourcePaths.legacy_threshold_config, (Join-Path $packagedLegacyRoot "configs\threshold_config.json"))
    v24_runtime = @($sourcePaths.v24_runtime, (Join-Path $packagedLegacyRoot "scripts\endoscopy_v24_ensemble_runtime.py"))
    ocr_manifest = @($sourcePaths.ocr_manifest, (Join-Path $packagedLegacyRoot "ocr_models\ocr_model_manifest.json"))
}
$packagedPreservedRecords = [ordered]@{}
foreach ($entry in $preservedPairs.GetEnumerator()) {
    $sourcePath = $entry.Value[0]
    $packagedPath = $entry.Value[1]
    if (-not (Test-Path -LiteralPath $packagedPath -PathType Leaf)) { throw "Packaged preserved resource is missing: $($entry.Key)" }
    $sourceRecord = File-Record $sourcePath $WorkspaceRoot
    $packagedRecord = File-Record $packagedPath $WorkspaceRoot
    if ($sourceRecord.sha256 -ne $packagedRecord.sha256 -or $sourceRecord.bytes -ne $packagedRecord.bytes) { throw "Packaged preserved resource differs from its reviewed source: $($entry.Key)" }
    $packagedPreservedRecords[$entry.Key] = [ordered]@{
        path = $packagedRecord.path
        sha256 = $packagedRecord.sha256
        bytes = $packagedRecord.bytes
        source_path = $sourceRecord.path
        source_sha256 = $sourceRecord.sha256
        source_bytes = $sourceRecord.bytes
    }
}

$ocrManifest = Get-Content -LiteralPath $sourcePaths.ocr_manifest -Encoding UTF8 -Raw | ConvertFrom-Json
$ocrModels = @($ocrManifest.models.PSObject.Properties)
if ($ocrModels.Count -ne 2) { throw "OCR manifest must contain exactly the approved detection and recognition models." }
$ocrFileCount = 0
foreach ($modelProperty in $ocrModels) {
    $modelName = [string]$modelProperty.Name
    $modelFiles = @($modelProperty.Value.PSObject.Properties)
    if ($modelFiles.Count -ne 4) { throw "OCR model manifest entry must contain exactly four runtime files: $modelName" }
    foreach ($requiredName in @("config.json", "inference.json", "inference.pdiparams", "inference.yml")) {
        if (@($modelFiles.Name) -notcontains $requiredName) { throw "OCR model manifest entry is missing $requiredName for $modelName" }
    }
    foreach ($fileProperty in $modelFiles) {
        $ocrFileCount += 1
        $fileName = [string]$fileProperty.Name
        if ([IO.Path]::GetFileName($fileName) -ne $fileName) { throw "Unsafe OCR manifest file name: $fileName" }
        $expectedHash = [string]$fileProperty.Value
        if ($expectedHash -notmatch '^[0-9A-Fa-f]{64}$') { throw "Invalid OCR manifest hash: $modelName/$fileName" }
        $sourceOcrFile = Join-Path (Join-Path (Join-Path $WorkspaceRoot "EndoscopyAI_Software\ocr_models") $modelName) $fileName
        $packagedOcrFile = Join-Path (Join-Path (Join-Path $packagedLegacyRoot "ocr_models") $modelName) $fileName
        foreach ($path in @($sourceOcrFile, $packagedOcrFile)) { if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "OCR manifest resource is missing: $path" } }
        if ((Get-FileHash -LiteralPath $sourceOcrFile -Algorithm SHA256).Hash -ne $expectedHash -or (Get-FileHash -LiteralPath $packagedOcrFile -Algorithm SHA256).Hash -ne $expectedHash) {
            throw "OCR model resource differs from the reviewed manifest: $modelName/$fileName"
        }
    }
}
if ($ocrFileCount -ne 8) { throw "OCR manifest must bind exactly eight runtime files." }

$nsisSignature = Get-AuthenticodeSignature -FilePath $nsis.FullName
$msiSignature = Get-AuthenticodeSignature -FilePath $msi.FullName
if ($ReleaseChannel -eq "production") {
    $signatureChecks = @(
        [pscustomobject]@{ Label = "NSIS"; Signature = $nsisSignature },
        [pscustomobject]@{ Label = "MSI"; Signature = $msiSignature }
    )
    foreach ($item in $signatureChecks) {
        $label = [string]$item.Label
        $signature = $item.Signature
        if ([string]$signature.Status -ne "Valid" -or $null -eq $signature.SignerCertificate) { throw "$label production installer does not have a valid Authenticode signature." }
        if ($null -eq $signature.TimeStamperCertificate) { throw "$label production installer does not have an Authenticode timestamp." }
    }
}
$msiIdentity = [ordered]@{
    product_name = Msi-Property $msi.FullName "ProductName"
    product_version = Msi-Property $msi.FullName "ProductVersion"
    manufacturer = Msi-Property $msi.FullName "Manufacturer"
    product_code = Msi-Property $msi.FullName "ProductCode"
}
if ($msiIdentity.product_name -ne $config.productName -or $msiIdentity.product_version -ne $config.version -or $msiIdentity.manufacturer -ne $config.bundle.publisher) {
    throw "MSI identity does not match the approved Tauri product configuration."
}
$nsisManifest = [ordered]@{
    path = $nsisRecord.path
    sha256 = $nsisRecord.sha256
    bytes = $nsisRecord.bytes
    file_description = [string]$nsisVersion.FileDescription
    product_name = [string]$nsisVersion.ProductName
    product_version = [string]$nsisVersion.ProductVersion
    signature_status = [string]$nsisSignature.Status
    signer_subject = if ($nsisSignature.SignerCertificate) { [string]$nsisSignature.SignerCertificate.Subject } else { "" }
    signer_thumbprint = if ($nsisSignature.SignerCertificate) { [string]$nsisSignature.SignerCertificate.Thumbprint } else { "" }
    timestamp_subject = if ($nsisSignature.TimeStamperCertificate) { [string]$nsisSignature.TimeStamperCertificate.Subject } else { "" }
    timestamp_thumbprint = if ($nsisSignature.TimeStamperCertificate) { [string]$nsisSignature.TimeStamperCertificate.Thumbprint } else { "" }
}
$msiManifest = [ordered]@{
    path = $msiRecord.path
    sha256 = $msiRecord.sha256
    bytes = $msiRecord.bytes
    product_name = $msiIdentity.product_name
    product_version = $msiIdentity.product_version
    manufacturer = $msiIdentity.manufacturer
    product_code = $msiIdentity.product_code
    signature_status = [string]$msiSignature.Status
    signer_subject = if ($msiSignature.SignerCertificate) { [string]$msiSignature.SignerCertificate.Subject } else { "" }
    signer_thumbprint = if ($msiSignature.SignerCertificate) { [string]$msiSignature.SignerCertificate.Thumbprint } else { "" }
    timestamp_subject = if ($msiSignature.TimeStamperCertificate) { [string]$msiSignature.TimeStamperCertificate.Subject } else { "" }
    timestamp_thumbprint = if ($msiSignature.TimeStamperCertificate) { [string]$msiSignature.TimeStamperCertificate.Thumbprint } else { "" }
}

$releaseBindings = [ordered]@{
    frontend_source = $sourceRecords.frontend_source_tree
    artifacts = [ordered]@{
        desktop_executable = $desktopExecutableRecord
        nsis_installer = $nsisRecord
        msi_installer = $msiRecord
        embedded_backend = $sourceRecords.backend_executable
    }
    models = [ordered]@{
        primary = $sourceRecords.primary_model
        polyp_specialist = $sourceRecords.polyp_specialist_model
        obstruction = $sourceRecords.obstruction_model
    }
    rules_and_thresholds = [ordered]@{
        clinical_rules = $sourceRecords.clinical_rules
        medical_rules = $sourceRecords.legacy_medical_rules
        threshold_config = $sourceRecords.legacy_threshold_config
    }
}

$manifest = [ordered]@{
    schema_version = 2
    release_channel = $ReleaseChannel
    build_id = $buildId
    generated_at = [DateTimeOffset]::Now.ToString("o")
    build_session_id = [string]$session.build_session_id
    build_started_at = $sessionStarted.ToString("o")
    build_environment = $session
    product_name = $config.productName
    version = $config.version
    identifier = $config.identifier
    architecture = "x64"
    release_bindings = $releaseBindings
    root_delivery = [ordered]@{
        # The public root contains exactly this NSIS package. Its name is an
        # identity field; timestamps and manual copy history are irrelevant.
        file_name = $nsis.Name
        sha256 = $nsisRecord.sha256
        bytes = $nsisRecord.bytes
        source_path = $nsisRecord.path
    }
    source = $sourceRecords
    packaged_preserved_resources = $packagedPreservedRecords
    installers = [ordered]@{
        nsis = $nsisManifest
        msi = $msiManifest
    }
}

$outputDirectory = Split-Path -Parent $OutputFile
New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
$OutputFile = [IO.Path]::GetFullPath($OutputFile)
Assert-NoReparsePath (Split-Path -Parent $OutputFile) $WorkspaceRoot "Release candidate manifest directory"
if (Test-Path -LiteralPath $OutputFile) { Assert-NoReparsePath $OutputFile $WorkspaceRoot "Release candidate manifest" }
$temporary = "$OutputFile.tmp"
$manifest | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $temporary -Encoding UTF8
Move-Item -LiteralPath $temporary -Destination $OutputFile -Force
Write-Host "Release candidate manifest created: $OutputFile" -ForegroundColor Green
Write-Host "Build ID: $buildId" -ForegroundColor Green
