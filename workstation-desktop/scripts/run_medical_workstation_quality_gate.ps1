[CmdletBinding()]
param(
    [ValidateSet("quick", "clinical", "release")]
    [string]$Level = "quick",
    [string]$DesktopRoot = "",
    [string]$Python = "",
    [string]$InstallerPath = "",
    [string]$InstalledAppRoot = "",
    [string]$ReleaseEvidenceRoot = "",
    [switch]$HumanReleaseApproved
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
$evidenceRoot = Join-Path $DesktopRoot "acceptance\quality-gates"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$evidencePath = Join-Path $evidenceRoot "quality-gate-$Level-$stamp.json"
$steps = New-Object Collections.Generic.List[object]
$gateFailed = $false
$desktopProcessesBefore = @(
    Get-Process -Name "medical-ai-workstation" -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Id
)

function Get-SafeEvidencePath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $null }
    $fullPath = [IO.Path]::GetFullPath($Path)
    $workspaceBoundary = [IO.Path]::GetFullPath($WorkspaceRoot).TrimEnd('\') + '\'
    if ($fullPath.StartsWith($workspaceBoundary, [StringComparison]::OrdinalIgnoreCase)) {
        return $fullPath.Substring($workspaceBoundary.Length).Replace('\', '/')
    }
    if ($fullPath.TrimEnd('\').Equals($WorkspaceRoot.TrimEnd('\'), [StringComparison]::OrdinalIgnoreCase)) {
        return "."
    }
    return "external/$([IO.Path]::GetFileName($fullPath.TrimEnd('\')))"
}

function Get-FileHashRecord {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    $item = Get-Item -LiteralPath $Path
    $stream = [IO.File]::OpenRead($item.FullName)
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $hash = ([BitConverter]::ToString($sha.ComputeHash($stream))).Replace("-", "")
    }
    finally {
        $sha.Dispose()
        $stream.Dispose()
    }
    return [ordered]@{
        path = Get-SafeEvidencePath $item.FullName
        size = $item.Length
        sha256 = $hash
    }
}

function Get-ToolVersion {
    param([string]$FilePath, [string[]]$Arguments)
    try {
        return ((& $FilePath @Arguments 2>&1 | Select-Object -First 1) -join "").Trim()
    } catch {
        return "unavailable"
    }
}

function Invoke-NativeChecked {
    param([string]$FilePath, [string[]]$Arguments)
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$FilePath exited with code $LASTEXITCODE."
    }
}

function Test-WorkingPython {
    param([string]$Candidate)
    try {
        $startInfo = New-Object Diagnostics.ProcessStartInfo
        $startInfo.FileName = $Candidate
        $startInfo.Arguments = '-c "import sys; print(sys.executable)"'
        $startInfo.UseShellExecute = $false
        $startInfo.CreateNoWindow = $true
        $startInfo.RedirectStandardOutput = $true
        $startInfo.RedirectStandardError = $true
        $process = [Diagnostics.Process]::Start($startInfo)
        if ($null -eq $process) { return $false }
        try {
            if (-not $process.WaitForExit(10000)) {
                $process.Kill()
                return $false
            }
            return $process.ExitCode -eq 0
        }
        finally {
            $process.Dispose()
        }
    }
    catch {
        return $false
    }
}

function Test-PythonImports {
    param([string]$Candidate, [string]$Imports)
    try {
        & $Candidate -c $Imports 2>$null | Out-Null
        return $LASTEXITCODE -eq 0
    }
    catch {
        return $false
    }
}

function Invoke-GateStep {
    param([string]$Name, [scriptblock]$Action)
    $watch = [Diagnostics.Stopwatch]::StartNew()
    try {
        & $Action
        $watch.Stop()
        $steps.Add([ordered]@{
            name = $Name
            status = "passed"
            duration_ms = $watch.ElapsedMilliseconds
            error = $null
        })
        Write-Host "[PASS] $Name" -ForegroundColor Green
    }
    catch {
        $watch.Stop()
        $script:gateFailed = $true
        $steps.Add([ordered]@{
            name = $Name
            status = "failed"
            duration_ms = $watch.ElapsedMilliseconds
            error = $_.Exception.Message
        })
        Write-Host "[FAIL] $Name`: $($_.Exception.Message)" -ForegroundColor Red
    }
}

$pythonCandidates = New-Object Collections.Generic.List[string]
if ($Python) { $pythonCandidates.Add($Python) }
if ($env:WORKSTATION_TEST_PYTHON) { $pythonCandidates.Add($env:WORKSTATION_TEST_PYTHON) }
$pythonCandidates.Add((Join-Path $WorkspaceRoot ".venv\Scripts\python.exe"))
$pythonCandidates.Add((Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"))
$pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
if ($null -ne $pythonCommand) { $pythonCandidates.Add($pythonCommand.Source) }

$python = $null
foreach ($candidate in @($pythonCandidates | Select-Object -Unique)) {
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
    if (Test-WorkingPython $candidate) {
        $python = [IO.Path]::GetFullPath($candidate)
        break
    }
}
if (-not $python) {
    throw "No working Python interpreter was found. Pass -Python or set WORKSTATION_TEST_PYTHON."
}

$apiPythonCandidates = @(
    (Join-Path $DesktopRoot ".bootstrap\python310-embedded\python.exe"),
    $python
) | Select-Object -Unique
$apiPython = $null
foreach ($candidate in $apiPythonCandidates) {
    if (
        (Test-Path -LiteralPath $candidate -PathType Leaf) -and
        (Test-PythonImports $candidate "import fastapi, pydantic, cv2")
    ) {
        $apiPython = [IO.Path]::GetFullPath($candidate)
        break
    }
}
if (-not $apiPython) {
    throw "No offline Python runtime with FastAPI, Pydantic and OpenCV was found."
}

$clinicalPackageRoot = Join-Path $DesktopRoot ".build\clinical-test-packages-opencv410-py312"
if ($Level -in @("clinical", "release")) {
    Invoke-GateStep "Prepare offline clinical test runtime" {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File `
            (Join-Path $PSScriptRoot "prepare_clinical_test_runtime.ps1") `
            -DesktopRoot $DesktopRoot `
            -Python $python
        if ($LASTEXITCODE -ne 0) { throw "Offline clinical test runtime preparation failed." }
    }
}

New-Item -ItemType Directory -Path $evidenceRoot -Force | Out-Null
Push-Location $DesktopRoot
try {
    Invoke-GateStep "Desktop release mode contract" {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File `
            (Join-Path $PSScriptRoot "verify_desktop_release_mode_contract.ps1") `
            -DesktopRoot $DesktopRoot
        if ($LASTEXITCODE -ne 0) { throw "Desktop release mode contract failed." }
    }

    Invoke-GateStep "React TypeScript production build" {
        Invoke-NativeChecked "npm.cmd" @("run", "build")
    }

    $quickContracts = @(
        "contracts:input-focus",
        "contracts:case-state",
        "contracts:legacy-case",
        "contracts:case-workflow",
        "contracts:ai-review-prefill",
        "contracts:image-import-routing",
        "contracts:case-media-archive",
        "contracts:case-list-identity",
        "contracts:backend-recovery",
        "contracts:case-source-closure",
        "contracts:result-presentation",
        "contracts:ocr-recovery",
        "contracts:cloud-context",
        "contracts:deepseek",
        "contracts:three-dimensional-entry",
        "contracts:demo-cases",
        "contracts:competition-case-library",
        "contracts:competition-showcase"
    )
    $clinicalContracts = @(
        "contracts:phase2:ast",
        "contracts:cloud-ai",
        "contracts:batch-analysis",
        "contracts:medical-scope",
        "contracts:review-dirty",
        "contracts:structured-review",
        "contracts:single-image-spatial",
        "contracts:calibration-workflow",
        "contracts:ai-3d-confirmation",
        "contracts:competition-usability",
        "contracts:ocr-render",
        "contracts:ocr-anatomic-location"
    )
    $contractsToRun = @($quickContracts)
    if ($Level -in @("clinical", "release")) {
        $contractsToRun += $clinicalContracts
    }
    foreach ($contract in $contractsToRun) {
        Invoke-GateStep "Frontend static/runtime contract $contract" {
            Invoke-NativeChecked "npm.cmd" @("run", $contract)
        }
    }

    $previousPythonPath = $env:PYTHONPATH
    try {
        $env:PYTHONPATH = $WorkspaceRoot
        Invoke-GateStep "Critical local API contracts" {
            Invoke-NativeChecked $apiPython @(
                (Join-Path $PSScriptRoot "run_clinical_unittest.py"),
                "backend_api.tests.test_local_only_contract",
                "backend_api.tests.test_case_storage_contract",
                "backend_api.tests.test_public_errors_contract",
                "backend_api.tests.test_external_ai_audit_contract",
                "backend_api.tests.test_report_response_contract",
                "backend_api.tests.test_document_export_contract",
                "backend_api.tests.test_reconstruction_quality_contract"
            )
        }

        if ($Level -in @("clinical", "release")) {
            Invoke-GateStep "Full local API contract suite" {
                Invoke-NativeChecked $apiPython @(
                    (Join-Path $PSScriptRoot "run_clinical_unittest.py"),
                    "discover",
                    "-s", (Join-Path $WorkspaceRoot "backend_api\tests"),
                    "-p", "test_*.py"
                )
            }
        }
    }
    finally {
        $env:PYTHONPATH = $previousPythonPath
    }

    Invoke-GateStep "Rust startup and cloud AI unit tests" {
        Invoke-NativeChecked "cargo.exe" @(
            "test",
            "--manifest-path", (Join-Path $DesktopRoot "src-tauri\Cargo.toml")
        )
    }

    if ($Level -in @("clinical", "release")) {
        Invoke-GateStep "Report rule contract" {
            Invoke-NativeChecked "powershell.exe" @(
                "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", (Join-Path $PSScriptRoot "test_report_rule_evaluation_contract.ps1"),
                "-DesktopRoot", $DesktopRoot,
                "-Python", $python
            )
        }
        Invoke-GateStep "Fixed deidentified AI pipeline regression" {
            Invoke-NativeChecked "powershell.exe" @(
                "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", (Join-Path $PSScriptRoot "run_fixed_deidentified_regression.ps1"),
                "-DesktopRoot", $DesktopRoot,
                "-ConfirmDeidentifiedSamples"
            )
        }
        Invoke-GateStep "Three-resolution UI and local workflow audit" {
            Invoke-NativeChecked "powershell.exe" @(
                "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", (Join-Path $PSScriptRoot "run_ui_audit_with_server.ps1"),
                "-DesktopRoot", $DesktopRoot
            )
        }
    }

    if ($Level -eq "release") {
        $releasePrerequisitesPassed = $false
        Invoke-GateStep "Release prerequisites and human approval" {
            if (-not $HumanReleaseApproved) {
                throw "Release gate requires explicit -HumanReleaseApproved after clinical and release evidence review."
            }
            foreach ($required in @(
                @{ Name = "installer"; Path = $InstallerPath; Type = "Leaf" },
                @{ Name = "installed application root"; Path = $InstalledAppRoot; Type = "Container" },
                @{ Name = "clean Windows evidence root"; Path = $ReleaseEvidenceRoot; Type = "Container" }
            )) {
                if ([string]::IsNullOrWhiteSpace([string]$required.Path)) {
                    throw "Release gate requires $($required.Name)."
                }
                if (-not (Test-Path -LiteralPath $required.Path -PathType $required.Type)) {
                    throw "Release gate $($required.Name) is missing: $($required.Path)"
                }
            }
            $evidenceFiles = @(Get-ChildItem -LiteralPath $ReleaseEvidenceRoot -File -Recurse -ErrorAction Stop)
            if ($evidenceFiles.Count -eq 0) {
                throw "Clean Windows evidence root is empty: $ReleaseEvidenceRoot"
            }
            $officialEvidenceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance\evidence")).TrimEnd('\')
            $suppliedEvidenceRoot = [IO.Path]::GetFullPath($ReleaseEvidenceRoot).TrimEnd('\')
            if (-not $suppliedEvidenceRoot.Equals($officialEvidenceRoot, [StringComparison]::OrdinalIgnoreCase)) {
                throw "Release gate only accepts the official clean Windows evidence root: $officialEvidenceRoot"
            }
            foreach ($requiredReleaseRecord in @(
                (Join-Path $DesktopRoot "acceptance\evidence.json"),
                (Join-Path $DesktopRoot "acceptance\release-candidate.json")
            )) {
                if (-not (Test-Path -LiteralPath $requiredReleaseRecord -PathType Leaf)) {
                    throw "Release record is missing: $requiredReleaseRecord"
                }
            }
            $script:releasePrerequisitesPassed = $true
        }

        if ($releasePrerequisitesPassed) {
            foreach ($releaseCheck in @(
                @{ Script = "verify_windows_installer_contract.ps1"; Arguments = @("-DesktopRoot", $DesktopRoot, "-RequireGeneratedNsis") },
                @{ Script = "test_release_security_contract.ps1"; Arguments = @("-DesktopRoot", $DesktopRoot, "-Python", $python) },
                @{ Script = "test_unique_release_candidate_contract.ps1"; Arguments = @() }
            )) {
                Invoke-GateStep "Release gate $($releaseCheck.Script)" {
                    Invoke-NativeChecked "powershell.exe" (@(
                        "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", (Join-Path $PSScriptRoot $releaseCheck.Script)
                    ) + $releaseCheck.Arguments)
                }
            }

            Invoke-GateStep "Installed application starts without console" {
                Invoke-NativeChecked "powershell.exe" @(
                    "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", (Join-Path $PSScriptRoot "test_installed_no_console_startup.ps1"),
                    "-InstalledAppRoot", $InstalledAppRoot,
                    "-InstallerPath", $InstallerPath,
                    "-EvidencePath", (Join-Path $ReleaseEvidenceRoot "installed-no-console-startup.log")
                )
            }

            Invoke-GateStep "Official release evidence verification" {
                Invoke-NativeChecked "powershell.exe" @(
                    "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", (Join-Path $PSScriptRoot "verify_release_evidence.ps1"),
                    "-DesktopRoot", $DesktopRoot
                )
            }

            Invoke-GateStep "Fresh release readiness preflight verification" {
                Invoke-NativeChecked "powershell.exe" @(
                    "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", (Join-Path $PSScriptRoot "verify_release_readiness_preflight.ps1"),
                    "-DesktopRoot", $DesktopRoot,
                    "-Python", $python,
                    "-Refresh"
                )
            }

            Invoke-GateStep "Unique release artifact verification" {
                Invoke-NativeChecked "powershell.exe" @(
                    "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", (Join-Path $PSScriptRoot "verify_unique_release_candidate.ps1"),
                    "-WorkspaceRoot", $WorkspaceRoot
                )
            }
        } else {
            $steps.Add([ordered]@{
                name = "Release artifact and installed-runtime checks"
                status = "blocked"
                duration_ms = 0
                error = "Skipped because release prerequisites were not satisfied."
            })
        }
    }
}
finally {
    Pop-Location
    $desktopProcessesAfter = @(
        Get-Process -Name "medical-ai-workstation" -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty Id
    )
    $newDesktopProcesses = @($desktopProcessesAfter | Where-Object { $desktopProcessesBefore -notcontains $_ })
    if ($newDesktopProcesses.Count -gt 0 -and $Level -ne "release") {
        $gateFailed = $true
        $steps.Add([ordered]@{
            name = "No automatic desktop GUI launch"
            status = "failed"
            duration_ms = 0
            error = "Quality gate created desktop process IDs: $($newDesktopProcesses -join ', ')"
        })
    }
    $inputFiles = New-Object Collections.Generic.List[string]
    foreach ($fixedInput in @(
        (Join-Path $DesktopRoot "package.json"),
        (Join-Path $DesktopRoot "package-lock.json"),
        (Join-Path $DesktopRoot "src-tauri\tauri.conf.json"),
        (Join-Path $DesktopRoot "src-tauri\Cargo.toml"),
        (Join-Path $DesktopRoot "src-tauri\Cargo.lock"),
        (Join-Path $WorkspaceRoot "backend_api\requirements.txt"),
        (Join-Path $WorkspaceRoot "EndoscopyAI_Software\core\clinical_report.py"),
        (Join-Path $WorkspaceRoot "skills\medical-workstation-frontend\scripts\ui_audit.js"),
        (Join-Path $DesktopRoot "acceptance\test-reports\cases.json"),
        (Join-Path $DesktopRoot "src-tauri\resources\backend\medical-ai-local-backend\medical-ai-local-backend.exe"),
        (Join-Path $DesktopRoot "src-tauri\resources\backend\medical-ai-local-backend\_internal\EndoscopyAI_Software\models\endoscopy_multiclass_current_best.pt"),
        (Join-Path $DesktopRoot "src-tauri\resources\backend\medical-ai-local-backend\_internal\EndoscopyAI_Software\models\endoscopy_polyp_specialist_v23.pt"),
        (Join-Path $DesktopRoot "src-tauri\resources\backend\medical-ai-local-backend\_internal\EndoscopyAI_Software\models\endoscopy_multiclass_v15_recovered_candidate.pt")
    )) {
        if (Test-Path -LiteralPath $fixedInput -PathType Leaf) { $inputFiles.Add($fixedInput) }
    }
    foreach ($sourceRoot in @(
        (Join-Path $DesktopRoot "src"),
        (Join-Path $DesktopRoot "scripts"),
        (Join-Path $DesktopRoot "src-tauri\src"),
        (Join-Path $WorkspaceRoot "backend_api")
    )) {
        if (-not (Test-Path -LiteralPath $sourceRoot -PathType Container)) { continue }
        Get-ChildItem -LiteralPath $sourceRoot -File -Recurse |
            Where-Object { $_.Extension -in @(".ts", ".tsx", ".css", ".mjs", ".ps1", ".py", ".rs", ".json") } |
            ForEach-Object { $inputFiles.Add($_.FullName) }
    }
    $fixedRegressionRoot = Join-Path $DesktopRoot "acceptance\fixed-regression"
    if (Test-Path -LiteralPath $fixedRegressionRoot -PathType Container) {
        Get-ChildItem -LiteralPath $fixedRegressionRoot -File -Recurse |
            Where-Object { $_.FullName -notmatch '[\\/]evidence[\\/]' } |
            ForEach-Object { $inputFiles.Add($_.FullName) }
    }
    $inputHashes = @(
        $inputFiles | Select-Object -Unique | Sort-Object | ForEach-Object { Get-FileHashRecord $_ }
    ) | Where-Object { $null -ne $_ }
    $fingerprintText = ($inputHashes | ForEach-Object { "$($_.path):$($_.sha256)" }) -join "`n"
    $fingerprintBytes = [Text.Encoding]::UTF8.GetBytes($fingerprintText)
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $sourceFingerprint = ([BitConverter]::ToString($sha.ComputeHash($fingerprintBytes))).Replace("-", "")
    } finally {
        $sha.Dispose()
    }
    $summary = [ordered]@{
        schema_version = 2
        product = "medical-ai-workstation"
        level = $Level
        status = $(if ($gateFailed) { "failed" } else { "passed" })
        started_by = "bounded_quality_gate"
        gui_auto_launched = ($newDesktopProcesses.Count -gt 0)
        desktop_process_ids_before = $desktopProcessesBefore
        desktop_process_ids_after = $desktopProcessesAfter
        desktop_process_ids_created = $newDesktopProcesses
        source_fingerprint_sha256 = $sourceFingerprint
        input_hashes = $inputHashes
        tool_versions = [ordered]@{
            node = Get-ToolVersion "node.exe" @("--version")
            npm = Get-ToolVersion "npm.cmd" @("--version")
            cargo = Get-ToolVersion "cargo.exe" @("--version")
            rustc = Get-ToolVersion "rustc.exe" @("--version")
            python = Get-ToolVersion $python @("--version")
        }
        release_inputs = $(if ($Level -eq "release") {
            [ordered]@{
                installer = Get-FileHashRecord $InstallerPath
                installed_app_root = Get-SafeEvidencePath $InstalledAppRoot
                clean_windows_evidence_root = Get-SafeEvidencePath $ReleaseEvidenceRoot
                human_release_approved = [bool]$HumanReleaseApproved
            }
        } else { $null })
        generated_at = [DateTimeOffset]::Now.ToString("o")
        steps = $steps
    }
    $summary | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $evidencePath -Encoding UTF8
    Write-Host "Gate evidence: $evidencePath"
}

if ($gateFailed) { exit 1 }
Write-Host "Medical AI workstation $Level gate passed." -ForegroundColor Green
