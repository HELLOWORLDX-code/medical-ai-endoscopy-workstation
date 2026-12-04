[CmdletBinding()]
param(
    [string]$DesktopRoot = "",
    [string]$Python = "",
    [string]$OutputFile = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$WorkspaceRoot = [IO.Path]::GetFullPath((Split-Path -Parent $DesktopRoot))
$AcceptanceRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot "acceptance"))
if (-not $OutputFile) { $OutputFile = Join-Path $AcceptanceRoot "release-readiness-current.json" }
$OutputFile = [IO.Path]::GetFullPath($OutputFile)
$acceptanceBoundary = $AcceptanceRoot.TrimEnd('\') + '\'
if (-not $OutputFile.StartsWith($acceptanceBoundary, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Release readiness evidence may only be written below the acceptance directory."
}

function Assert-NoReparsePoints([string]$Path, [string]$AllowedRoot, [string]$Label) {
    $root = [IO.Path]::GetFullPath($AllowedRoot).TrimEnd('\')
    $resolved = [IO.Path]::GetFullPath($Path)
    $rootPrefix = $root + '\'
    if ($resolved -ne $root -and -not $resolved.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "$Label escaped its approved directory: $resolved"
    }
    $relative = $resolved.Substring($root.Length).TrimStart('\')
    $current = $root
    foreach ($segment in @("") + @($relative -split '[\\/]')) {
        if (-not [string]::IsNullOrWhiteSpace($segment)) { $current = Join-Path $current $segment }
        if (-not (Test-Path -LiteralPath $current)) { break }
        $item = Get-Item -LiteralPath $current -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "$Label must not traverse a symbolic link, junction, or other reparse point: $current"
        }
    }
}

Assert-NoReparsePoints $AcceptanceRoot $WorkspaceRoot "Acceptance directory"
Assert-NoReparsePoints (Split-Path -Parent $OutputFile) $AcceptanceRoot "Release readiness output directory"

$checks = New-Object Collections.Generic.List[object]
$blockers = New-Object Collections.Generic.List[string]
function Add-Check {
    param(
        [string]$Id,
        [bool]$Passed,
        [string]$Summary,
        [object]$Details = $null
    )
    $script:checks.Add([ordered]@{
        id = $Id
        status = if ($Passed) { "passed" } else { "blocked" }
        summary = $Summary
        details = $Details
    })
    if (-not $Passed) { $script:blockers.Add($Id) }
}

function Resolve-SafeWorkspacePath([string]$RelativePath) {
    if ([IO.Path]::IsPathRooted($RelativePath)) { return $null }
    $resolved = [IO.Path]::GetFullPath((Join-Path $WorkspaceRoot ($RelativePath -replace '/', '\')))
    $boundary = $WorkspaceRoot.TrimEnd('\') + '\'
    if (-not $resolved.StartsWith($boundary, [StringComparison]::OrdinalIgnoreCase)) { return $null }
    return $resolved
}

function Get-ExpectedClinicalInputPaths {
    $inputFiles = New-Object Collections.Generic.List[string]
    foreach ($fixedInput in @(
        (Join-Path $DesktopRoot "package.json"),
        (Join-Path $DesktopRoot "package-lock.json"),
        (Join-Path $DesktopRoot "src-tauri\tauri.conf.json"),
        (Join-Path $DesktopRoot "src-tauri\Cargo.toml"),
        (Join-Path $DesktopRoot "src-tauri\Cargo.lock"),
        (Join-Path $WorkspaceRoot "backend_api\requirements.txt"),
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
    return @($inputFiles | Select-Object -Unique | Sort-Object | ForEach-Object {
        $fullPath = [IO.Path]::GetFullPath($_)
        Assert-NoReparsePoints $fullPath $WorkspaceRoot "Clinical gate input"
        $fullPath.Substring($WorkspaceRoot.Length).TrimStart('\').Replace('\', '/')
    })
}

$qualityGateRoot = Join-Path $AcceptanceRoot "quality-gates"
if (Test-Path -LiteralPath $qualityGateRoot -PathType Container) {
    Assert-NoReparsePoints $qualityGateRoot $AcceptanceRoot "Quality-gate evidence directory"
}
$latestClinicalFile = Get-ChildItem -LiteralPath $qualityGateRoot -Filter "quality-gate-clinical-*.json" -File -ErrorAction SilentlyContinue |
    Sort-Object Name -Descending |
    Select-Object -First 1
$clinicalCandidate = $null
if ($latestClinicalFile) {
    try {
        Assert-NoReparsePoints $latestClinicalFile.FullName $AcceptanceRoot "Clinical quality-gate evidence"
        $data = Get-Content -LiteralPath $latestClinicalFile.FullName -Encoding UTF8 -Raw | ConvertFrom-Json
        $generatedAt = [DateTimeOffset]::Parse([string]$data.generated_at)
        if ($generatedAt -gt [DateTimeOffset]::Now.AddMinutes(5)) { throw "Clinical evidence generated_at is in the future." }
        $clinicalCandidate = [pscustomobject]@{ File = $latestClinicalFile; Data = $data; GeneratedAt = $generatedAt }
    }
    catch {
        Add-Check "clinical_gate" $false "Latest G1 clinical evidence is malformed and cannot be bypassed by older evidence." $_.Exception.Message
    }
}
if (-not $latestClinicalFile) {
    Add-Check "clinical_gate" $false "No G1 clinical quality-gate evidence exists."
}
elseif ($clinicalCandidate) {
    $clinicalFile = $clinicalCandidate.File
    $clinical = $clinicalCandidate.Data
    try {
        $staleInputs = New-Object Collections.Generic.List[string]
        $inputRecords = @($clinical.input_hashes)
        $recordPaths = @($inputRecords | ForEach-Object { [string]$_.path })
        $expectedPaths = @(Get-ExpectedClinicalInputPaths)
        $duplicatePaths = @($recordPaths | Group-Object | Where-Object Count -ne 1 | ForEach-Object Name)
        $missingPaths = @($expectedPaths | Where-Object { $recordPaths -notcontains $_ })
        $unexpectedPaths = @($recordPaths | Where-Object { $expectedPaths -notcontains $_ })
        foreach ($record in $inputRecords) {
            $resolved = Resolve-SafeWorkspacePath ([string]$record.path)
            if ([string]$record.sha256 -notmatch "^[0-9A-Fa-f]{64}$" -or -not $resolved -or -not (Test-Path -LiteralPath $resolved -PathType Leaf)) {
                $staleInputs.Add([string]$record.path)
                continue
            }
            Assert-NoReparsePoints $resolved $WorkspaceRoot "Clinical gate evidence input"
            $item = Get-Item -LiteralPath $resolved
            $actualHash = (Get-FileHash -LiteralPath $resolved -Algorithm SHA256).Hash
            if ($item.Length -ne [long]$record.size -or $actualHash -ne [string]$record.sha256) {
                $staleInputs.Add([string]$record.path)
            }
        }
        $fingerprintText = (($inputRecords | Sort-Object path) | ForEach-Object { "$($_.path):$($_.sha256)" }) -join "`n"
        $hasher = [Security.Cryptography.SHA256]::Create()
        try {
            $calculatedFingerprint = ([BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($fingerprintText)))).Replace("-", "")
        } finally {
            $hasher.Dispose()
        }
        $steps = @($clinical.steps)
        $stepNames = @($steps | ForEach-Object { [string]$_.name })
        $expectedStepNames = @(
            "Prepare offline clinical test runtime",
            "Desktop release mode contract",
            "React TypeScript production build",
            "Frontend static/runtime contract contracts:input-focus",
            "Frontend static/runtime contract contracts:case-state",
            "Frontend static/runtime contract contracts:case-workflow",
            "Frontend static/runtime contract contracts:ai-review-prefill",
            "Frontend static/runtime contract contracts:image-import-routing",
            "Frontend static/runtime contract contracts:result-presentation",
            "Frontend static/runtime contract contracts:ocr-recovery",
            "Frontend static/runtime contract contracts:cloud-context",
            "Frontend static/runtime contract contracts:deepseek",
            "Frontend static/runtime contract contracts:three-dimensional-entry",
            "Frontend static/runtime contract contracts:phase2:ast",
            "Frontend static/runtime contract contracts:cloud-ai",
            "Frontend static/runtime contract contracts:batch-analysis",
            "Frontend static/runtime contract contracts:medical-scope",
            "Frontend static/runtime contract contracts:review-dirty",
            "Frontend static/runtime contract contracts:structured-review",
            "Frontend static/runtime contract contracts:single-image-spatial",
            "Frontend static/runtime contract contracts:calibration-workflow",
            "Frontend static/runtime contract contracts:ai-3d-confirmation",
            "Frontend static/runtime contract contracts:competition-usability",
            "Frontend static/runtime contract contracts:ocr-render",
            "Frontend static/runtime contract contracts:ocr-anatomic-location",
            "Critical local API contracts",
            "Full local API contract suite",
            "Rust startup and cloud AI unit tests",
            "Report rule contract",
            "Fixed deidentified AI pipeline regression",
            "Three-resolution UI and local workflow audit"
        )
        $invalidStepCount = @($steps | Where-Object { [string]$_.status -ne "passed" }).Count
        $duplicateSteps = @($stepNames | Group-Object | Where-Object Count -ne 1 | ForEach-Object Name)
        $missingSteps = @($expectedStepNames | Where-Object { $stepNames -notcontains $_ })
        $unexpectedSteps = @($stepNames | Where-Object { $expectedStepNames -notcontains $_ })
        $identityValid = [int]$clinical.schema_version -eq 2 -and
            [string]$clinical.product -eq "medical-ai-workstation" -and
            [string]$clinical.level -eq "clinical" -and
            [string]$clinical.status -eq "passed" -and
            [bool]$clinical.gui_auto_launched -eq $false
        $structureValid = $steps.Count -eq $expectedStepNames.Count -and $invalidStepCount -eq 0 -and
            $duplicateSteps.Count -eq 0 -and $missingSteps.Count -eq 0 -and $unexpectedSteps.Count -eq 0 -and
            $inputRecords.Count -gt 0 -and $duplicatePaths.Count -eq 0 -and
            $missingPaths.Count -eq 0 -and $unexpectedPaths.Count -eq 0 -and
            [string]$clinical.source_fingerprint_sha256 -eq $calculatedFingerprint
        $passed = $identityValid -and $structureValid -and $staleInputs.Count -eq 0
        $clinicalSummary = if ($passed) {
            "Latest G1 clinical gate passed and still matches the current source."
        } elseif ([string]$clinical.status -ne "passed") {
            "Latest G1 clinical gate did not pass."
        } else {
            "Current source changed after the latest G1 clinical gate."
        }
        Add-Check "clinical_gate" $passed $clinicalSummary ([ordered]@{
            evidence = "acceptance/quality-gates/$($clinicalFile.Name)"
            gate_status = [string]$clinical.status
            schema_version = [int]$clinical.schema_version
            step_count = $steps.Count
            failed_step_count = $invalidStepCount
            missing_steps = $missingSteps
            unexpected_steps = $unexpectedSteps
            input_count = $inputRecords.Count
            stale_input_count = $staleInputs.Count
            stale_inputs = @($staleInputs | Select-Object -First 30)
            duplicate_inputs = @($duplicatePaths | Select-Object -First 30)
            missing_inputs = @($missingPaths | Select-Object -First 30)
            unexpected_inputs = @($unexpectedPaths | Select-Object -First 30)
            fingerprint_matches = [string]$clinical.source_fingerprint_sha256 -eq $calculatedFingerprint
        })
    }
    catch {
        Add-Check "clinical_gate" $false "Latest G1 clinical evidence cannot be parsed." $_.Exception.Message
    }
}

$approvalPath = Join-Path $AcceptanceRoot "lock-approval.json"
$dependencyInputs = @(
    @((Join-Path $DesktopRoot "package-lock.json"), "package_lock_sha256", "package-lock.json"),
    @((Join-Path $DesktopRoot "src-tauri\Cargo.lock"), "cargo_lock_sha256", "Cargo.lock"),
    @((Join-Path $WorkspaceRoot "backend_api\requirements-windows-build.txt"), "python_build_requirements_sha256", "Python build requirements"),
    @((Join-Path $WorkspaceRoot "EndoscopyAI_Software\requirements-lock-win-py310.txt"), "python_legacy_lock_sha256", "Python legacy lock"),
    @((Join-Path $WorkspaceRoot "backend_api\requirements-tauri-backend-win-py310.txt"), "python_runtime_lock_sha256", "Python runtime lock"),
    @((Join-Path $AcceptanceRoot "python-wheelhouse-manifest.json"), "python_wheelhouse_manifest_sha256", "Python wheelhouse manifest")
)
if (-not (Test-Path -LiteralPath $approvalPath -PathType Leaf)) {
    Add-Check "dependency_approval" $false "Dependency approval record is missing."
}
else {
    try {
        Assert-NoReparsePoints $approvalPath $AcceptanceRoot "Dependency approval record"
        $approval = Get-Content -LiteralPath $approvalPath -Encoding UTF8 -Raw | ConvertFrom-Json
        $dependencyMismatches = New-Object Collections.Generic.List[string]
        foreach ($input in $dependencyInputs) {
            if (-not (Test-Path -LiteralPath $input[0] -PathType Leaf)) {
                $dependencyMismatches.Add("$($input[2]) is missing")
                continue
            }
            $approvedHash = [string]$approval.($input[1])
            $actualHash = (Get-FileHash -LiteralPath $input[0] -Algorithm SHA256).Hash
            if ($approvedHash -notmatch "^[0-9A-Fa-f]{64}$" -or $actualHash -ne $approvedHash) {
                $dependencyMismatches.Add("$($input[2]) differs from approval")
            }
        }
        $approvalInWindow = $false
        try {
            $reviewedAt = [DateTimeOffset]::Parse([string]$approval.reviewed_at)
            $approvalInWindow = $reviewedAt -le [DateTimeOffset]::Now.AddMinutes(5) -and $reviewedAt -ge [DateTimeOffset]::Now.AddDays(-14)
        }
        catch {
            $dependencyMismatches.Add("reviewed_at is invalid")
        }
        if (-not $approvalInWindow) { $dependencyMismatches.Add("approval is outside the 14-day release window") }
        if ([string]$approval.status -ne "approved") { $dependencyMismatches.Add("approval status is not approved") }
        $strictDependencyPassed = $false
        $strictDependencyError = $null
        try {
            $verifyParameters = @{ DesktopRoot = $DesktopRoot }
            if ($Python) { $verifyParameters.Python = $Python }
            & (Join-Path $PSScriptRoot "verify_dependency_lock_approval.ps1") @verifyParameters | Out-Null
            $strictDependencyPassed = $true
        }
        catch {
            $strictDependencyError = $_.Exception.Message
        }
        $dependencyPassed = $dependencyMismatches.Count -eq 0 -and $strictDependencyPassed
        $dependencySummary = if ($dependencyPassed) {
            "Dependency locks match a current explicit human approval."
        } else {
            "Dependency locks require explicit human re-review."
        }
        Add-Check "dependency_approval" $dependencyPassed $dependencySummary ([ordered]@{
            reviewer = [string]$approval.reviewer
            reviewed_at = [string]$approval.reviewed_at
            mismatches = @($dependencyMismatches)
            strict_verifier_passed = $strictDependencyPassed
            strict_verifier_error = $strictDependencyError
            pending_snapshot = "acceptance/lock-review-pending-current.json"
        })
    }
    catch {
        Add-Check "dependency_approval" $false "Dependency approval record cannot be parsed." $_.Exception.Message
    }
}

$contaminantPath = "C:\ProgramData\Synaptics\Synaptics.exe"
$contaminantExists = Test-Path -LiteralPath $contaminantPath -PathType Leaf
$contaminantHash = if ($contaminantExists) { (Get-FileHash -LiteralPath $contaminantPath -Algorithm SHA256).Hash } else { $null }
$cleanHostSummary = if ($contaminantExists) {
    "Known build-host contaminant is present; release must be built on a clean Windows host."
} else {
    "Known build-host contaminant was not found."
}
Add-Check "clean_build_host" (-not $contaminantExists) $cleanHostSummary ([ordered]@{
    indicator = "ProgramData/Synaptics/Synaptics.exe"
    present = $contaminantExists
    sha256 = $contaminantHash
})

$deliveryRoot = Join-Path $DesktopRoot "release\windows-installer"
if (Test-Path -LiteralPath $deliveryRoot -PathType Container) {
    Assert-NoReparsePoints $deliveryRoot $DesktopRoot "Dedicated delivery directory"
}
$installers = if (Test-Path -LiteralPath $deliveryRoot -PathType Container) {
    @(Get-ChildItem -LiteralPath $deliveryRoot -File | Where-Object { $_.Extension -in @(".exe", ".msi") })
} else { @() }
$deliverySummary = if ($installers.Count -eq 1) {
    "Dedicated delivery directory contains exactly one installer."
} else {
    "Dedicated delivery directory must contain exactly one installer."
}
Add-Check "dedicated_delivery" ($installers.Count -eq 1) $deliverySummary ([ordered]@{
    installer_count = $installers.Count
    installers = @($installers | ForEach-Object {
        [ordered]@{ name = $_.Name; bytes = $_.Length; sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash }
    })
})

$candidatePath = Join-Path $AcceptanceRoot "release-candidate.json"
if (-not (Test-Path -LiteralPath $candidatePath -PathType Leaf)) {
    Add-Check "release_candidate" $false "Release candidate manifest is missing."
    Add-Check "candidate_freshness" $false "Candidate freshness cannot be checked without a manifest."
}
else {
    try {
        Assert-NoReparsePoints $candidatePath $AcceptanceRoot "Release candidate manifest"
        $candidate = Get-Content -LiteralPath $candidatePath -Encoding UTF8 -Raw | ConvertFrom-Json
        $rootDelivery = $candidate.root_delivery
        $candidateInstallerMatches = $installers.Count -eq 1 -and
            $installers[0].Name -eq [string]$rootDelivery.file_name -and
            $installers[0].Length -eq [long]$rootDelivery.bytes -and
            (Get-FileHash -LiteralPath $installers[0].FullName -Algorithm SHA256).Hash -eq [string]$rootDelivery.sha256
        $candidateSummary = if ($candidateInstallerMatches) {
            "Release candidate manifest matches the delivered installer."
        } else {
            "Release candidate manifest is missing, stale, or does not match the delivered installer."
        }
        Add-Check "release_candidate" $candidateInstallerMatches $candidateSummary ([ordered]@{
            build_id = [string]$candidate.build_id
            generated_at = [string]$candidate.generated_at
            delivered_installer_matches = $candidateInstallerMatches
        })

        $freshnessOutput = Join-Path $AcceptanceRoot "release-candidate-freshness-current.json"
        try {
            & (Join-Path $PSScriptRoot "test_release_candidate_freshness.ps1") `
                -DesktopRoot $DesktopRoot `
                -CandidateManifest $candidatePath `
                -DeliveryRoot $deliveryRoot `
                -OutputFile $freshnessOutput `
                -CriticalOnly | Out-Null
            Add-Check "candidate_freshness" $true "Release candidate critical source bindings match the current source." ([ordered]@{
                evidence = "acceptance/release-candidate-freshness-current.json"
            })
        }
        catch {
            Add-Check "candidate_freshness" $false "Existing release candidate is stale and must be rebuilt after approval." $_.Exception.Message
        }
    }
    catch {
        Add-Check "release_candidate" $false "Release candidate manifest cannot be parsed." $_.Exception.Message
        Add-Check "candidate_freshness" $false "Candidate freshness could not be evaluated." $_.Exception.Message
    }
}

$cleanEvidencePath = Join-Path $AcceptanceRoot "evidence.json"
$cleanEvidenceExists = Test-Path -LiteralPath $cleanEvidencePath -PathType Leaf
$cleanEvidenceCurrent = $false
$cleanEvidenceDetails = [ordered]@{
    path = "acceptance/evidence.json"
    exists = $cleanEvidenceExists
    strict_verifier = "scripts/verify_release_evidence.ps1"
}
if ($cleanEvidenceExists) {
    try {
        Assert-NoReparsePoints $cleanEvidencePath $AcceptanceRoot "Clean Windows evidence"
        & (Join-Path $PSScriptRoot "verify_release_evidence.ps1") `
            -DesktopRoot $DesktopRoot `
            -EvidenceFile $cleanEvidencePath | Out-Null
        $cleanEvidenceCurrent = $true
        $cleanEvidenceDetails.strict_verifier_passed = $true
    }
    catch {
        $cleanEvidenceDetails.strict_verifier_passed = $false
        $cleanEvidenceDetails.strict_verifier_error = $_.Exception.Message
    }
}
$cleanEvidenceSummary = if ($cleanEvidenceCurrent) {
    "Current candidate has matching passed clean-Windows acceptance evidence."
} else {
    "Current candidate has no matching passed clean-Windows acceptance evidence."
}
Add-Check "clean_windows_evidence" $cleanEvidenceCurrent $cleanEvidenceSummary $cleanEvidenceDetails

$bindingPaths = New-Object Collections.Generic.List[string]
foreach ($path in @(
    $PSCommandPath,
    (Join-Path $PSScriptRoot "verify_release_readiness_preflight.ps1"),
    (Join-Path $PSScriptRoot "verify_dependency_lock_approval.ps1"),
    (Join-Path $PSScriptRoot "verify_release_evidence.ps1"),
    (Join-Path $PSScriptRoot "test_release_candidate_freshness.ps1"),
    $approvalPath,
    $candidatePath,
    $cleanEvidencePath,
    $(if ($clinicalCandidate) { $clinicalCandidate.File.FullName } else { $null })
)) {
    if ($path -and (Test-Path -LiteralPath $path -PathType Leaf)) { $bindingPaths.Add([IO.Path]::GetFullPath($path)) }
}
foreach ($input in $dependencyInputs) {
    if (Test-Path -LiteralPath $input[0] -PathType Leaf) { $bindingPaths.Add([IO.Path]::GetFullPath($input[0])) }
}
if ($clinicalCandidate) {
    foreach ($record in @($clinicalCandidate.Data.input_hashes)) {
        $resolvedClinicalInput = Resolve-SafeWorkspacePath ([string]$record.path)
        if ($resolvedClinicalInput -and (Test-Path -LiteralPath $resolvedClinicalInput -PathType Leaf)) {
            $bindingPaths.Add([IO.Path]::GetFullPath($resolvedClinicalInput))
        }
    }
}
foreach ($installer in $installers) { $bindingPaths.Add([IO.Path]::GetFullPath($installer.FullName)) }
$inputBindings = @($bindingPaths | Select-Object -Unique | Sort-Object | ForEach-Object {
    Assert-NoReparsePoints $_ $WorkspaceRoot "Release preflight input"
    $item = Get-Item -LiteralPath $_
    [ordered]@{
        path = $_.Substring($WorkspaceRoot.Length).TrimStart('\').Replace('\', '/')
        bytes = $item.Length
        sha256 = (Get-FileHash -LiteralPath $_ -Algorithm SHA256).Hash
    }
})
$generatedAt = [DateTimeOffset]::Now
$readinessStatus = if ($blockers.Count -eq 0) { "ready" } else { "blocked" }
$nextAction = if ($blockers.Count -eq 0) {
    "Run the clean-Windows G2 release gate."
} else {
    "Resolve every listed blocker before building or distributing a release candidate."
}
$result = [ordered]@{
    schema_version = 2
    status = $readinessStatus
    is_release_approval = $false
    generated_at = $generatedAt.ToString("o")
    valid_until = $generatedAt.AddMinutes(15).ToString("o")
    purpose = "Read-only G2 release preflight. This report does not build, install, approve dependencies, or modify the running application."
    input_bindings = $inputBindings
    input_binding_count = $inputBindings.Count
    checks = @($checks | ForEach-Object { $_ })
    blocker_count = $blockers.Count
    blockers = @($blockers | ForEach-Object { $_ })
    next_action = $nextAction
}
$parent = Split-Path -Parent $OutputFile
if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
    New-Item -ItemType Directory -Path $parent | Out-Null
}
Assert-NoReparsePoints $parent $AcceptanceRoot "Release readiness output directory"
if (Test-Path -LiteralPath $OutputFile) {
    Assert-NoReparsePoints $OutputFile $AcceptanceRoot "Release readiness output file"
}
$temporaryOutput = Join-Path $parent (".{0}.{1}.tmp" -f [IO.Path]::GetFileName($OutputFile), [Guid]::NewGuid().ToString("N"))
$backupOutput = Join-Path $parent (".{0}.{1}.bak" -f [IO.Path]::GetFileName($OutputFile), [Guid]::NewGuid().ToString("N"))
try {
    $result | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $temporaryOutput -Encoding UTF8
    Assert-NoReparsePoints $temporaryOutput $AcceptanceRoot "Release readiness temporary output"
    if (Test-Path -LiteralPath $OutputFile -PathType Leaf) {
        [IO.File]::Replace($temporaryOutput, $OutputFile, $backupOutput, $true)
    } else {
        [IO.File]::Move($temporaryOutput, $OutputFile)
    }
}
finally {
    if (Test-Path -LiteralPath $temporaryOutput -PathType Leaf) { Remove-Item -LiteralPath $temporaryOutput -Force }
    if (Test-Path -LiteralPath $backupOutput -PathType Leaf) { Remove-Item -LiteralPath $backupOutput -Force }
}
Write-Host "Release readiness preflight: $($result.status)" -ForegroundColor $(if ($blockers.Count -eq 0) { "Green" } else { "Yellow" })
Write-Host "Evidence: $OutputFile"
if ($blockers.Count -gt 0) {
    Write-Host "Blockers: $($blockers -join ', ')" -ForegroundColor Yellow
    exit 2
}
