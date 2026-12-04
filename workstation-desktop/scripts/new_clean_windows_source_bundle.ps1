[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$OutputRoot = "",
    [switch]$CreateArchive
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot).TrimEnd('\')
$WorkspaceRoot = [IO.Path]::GetFullPath((Split-Path -Parent $DesktopRoot)).TrimEnd('\')
if (-not $OutputRoot) { $OutputRoot = Join-Path $DesktopRoot "acceptance\clean-source-handoff" }
$OutputRoot = [IO.Path]::GetFullPath($OutputRoot).TrimEnd('\')
if (-not $OutputRoot.StartsWith($DesktopRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw "OutputRoot must stay inside the workstation-desktop directory."
}
if (Test-Path -LiteralPath $OutputRoot) { throw "Refusing to overwrite an existing handoff root: $OutputRoot" }

# A handoff is allowed to be prepared after the development host tools have
# changed, but the approved files themselves must remain byte-for-byte intact.
# The clean release build still performs the stricter tool-version check.
$approvalPath = Join-Path $DesktopRoot "acceptance\lock-approval.json"
$approval = Get-Content -LiteralPath $approvalPath -Encoding UTF8 -Raw | ConvertFrom-Json
if ([string]$approval.status -ne "approved" -or [string]::IsNullOrWhiteSpace([string]$approval.reviewer)) {
    throw "Dependency locks have no explicit reviewer approval."
}
$approvedInputs = @(
    @((Join-Path $DesktopRoot "package-lock.json"), [string]$approval.package_lock_sha256, "package-lock.json"),
    @((Join-Path $DesktopRoot "src-tauri\Cargo.lock"), [string]$approval.cargo_lock_sha256, "Cargo.lock"),
    @((Join-Path $WorkspaceRoot "backend_api\requirements-windows-build.txt"), [string]$approval.python_build_requirements_sha256, "Python build requirements"),
    @((Join-Path $WorkspaceRoot "EndoscopyAI_Software\requirements-lock-win-py310.txt"), [string]$approval.python_legacy_lock_sha256, "legacy Python lock"),
    @((Join-Path $WorkspaceRoot "backend_api\requirements-tauri-backend-win-py310.txt"), [string]$approval.python_runtime_lock_sha256, "Tauri Python lock"),
    @((Join-Path $DesktopRoot "acceptance\python-wheelhouse-manifest.json"), [string]$approval.python_wheelhouse_manifest_sha256, "wheelhouse manifest")
)
foreach ($input in $approvedInputs) {
    if (-not (Test-Path -LiteralPath $input[0] -PathType Leaf) -or $input[1] -notmatch '^[0-9A-Fa-f]{64}$') {
        throw "Approved source input is missing or invalid: $($input[2])"
    }
    if ((Get-FileHash -LiteralPath $input[0] -Algorithm SHA256).Hash -ne $input[1]) {
        throw "Approved source input changed after review: $($input[2])"
    }
}
$wheelhouseRoot = Join-Path $DesktopRoot "acceptance\dependency-wheelhouse"
$wheelhouseManifest = Get-Content -LiteralPath (Join-Path $DesktopRoot "acceptance\python-wheelhouse-manifest.json") -Encoding UTF8 -Raw | ConvertFrom-Json
$approvedWheels = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
foreach ($wheel in @($wheelhouseManifest.files)) {
    $name = [string]$wheel.name
    if ([IO.Path]::GetFileName($name) -ne $name -or -not $approvedWheels.Add($name)) { throw "Unsafe or duplicate approved wheel: $name" }
    $path = Join-Path $wheelhouseRoot $name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf) -or (Get-Item -LiteralPath $path).Length -ne [long]$wheel.bytes -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne [string]$wheel.sha256) {
        throw "Approved wheel is missing or changed: $name"
    }
}
if (@(Get-ChildItem -LiteralPath $wheelhouseRoot -File).Count -ne $approvedWheels.Count) {
    throw "Wheelhouse contains an unapproved or missing file."
}

$bundleName = "Medical_AI_Workstation_Clean_Windows_Source"
$bundleRoot = Join-Path $OutputRoot $bundleName
$stagingRoot = "$OutputRoot.staging-$PID-$([Guid]::NewGuid().ToString('N'))"
$stagingBundle = Join-Path $stagingRoot $bundleName

function Assert-SafeSourceFile([string]$Path) {
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    if (-not $resolved.StartsWith($WorkspaceRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "Source file escaped the workspace: $resolved"
    }
    $item = Get-Item -LiteralPath $resolved -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Handoff input must be a regular file: $resolved"
    }
    return $resolved
}

function Add-SourceFile([string]$Path, [string]$RelativePath) {
    $source = Assert-SafeSourceFile $Path
    $normalized = $RelativePath.Replace('/', '\').TrimStart('\')
    if ([IO.Path]::IsPathRooted($normalized) -or $normalized -match '(^|\\)\.\.(\\|$)') {
        throw "Unsafe handoff relative path: $RelativePath"
    }
    $destination = [IO.Path]::GetFullPath((Join-Path $stagingBundle $normalized))
    if (-not $destination.StartsWith($stagingBundle + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "Handoff destination escaped staging: $destination"
    }
    New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
    Copy-Item -LiteralPath $source -Destination $destination
    $sourceHash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
    $destinationHash = (Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash
    if ($sourceHash -ne $destinationHash) { throw "Handoff copy verification failed: $RelativePath" }
}

function Add-SourceTree([string]$SourceRoot, [string]$DestinationPrefix, [string[]]$Extensions = @()) {
    $root = (Resolve-Path -LiteralPath $SourceRoot).Path
    if (-not $root.StartsWith($WorkspaceRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "Source tree escaped the workspace: $root"
    }
    $files = @(Get-ChildItem -LiteralPath $root -File -Recurse -Force |
        Where-Object {
            $_.FullName -notmatch '[\\/](?:__pycache__|\.pytest_cache)[\\/]' -and
            $_.Extension -notin @('.pyc', '.pyo') -and
            -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -and
            ($Extensions.Count -eq 0 -or $_.Extension.ToLowerInvariant() -in $Extensions)
        } | Sort-Object FullName)
    if ($files.Count -eq 0) { throw "Required handoff source tree is empty: $root" }
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($root.Length).TrimStart('\')
        Add-SourceFile $file.FullName (Join-Path $DestinationPrefix $relative)
    }
}

try {
    New-Item -ItemType Directory -Path $stagingBundle -Force | Out-Null

    Add-SourceTree (Join-Path $WorkspaceRoot "backend_api") "backend_api" @('.py', '.md', '.txt', '.json')
    Add-SourceTree (Join-Path $WorkspaceRoot "tests") "tests" @('.py', '.json', '.txt')
    Add-SourceTree (Join-Path $WorkspaceRoot "tools") "tools" @('.py', '.json', '.md', '.txt')
    Add-SourceTree (Join-Path $WorkspaceRoot "src") "src" @('.py', '.json', '.md', '.txt')
    Add-SourceTree (Join-Path $WorkspaceRoot "rules") "rules" @('.json')

    $legacyRoot = Join-Path $WorkspaceRoot "EndoscopyAI_Software"
    foreach ($tree in @(
        @("core", @('.py')),
        @("configs", @('.json')),
        @("ui", @('.py')),
        @("tests", @('.py', '.json', '.txt')),
        @("runtime_hooks", @('.py')),
        @("ocr_models", @('.json', '.yml', '.yaml', '.pdiparams')),
        @("models", @('.pt'))
    )) {
        $sourceTree = Join-Path $legacyRoot $tree[0]
        if (Test-Path -LiteralPath $sourceTree -PathType Container) {
            Add-SourceTree $sourceTree ("EndoscopyAI_Software\" + $tree[0]) $tree[1]
        }
    }
    foreach ($relative in @(
        "main.py",
        "requirements-lock-win-py310.txt",
        "scripts\endoscopy_v24_ensemble_runtime.py"
    )) {
        Add-SourceFile (Join-Path $legacyRoot $relative) ("EndoscopyAI_Software\" + $relative)
    }

    foreach ($file in @(
        "package.json", "package-lock.json", "index.html", "components.json",
        "tsconfig.json", "tsconfig.app.json", "tsconfig.node.json",
        "vite.config.ts", "vite.config.js", "vite.config.d.ts",
        "tailwind.config.ts", "tailwind.config.js", "tailwind.config.d.ts",
        "postcss.config.cjs", "README.md", "WINDOWS_PACKAGING.md"
    )) {
        $path = Join-Path $DesktopRoot $file
        if (Test-Path -LiteralPath $path -PathType Leaf) { Add-SourceFile $path ("workstation-desktop\" + $file) }
    }
    Add-SourceTree (Join-Path $DesktopRoot "src") "workstation-desktop\src" @('.ts', '.tsx', '.css', '.json')
    Add-SourceTree (Join-Path $DesktopRoot "public") "workstation-desktop\public" @('.ico', '.jpg', '.jpeg', '.png', '.webp')
    Add-SourceTree (Join-Path $DesktopRoot "scripts") "workstation-desktop\scripts" @('.ps1', '.mjs', '.js', '.py')
    Add-SourceFile `
        (Join-Path $DesktopRoot "design\brand\medical-ai-workstation-icon-master.png") `
        "workstation-desktop\design\brand\medical-ai-workstation-icon-master.png"
    foreach ($tauriItem in @("Cargo.toml", "Cargo.lock", "build.rs", "tauri.conf.json")) {
        Add-SourceFile (Join-Path $DesktopRoot "src-tauri\$tauriItem") ("workstation-desktop\src-tauri\" + $tauriItem)
    }
    Add-SourceTree (Join-Path $DesktopRoot "src-tauri\src") "workstation-desktop\src-tauri\src" @('.rs')
    Add-SourceTree (Join-Path $DesktopRoot "src-tauri\icons") "workstation-desktop\src-tauri\icons"
    Add-SourceTree (Join-Path $DesktopRoot "src-tauri\windows") "workstation-desktop\src-tauri\windows" @('.nsh', '.ps1', '.txt')

    # Keep the project-specific visual review workflow self-contained. The
    # frontend package invokes this Skill directly during clean-host UI audits.
    $frontendSkillRoot = Join-Path $WorkspaceRoot "skills\medical-workstation-frontend"
    Add-SourceFile (Join-Path $frontendSkillRoot "SKILL.md") "skills\medical-workstation-frontend\SKILL.md"
    Add-SourceTree (Join-Path $frontendSkillRoot "references") "skills\medical-workstation-frontend\references" @('.md')
    Add-SourceTree (Join-Path $frontendSkillRoot "scripts") "skills\medical-workstation-frontend\scripts" @('.js', '.mjs')
    $skillScreenshotRoot = Join-Path $frontendSkillRoot "assets\reference-screenshots"
    if (Test-Path -LiteralPath $skillScreenshotRoot -PathType Container) {
        Add-SourceTree $skillScreenshotRoot "skills\medical-workstation-frontend\assets\reference-screenshots" @('.png', '.jpg', '.jpeg', '.webp')
    }

    $acceptanceRoot = Join-Path $DesktopRoot "acceptance"
    foreach ($file in @(
        "lock-approval.json", "python-wheelhouse-manifest.json", "evidence-template.json",
        "CLEAN_WINDOWS_ACCEPTANCE.md"
    )) {
        Add-SourceFile (Join-Path $acceptanceRoot $file) ("workstation-desktop\acceptance\" + $file)
    }
    Add-SourceTree (Join-Path $acceptanceRoot "dependency-wheelhouse") "workstation-desktop\acceptance\dependency-wheelhouse" @('.whl')
    if (Test-Path -LiteralPath (Join-Path $acceptanceRoot "fixtures") -PathType Container) {
        Add-SourceTree (Join-Path $acceptanceRoot "fixtures") "workstation-desktop\acceptance\fixtures" @('.py', '.json', '.txt', '.png', '.jpg', '.jpeg', '.pdf')
    }

    $readme = @"
# Clean Windows source handoff

This archive is build input, not an installer and not acceptance evidence.

1. Extract to a newly installed, protected Windows 10/11 x64 machine.
2. Do not copy node_modules, dist, target, .build, packaged backend folders, patient databases, logs, or prior installers into this tree.
3. Run workstation-desktop/scripts/get_clean_windows_host_preflight.ps1 and review the output.
4. Use workstation-desktop/scripts/build_release_on_clean_windows.ps1 only after the approved tool versions and signing certificate are available.
5. After the frontend build, run `npm run ui:audit:local` inside workstation-desktop to execute the project Skill's three-resolution visual audit.
6. Complete workstation-desktop/acceptance/CLEAN_WINDOWS_ACCEPTANCE.md before distribution.

The source bundle contains no claim that installation, inference, OCR, scaling, signing, or uninstall acceptance has passed.
"@
    [IO.File]::WriteAllText((Join-Path $stagingBundle "README_CLEAN_WINDOWS_HANDOFF.md"), $readme, (New-Object Text.UTF8Encoding($false)))

    $files = @(Get-ChildItem -LiteralPath $stagingBundle -File -Recurse -Force | Sort-Object FullName)
    $records = @($files | ForEach-Object {
        [ordered]@{
            path = $_.FullName.Substring($stagingBundle.Length + 1).Replace('\', '/')
            sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
            bytes = $_.Length
        }
    })
    $canonical = ($records | ForEach-Object { "{0}|{1}|{2}" -f $_.path, $_.sha256, $_.bytes }) -join "`n"
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $treeHash = ([BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($canonical)))).Replace('-', '') }
    finally { $hasher.Dispose() }
    $manifest = [ordered]@{
        schema_version = 1
        purpose = "clean_windows_build_source_handoff"
        acceptance_status = "not_tested"
        generated_at = [DateTimeOffset]::Now.ToString('o')
        tree_sha256 = $treeHash
        file_count = $records.Count
        total_bytes = [long](($files | Measure-Object Length -Sum).Sum)
        exclusions = @("patient databases and media", "logs and runtime outputs", "node_modules and dist", "Cargo target and .build", "packaged backend", "prior installers and acceptance evidence")
        approved_tool_versions = [ordered]@{
            node = [string]$approval.node_version
            npm = [string]$approval.npm_version
            cargo = [string]$approval.cargo_version
            rustc = [string]$approval.rustc_version
            python = [string]$approval.python_version
            pip = [string]$approval.pip_version
        }
        files = $records
    }
    $manifestPath = Join-Path $stagingBundle "SOURCE_MANIFEST.json"
    $manifest | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $manifestPath -Encoding UTF8

    New-Item -ItemType Directory -Path $OutputRoot -Force | Out-Null
    Move-Item -LiteralPath $stagingBundle -Destination $bundleRoot
    if ($CreateArchive) {
        $archivePath = Join-Path $OutputRoot "$bundleName.zip"
        Add-Type -AssemblyName System.IO.Compression
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $archive = [IO.Compression.ZipFile]::Open($archivePath, [IO.Compression.ZipArchiveMode]::Create)
        try {
            foreach ($file in @(Get-ChildItem -LiteralPath $bundleRoot -File -Recurse -Force | Sort-Object FullName)) {
                $relative = $file.FullName.Substring($bundleRoot.Length + 1).Replace('\', '/')
                $entryName = "$bundleName/$relative"
                [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, $file.FullName, $entryName, [IO.Compression.CompressionLevel]::Optimal)
            }
        }
        finally { $archive.Dispose() }
        $archiveHash = (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash
        [IO.File]::WriteAllText("$archivePath.sha256", "$archiveHash  $([IO.Path]::GetFileName($archivePath))`r`n", (New-Object Text.UTF8Encoding($false)))
    }
}
finally {
    if (Test-Path -LiteralPath $stagingRoot) { Remove-Item -LiteralPath $stagingRoot -Recurse -Force }
}

Write-Host "Clean Windows source handoff created: $bundleRoot" -ForegroundColor Green
Write-Host "Acceptance status remains not_tested." -ForegroundColor Yellow
if ($CreateArchive) { Write-Host (Join-Path $OutputRoot "$bundleName.zip") -ForegroundColor Green }
