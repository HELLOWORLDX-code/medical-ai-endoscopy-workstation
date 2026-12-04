param(
    [string]$Python = "",
    [switch]$NoBootstrap,
    [string]$OcrTestImage = "",
    [string[]]$OcrValidationSources = @(),
    [string]$InferenceTestImage = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root
$ProductName = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String("5paw55aG5raI5YyW5YaF6ZWcQUnlt6XkvZznq5k="))
$ProductExeName = "$ProductName.exe"
$BuildManifestName = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String("5p6E5bu65riF5Y2VLmpzb24=")
)

function Get-RelativeBuildPath {
    param([string]$BasePath, [string]$TargetPath)
    $BaseFull = [System.IO.Path]::GetFullPath($BasePath).TrimEnd('\') + '\'
    $TargetFull = [System.IO.Path]::GetFullPath($TargetPath)
    $BaseUri = New-Object System.Uri($BaseFull)
    $TargetUri = New-Object System.Uri($TargetFull)
    return [System.Uri]::UnescapeDataString(
        $BaseUri.MakeRelativeUri($TargetUri).ToString()
    ).Replace('/', '\')
}

function Get-TrackedSourceHashes {
    $TrackedSources = [System.Collections.Generic.List[System.IO.FileInfo]]::new()
    foreach ($Relative in @(
        "main.py",
        "requirements.txt",
        "requirements-lock-win-py310.txt",
        "build_exe.ps1"
    )) {
        $TrackedSources.Add((Get-Item -LiteralPath (Join-Path $Root $Relative)))
    }
    foreach ($Folder in @("core", "ui", "configs", "scripts", "runtime_hooks")) {
        Get-ChildItem -LiteralPath (Join-Path $Root $Folder) -Recurse -File |
            Where-Object { $_.Extension -in @(".py", ".json") } |
            ForEach-Object { $TrackedSources.Add($_) }
    }
    $Hashes = [ordered]@{}
    foreach ($Source in ($TrackedSources | Sort-Object FullName -Unique)) {
        $RelativePath = Get-RelativeBuildPath -BasePath $Root -TargetPath $Source.FullName
        $Hashes[$RelativePath] = (Get-FileHash -LiteralPath $Source.FullName -Algorithm SHA256).Hash
    }
    return $Hashes
}

function Assert-SourceSnapshot {
    param([System.Collections.IDictionary]$Expected)
    $Current = Get-TrackedSourceHashes
    if ($Current.Count -ne $Expected.Count) {
        throw "Source files changed during the EXE build; discard this candidate and rebuild."
    }
    foreach ($Path in $Expected.Keys) {
        if (-not $Current.Contains($Path) -or $Current[$Path] -ne $Expected[$Path]) {
            throw "Source changed during the EXE build: $Path. Discard this candidate and rebuild."
        }
    }
}

function Assert-NoKnownSynapticsFileInfector {
    $IndicatorFile = "C:\ProgramData\Synaptics\Synaptics.exe"
    $RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
    $RunName = "Synaptics Pointing Device Driver"
    $Indicators = [System.Collections.Generic.List[string]]::new()
    if (Get-Process -Name "Synaptics" -ErrorAction SilentlyContinue) {
        $Indicators.Add("运行中的 Synaptics.exe")
    }
    if (Test-Path -LiteralPath $IndicatorFile -PathType Leaf) {
        $Indicators.Add($IndicatorFile)
    }
    $RunProperties = Get-ItemProperty -LiteralPath $RunKey -ErrorAction SilentlyContinue
    $RunValue = if ($RunProperties) { $RunProperties.$RunName } else { "" }
    if ([string]$RunValue -match '\\ProgramData\\Synaptics\\Synaptics\.exe') {
        $Indicators.Add("当前用户 Synaptics 恶意启动项")
    }
    foreach ($ScanRoot in @(
        (Join-Path $Root ".build"),
        (Join-Path $Root ".venv"),
        (Join-Path $Root "dist"),
        (Join-Path $Root "dist_pyinstaller")
    )) {
        if (-not (Test-Path -LiteralPath $ScanRoot -PathType Container)) {
            continue
        }
        foreach ($Executable in (Get-ChildItem -LiteralPath $ScanRoot -Recurse -File -Filter "*.exe" -Force -ErrorAction SilentlyContinue)) {
            $VersionInfo = $Executable.VersionInfo
            if ([string]$VersionInfo.FileDescription -match '^Synaptics Pointing Device Driver') {
                $Indicators.Add($Executable.FullName)
            }
        }
    }
    if ($Indicators.Count -gt 0) {
        $Evidence = ($Indicators | Sort-Object -Unique) -join "；"
        throw "检测到会改写 EXE 的 Synaptics 文件感染器或受感染构建文件，禁止构建：$Evidence"
    }
}

Assert-NoKnownSynapticsFileInfector

$env:YOLO_CONFIG_DIR = Join-Path $Root "logs\ultralytics_build"
$env:YOLO_AUTOINSTALL = "false"
$env:YOLO_VERBOSE = "false"
New-Item -ItemType Directory -Force -Path $env:YOLO_CONFIG_DIR | Out-Null
$BuildRoot = Join-Path $Root "build_pyinstaller"
New-Item -ItemType Directory -Force -Path $BuildRoot | Out-Null

$ExplicitPython = [bool]$Python
if (-not $Python) {
    $VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $VenvPython)) {
        if ($NoBootstrap) {
            throw "Local Python 3.10 build environment is missing: $VenvPython"
        }
        try {
            & py -3.10 -m venv (Join-Path $Root ".venv")
        }
        catch {
            throw "Python 3.10 is required. Install Python 3.10 x64 with the Windows py launcher."
        }
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to create the Python 3.10 build environment."
        }
    }
    $Python = $VenvPython
}

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python executable was not found: $Python"
}
& $Python -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 10) else 2)"
if ($LASTEXITCODE -ne 0) {
    $ActualPython = & $Python -c "import sys; print(sys.version.split()[0])"
    throw "OCR release builds require Python 3.10.x (officially tested: 3.10.18); found $ActualPython."
}

$Required = @(
    "models\endoscopy_multiclass_current_best.pt",
    "models\endoscopy_polyp_specialist_v23.pt",
    "models\endoscopy_multiclass_v15_recovered_candidate.pt",
    "scripts\endoscopy_v24_ensemble_runtime.py",
    "configs\medical_rules.json",
    "ocr_models\ocr_model_manifest.json",
    "ocr_models\PP-OCRv5_mobile_det\config.json",
    "ocr_models\PP-OCRv5_mobile_det\inference.json",
    "ocr_models\PP-OCRv5_mobile_det\inference.pdiparams",
    "ocr_models\PP-OCRv5_mobile_det\inference.yml",
    "ocr_models\PP-OCRv5_mobile_rec\config.json",
    "ocr_models\PP-OCRv5_mobile_rec\inference.json",
    "ocr_models\PP-OCRv5_mobile_rec\inference.pdiparams",
    "ocr_models\PP-OCRv5_mobile_rec\inference.yml"
)
foreach ($Relative in $Required) {
    $Path = Join-Path $Root $Relative
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Missing build asset: $Path"
    }
}

$RequirementCheck = @'
import importlib.metadata as metadata
import sys
from pathlib import Path
from packaging.requirements import Requirement

problems = []
for raw_line in Path("requirements.txt").read_text(encoding="utf-8").splitlines():
    line = raw_line.strip()
    if not line or line.startswith("#"):
        continue
    requirement = Requirement(line)
    try:
        actual = metadata.version(requirement.name)
    except metadata.PackageNotFoundError:
        problems.append(f"{requirement.name}=missing")
        continue
    if not requirement.specifier.contains(actual, prereleases=True):
        problems.append(f"{requirement.name}={actual} expected {requirement.specifier}")
for module in ("torch", "cv2", "ultralytics", "PyQt5", "PyInstaller", "paddle", "paddleocr", "paddlex", "fitz"):
    try:
        __import__(module)
    except Exception as exc:
        problems.append(f"import {module}: {type(exc).__name__}")
if problems:
    print("\n".join(problems))
    sys.exit(2)
'@

$RequirementCheckPath = Join-Path $BuildRoot "requirement_check.py"
Set-Content -LiteralPath $RequirementCheckPath -Value $RequirementCheck -Encoding UTF8
$DependencyOutput = & $Python $RequirementCheckPath
$DependenciesReady = $LASTEXITCODE -eq 0
if (-not $DependenciesReady) {
    if ($DependencyOutput) {
        $DependencyOutput | ForEach-Object { Write-Host $_ -ForegroundColor Yellow }
    }
    if ($NoBootstrap -or $ExplicitPython) {
        throw "Build dependencies do not match the pinned requirements.txt environment."
    }
    & $Python -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to upgrade pip."
    }
    $LockFile = Join-Path $Root "requirements-lock-win-py310.txt"
    if (-not (Test-Path -LiteralPath $LockFile -PathType Leaf)) {
        throw "Windows Python 3.10 dependency lock file is missing."
    }
    & $Python -m pip install --upgrade -r $LockFile
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to install the pinned build dependencies."
    }
    & $Python -m pip check
    if ($LASTEXITCODE -ne 0) {
        throw "Pinned build environment has dependency conflicts."
    }
    & $Python $RequirementCheckPath
    if ($LASTEXITCODE -ne 0) {
        throw "Build dependencies remain inconsistent after installation."
    }
}

& powershell.exe -NoProfile -ExecutionPolicy Bypass -File `
    (Join-Path $Root "scripts\run_release_tests.ps1") -Python $Python
if ($LASTEXITCODE -ne 0) {
    throw "Release tests failed; packaging is blocked."
}

$RequestedOcrValidationSources = @($OcrValidationSources | Where-Object { $_ -and $_.Trim() })
if ($OcrTestImage) {
    $RequestedOcrValidationSources += $OcrTestImage
}
if ($RequestedOcrValidationSources.Count -eq 0) {
    throw "OCR release packaging requires -OcrValidationSources with at least 4 real Chinese report images and 1 real PDF; no sample set was supplied."
}
foreach ($Source in $RequestedOcrValidationSources) {
    if (-not (Test-Path -LiteralPath $Source)) {
        throw "OCR release sample does not exist: $Source"
    }
}
$OcrReleaseValidationPath = Join-Path $BuildRoot "ocr_release_source_validation.json"
$OcrReleaseValidator = Join-Path $Root "scripts\validate_ocr_release.py"
$OcrReleaseValidatorArgs = @($OcrReleaseValidator) + @($RequestedOcrValidationSources) + @(
    "--minimum-report-images", "4",
    "--minimum-pdfs", "1",
    "--minimum-distinct-results", "4",
    "--output", $OcrReleaseValidationPath
)
Write-Host "Running mandatory multi-sample OCR release gate..." -ForegroundColor Cyan
& $Python @OcrReleaseValidatorArgs
if ($LASTEXITCODE -ne 0) {
    throw "Mandatory multi-sample OCR source validation failed; packaging is blocked."
}
$OcrReleaseValidation = Get-Content -LiteralPath $OcrReleaseValidationPath -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $OcrReleaseValidation.ok) {
    throw "Mandatory multi-sample OCR source validation did not satisfy the release gate."
}
$OcrReleaseSources = @($OcrReleaseValidation.records | ForEach-Object { [string]$_.source })

$SelfTestCode = @'
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import torch
from core.ocr_engine import self_test

sample = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None
result = self_test(sample)
print(json.dumps(result, ensure_ascii=False))
sys.exit(0 if result.get("ok") else 2)
'@
Write-Host "Running pre-build OCR inference self-test..." -ForegroundColor Cyan
$SelfTestPath = Join-Path $BuildRoot "ocr_prebuild_self_test.py"
Set-Content -LiteralPath $SelfTestPath -Value $SelfTestCode -Encoding UTF8
$PreBuildOcrSample = if ($OcrTestImage) { $OcrTestImage } else { [string]$OcrReleaseSources[0] }
$PreBuildResult = & $Python $SelfTestPath $PreBuildOcrSample
$PreBuildExitCode = $LASTEXITCODE
if ($PreBuildResult) {
    $PreBuildResult | ForEach-Object { Write-Host $_ }
}
if ($PreBuildExitCode -ne 0) {
    throw "Pre-build OCR inference self-test failed; packaging is blocked."
}

$PreBuildSourceHashes = Get-TrackedSourceHashes

$TempDist = Join-Path $Root "dist_pyinstaller"

$OcrRuntimeHook = Join-Path $BuildRoot "ocr_release_self_test_hook.py"
$OcrRuntimeHookSource = @'
import json
import os
from pathlib import Path
import time

if os.environ.get("ENDOSCOPY_AI_OCR_SELF_TEST") == "1":
    # Consume the mode before Paddle can spawn Windows worker processes.
    # Children inherit the cleaned environment and cannot recursively self-test.
    os.environ.pop("ENDOSCOPY_AI_OCR_SELF_TEST", None)
    destination = Path(os.environ.pop("ENDOSCOPY_AI_OCR_SELF_TEST_RESULT"))
    sample = os.environ.pop("ENDOSCOPY_AI_OCR_SELF_TEST_IMAGE", "") or None
    started = time.perf_counter()
    try:
        from core.ocr_engine import self_test
        result = self_test(sample)
    except Exception as exc:
        result = {
            "ok": False,
            "code": "OCR_PACKAGED_SELF_TEST_CRASH",
            "stage": "packaged-runtime",
            "message": "Packaged OCR self-test process failed.",
            "details": {"exception_type": type(exc).__name__},
        }
    result.setdefault("details", {})["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    raise SystemExit(0 if result.get("ok") else 2)

if os.environ.get("ENDOSCOPY_AI_IMAGE_SELF_TEST") == "1":
    os.environ.pop("ENDOSCOPY_AI_IMAGE_SELF_TEST", None)
    destination = Path(os.environ.pop("ENDOSCOPY_AI_IMAGE_SELF_TEST_RESULT"))
    sample = os.environ.pop("ENDOSCOPY_AI_IMAGE_SELF_TEST_IMAGE", "") or ""
    started = time.perf_counter()
    try:
        from core.inference_engine import analyze_image
        result = analyze_image(sample, use_gpu=False, imgsz=768)
        execution = result.get("model_execution") or {}
        required_models = {
            "current_best",
            "polyp_specialist_v23",
            "v15_residue_specialist",
        }
        produced_files = [result.get("json_path"), result.get("report_path")]
        ok = (
            execution.get("attempted") is True
            and required_models.issubset(set(execution.get("models") or []))
            and all(path and Path(path).is_file() for path in produced_files)
            and not result.get("error")
        )
        summary = {
            "ok": ok,
            "status": result.get("status"),
            "model_execution": execution,
            "json_path": result.get("json_path"),
            "report_path": result.get("report_path"),
            "annotated_image": result.get("annotated_image"),
            "error": result.get("error", ""),
            "elapsed_seconds": round(time.perf_counter() - started, 3),
        }
    except Exception as exc:
        summary = {
            "ok": False,
            "status": "ERROR",
            "error": type(exc).__name__,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
        }
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    raise SystemExit(0 if summary.get("ok") else 2)
'@
Set-Content -LiteralPath $OcrRuntimeHook -Value $OcrRuntimeHookSource -Encoding UTF8

$MetadataCode = @'
import importlib.metadata as metadata
import json
import paddlex
from packaging.utils import canonicalize_name

dependency_specs = getattr(paddlex.utils.deps, "DEP_SPECS", None)
if dependency_specs is None:
    raise RuntimeError("Pinned PaddleX does not expose DEP_SPECS required by the official packaging flow.")
installed = {}
for distribution in metadata.distributions():
    name = distribution.metadata.get("Name")
    if name:
        installed[canonicalize_name(name)] = name
required = {canonicalize_name(name) for name in dependency_specs.keys()}
required.update(canonicalize_name(name) for name in (
    "paddleocr", "paddlepaddle", "paddlex", "opencv-python", "opencv-contrib-python"
))
print("\n".join(sorted(installed[name] for name in required if name in installed)))
'@
$MetadataPath = Join-Path $BuildRoot "paddlex_metadata.py"
Set-Content -LiteralPath $MetadataPath -Value $MetadataCode -Encoding UTF8
$MetadataNames = @(& $Python $MetadataPath | Where-Object { $_ -and $_.Trim() })
if ($LASTEXITCODE -ne 0 -or $MetadataNames.Count -eq 0) {
    throw "Failed to enumerate PaddleX package metadata for PyInstaller."
}
$PaddleArgs = @(
    "--collect-data", "paddlex",
    "--collect-binaries", "paddle",
    "--collect-all", "paddleocr",
    "--hidden-import", "fitz"
)
foreach ($MetadataName in $MetadataNames) {
    $PaddleArgs += @("--copy-metadata", $MetadataName)
}

& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name EndoscopyAI `
    --workpath $BuildRoot `
    --distpath $TempDist `
    --specpath $BuildRoot `
    --hidden-import ultralytics `
    --hidden-import torch `
    --hidden-import cv2 `
    --runtime-hook (Join-Path $Root "runtime_hooks\preload_torch.py") `
    --runtime-hook $OcrRuntimeHook `
    $PaddleArgs `
    main.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

$Candidate = Join-Path $TempDist "EndoscopyAI"
if (-not (Test-Path -LiteralPath $Candidate)) {
    throw "PyInstaller candidate directory was not found: $Candidate"
}
$OriginalExe = Join-Path $Candidate "EndoscopyAI.exe"
$CandidateExe = Join-Path $Candidate $ProductExeName
if (-not (Test-Path -LiteralPath $OriginalExe)) {
    throw "PyInstaller candidate EXE was not found: $OriginalExe"
}
Rename-Item -LiteralPath $OriginalExe -NewName $ProductExeName

foreach ($Folder in @("models", "configs", "scripts", "review_reports", "docs", "ocr_models")) {
    Copy-Item -LiteralPath (Join-Path $Root $Folder) -Destination (Join-Path $Candidate $Folder) -Recurse
}
Copy-Item -LiteralPath (Join-Path $Root "README.md") -Destination $Candidate
Get-ChildItem -LiteralPath $Root -Filter "README_*.txt" |
    Copy-Item -Destination $Candidate
$ReleasePath = Join-Path $Root "版本与验证信息.txt"
if (Test-Path -LiteralPath $ReleasePath) {
    Copy-Item -LiteralPath $ReleasePath -Destination $Candidate
}
New-Item -ItemType Directory -Force -Path (Join-Path $Candidate "outputs") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Candidate "logs") | Out-Null

Write-Host "Running packaged EXE OCR release gate for every validated report..." -ForegroundColor Cyan
$PostDataRoot = Join-Path $BuildRoot "ocr_post_self_test_data"
New-Item -ItemType Directory -Force -Path $PostDataRoot | Out-Null
$OldSelfTestMode = $env:ENDOSCOPY_AI_OCR_SELF_TEST
$OldSelfTestResult = $env:ENDOSCOPY_AI_OCR_SELF_TEST_RESULT
$OldSelfTestImage = $env:ENDOSCOPY_AI_OCR_SELF_TEST_IMAGE
$OldDataRoot = $env:ENDOSCOPY_AI_DATA_DIR
try {
    $OcrPackagedRecords = @()
    $OcrSampleIndex = 0
    foreach ($OcrSample in $OcrReleaseSources) {
        $OcrSampleIndex++
        $PostResultPath = Join-Path $BuildRoot ("ocr_post_self_test_{0:D2}.json" -f $OcrSampleIndex)
        $env:ENDOSCOPY_AI_OCR_SELF_TEST = "1"
        $env:ENDOSCOPY_AI_OCR_SELF_TEST_RESULT = $PostResultPath
        $env:ENDOSCOPY_AI_OCR_SELF_TEST_IMAGE = $OcrSample
        $env:ENDOSCOPY_AI_DATA_DIR = $PostDataRoot
        $Process = Start-Process -FilePath $CandidateExe -PassThru -Wait -WindowStyle Hidden
        if (-not (Test-Path -LiteralPath $PostResultPath)) {
            throw "Packaged OCR self-test did not produce a result file for $OcrSample (exit code $($Process.ExitCode))."
        }
        $PostResult = Get-Content -LiteralPath $PostResultPath -Encoding UTF8 -Raw | ConvertFrom-Json
        if ($Process.ExitCode -ne 0 -or -not $PostResult.ok -or [int]$PostResult.details.chinese_character_count -le 0) {
            throw "Packaged OCR release validation failed for ${OcrSample}: $($PostResult.code) $($PostResult.message)"
        }
        $OcrPackagedRecords += [ordered]@{
            source = $OcrSample
            source_type = [System.IO.Path]::GetExtension($OcrSample).TrimStart('.').ToLowerInvariant()
            passed = $true
            recognized_text_length = [int]$PostResult.details.recognized_text_length
            chinese_character_count = [int]$PostResult.details.chinese_character_count
            result_path = $PostResultPath
        }
    }
}
finally {
    if ($null -eq $OldSelfTestMode) { Remove-Item Env:ENDOSCOPY_AI_OCR_SELF_TEST -ErrorAction SilentlyContinue } else { $env:ENDOSCOPY_AI_OCR_SELF_TEST = $OldSelfTestMode }
    if ($null -eq $OldSelfTestResult) { Remove-Item Env:ENDOSCOPY_AI_OCR_SELF_TEST_RESULT -ErrorAction SilentlyContinue } else { $env:ENDOSCOPY_AI_OCR_SELF_TEST_RESULT = $OldSelfTestResult }
    if ($null -eq $OldSelfTestImage) { Remove-Item Env:ENDOSCOPY_AI_OCR_SELF_TEST_IMAGE -ErrorAction SilentlyContinue } else { $env:ENDOSCOPY_AI_OCR_SELF_TEST_IMAGE = $OldSelfTestImage }
    if ($null -eq $OldDataRoot) { Remove-Item Env:ENDOSCOPY_AI_DATA_DIR -ErrorAction SilentlyContinue } else { $env:ENDOSCOPY_AI_DATA_DIR = $OldDataRoot }
}

if (-not $InferenceTestImage) {
    $InferenceTestImage = Join-Path $BuildRoot "synthetic_endoscopy_runtime_probe.png"
    $SyntheticProbeCode = @'
from pathlib import Path
import sys
import numpy as np
from PIL import Image

rng = np.random.default_rng(20260711)
height, width = 576, 720
image = np.empty((height, width, 3), dtype=np.uint8)
image[:, :, 0] = rng.integers(35, 95, size=(height, width), dtype=np.uint8)
image[:, :, 1] = rng.integers(45, 125, size=(height, width), dtype=np.uint8)
image[:, :, 2] = rng.integers(125, 225, size=(height, width), dtype=np.uint8)
yy, xx = np.ogrid[:height, :width]
mask = ((xx - width / 2) / (width * 0.48)) ** 2 + ((yy - height / 2) / (height * 0.48)) ** 2 > 1
image[mask] //= 3
Image.fromarray(image, "RGB").save(Path(sys.argv[1]))
'@
    $SyntheticProbePath = Join-Path $BuildRoot "create_synthetic_probe.py"
    Set-Content -LiteralPath $SyntheticProbePath -Value $SyntheticProbeCode -Encoding UTF8
    & $Python $SyntheticProbePath $InferenceTestImage
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create the packaged inference probe image."
    }
}
if (-not (Test-Path -LiteralPath $InferenceTestImage -PathType Leaf)) {
    throw "The packaged inference self-test image does not exist."
}
Write-Host "Running packaged EXE three-model inference self-test..." -ForegroundColor Cyan
$ImagePostResultPath = Join-Path $BuildRoot ("image_post_self_test_" + (Get-Date -Format "yyyyMMdd_HHmmss_fff") + ".json")
$OldImageSelfTestMode = $env:ENDOSCOPY_AI_IMAGE_SELF_TEST
$OldImageSelfTestResult = $env:ENDOSCOPY_AI_IMAGE_SELF_TEST_RESULT
$OldImageSelfTestImage = $env:ENDOSCOPY_AI_IMAGE_SELF_TEST_IMAGE
$OldYoloConfigDir = $env:YOLO_CONFIG_DIR
$OldYoloAutoinstall = $env:YOLO_AUTOINSTALL
$OldYoloVerbose = $env:YOLO_VERBOSE
try {
    Remove-Item Env:YOLO_CONFIG_DIR,Env:YOLO_AUTOINSTALL,Env:YOLO_VERBOSE -ErrorAction SilentlyContinue
    $env:ENDOSCOPY_AI_IMAGE_SELF_TEST = "1"
    $env:ENDOSCOPY_AI_IMAGE_SELF_TEST_RESULT = $ImagePostResultPath
    $env:ENDOSCOPY_AI_IMAGE_SELF_TEST_IMAGE = $InferenceTestImage
    $ImageProcess = Start-Process -FilePath $CandidateExe -PassThru -Wait -WindowStyle Hidden
    if (-not (Test-Path -LiteralPath $ImagePostResultPath)) {
        throw "Packaged image self-test did not produce a result file (exit code $($ImageProcess.ExitCode))."
    }
    $ImagePostResult = Get-Content -LiteralPath $ImagePostResultPath -Encoding UTF8 -Raw | ConvertFrom-Json
    Write-Host ($ImagePostResult | ConvertTo-Json -Depth 8)
    if ($ImageProcess.ExitCode -ne 0 -or -not $ImagePostResult.ok) {
        throw "Packaged three-model inference self-test failed: $($ImagePostResult.status) $($ImagePostResult.error)"
    }
}
finally {
    if ($null -eq $OldImageSelfTestMode) { Remove-Item Env:ENDOSCOPY_AI_IMAGE_SELF_TEST -ErrorAction SilentlyContinue } else { $env:ENDOSCOPY_AI_IMAGE_SELF_TEST = $OldImageSelfTestMode }
    if ($null -eq $OldImageSelfTestResult) { Remove-Item Env:ENDOSCOPY_AI_IMAGE_SELF_TEST_RESULT -ErrorAction SilentlyContinue } else { $env:ENDOSCOPY_AI_IMAGE_SELF_TEST_RESULT = $OldImageSelfTestResult }
    if ($null -eq $OldImageSelfTestImage) { Remove-Item Env:ENDOSCOPY_AI_IMAGE_SELF_TEST_IMAGE -ErrorAction SilentlyContinue } else { $env:ENDOSCOPY_AI_IMAGE_SELF_TEST_IMAGE = $OldImageSelfTestImage }
    if ($null -eq $OldYoloConfigDir) { Remove-Item Env:YOLO_CONFIG_DIR -ErrorAction SilentlyContinue } else { $env:YOLO_CONFIG_DIR = $OldYoloConfigDir }
    if ($null -eq $OldYoloAutoinstall) { Remove-Item Env:YOLO_AUTOINSTALL -ErrorAction SilentlyContinue } else { $env:YOLO_AUTOINSTALL = $OldYoloAutoinstall }
    if ($null -eq $OldYoloVerbose) { Remove-Item Env:YOLO_VERBOSE -ErrorAction SilentlyContinue } else { $env:YOLO_VERBOSE = $OldYoloVerbose }
}

Assert-SourceSnapshot -Expected $PreBuildSourceHashes

$FinalParent = Join-Path $Root "dist"
$Final = Join-Path $FinalParent $ProductName
New-Item -ItemType Directory -Force -Path $FinalParent | Out-Null
if (Test-Path -LiteralPath $Final) {
    $BackupName = $ProductName + "_backup_" + (Get-Date -Format "yyyyMMdd_HHmmss")
    $Backup = Join-Path $FinalParent $BackupName
    Move-Item -LiteralPath $Final -Destination $Backup
}
Copy-Item -LiteralPath $Candidate -Destination $Final -Recurse

$Exe = Join-Path $Final $ProductExeName
if (-not (Test-Path -LiteralPath $Exe)) {
    throw "Build passed self-test but the released EXE was not found: $Exe"
}

$DistHashes = [ordered]@{}
foreach ($File in (Get-ChildItem -LiteralPath $Final -Recurse -File | Sort-Object FullName)) {
    $RelativePath = Get-RelativeBuildPath -BasePath $Final -TargetPath $File.FullName
    $DistHashes[$RelativePath] = [ordered]@{
        size = [int64]$File.Length
        sha256 = (Get-FileHash -LiteralPath $File.FullName -Algorithm SHA256).Hash
    }
}
$BuildManifest = [ordered]@{
    schema_version = 1
    built_at_utc = [DateTime]::UtcNow.ToString("o")
    python_version = (& $Python -c "import sys; print(sys.version.split()[0])")
    ocr_release_gate = [ordered]@{
        source_sample_count = [int]$OcrReleaseValidation.sample_count
        source_passed_count = [int]$OcrReleaseValidation.passed_count
        source_report_image_count = [int]$OcrReleaseValidation.report_image_count
        source_pdf_count = [int]$OcrReleaseValidation.pdf_count
        source_distinct_result_count = [int]$OcrReleaseValidation.distinct_result_count
        packaged_sample_count = $OcrPackagedRecords.Count
        packaged_passed_count = $OcrPackagedRecords.Count
    }
    executable = $ProductExeName
    executable_sha256 = (Get-FileHash -LiteralPath $Exe -Algorithm SHA256).Hash
    source_hashes = $PreBuildSourceHashes
    dist_files = $DistHashes
}
$BuildManifestPath = Join-Path $Final $BuildManifestName
$BuildManifest | ConvertTo-Json -Depth 8 |
    Set-Content -LiteralPath $BuildManifestPath -Encoding UTF8

Write-Host ""
Write-Host "Build and OCR release checks completed:" -ForegroundColor Green
Write-Host $Exe -ForegroundColor Cyan
