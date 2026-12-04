[CmdletBinding()]
param(
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
if (-not $Python) { $Python = if ($env:WORKSTATION_BUILD_PYTHON) { $env:WORKSTATION_BUILD_PYTHON } else { "python" } }

# PyInstaller imports dependency metadata while analyzing hooks. Keep that
# analysis deterministic and prevent Ultralytics/Paddle helpers from changing
# the approved environment or reaching package indexes during a build.
$env:YOLO_AUTOINSTALL = "false"
$env:PIP_NO_INDEX = "1"
$env:PIP_DISABLE_PIP_VERSION_CHECK = "1"
$env:HF_HUB_OFFLINE = "1"
$DesktopRoot = Split-Path -Parent $PSScriptRoot
$WorkspaceRoot = Split-Path -Parent $DesktopRoot
$BackendRoot = Join-Path $WorkspaceRoot "backend_api"
$LegacyRoot = Join-Path $WorkspaceRoot "EndoscopyAI_Software"
$ReportRulesRoot = Join-Path $WorkspaceRoot "rules"
$ResourceRoot = Join-Path $DesktopRoot "src-tauri\resources\backend"
$TempRoot = Join-Path $DesktopRoot ".build\local-backend"
$StagingRoot = Join-Path $TempRoot ("staging-" + $PID + "-" + [Guid]::NewGuid().ToString("N"))
$UltralyticsConfigRoot = Join-Path $StagingRoot "ultralytics-config"
$StagedLegacyRoot = Join-Path $StagingRoot "EndoscopyAI_Software"
$StagedRulesRoot = Join-Path $StagingRoot "rules"
$OutputName = "medical-ai-local-backend"
$OutputFolder = Join-Path $ResourceRoot $OutputName

$pythonProbe = & $Python -c "import platform,sys; print(f'{sys.version_info.major}.{sys.version_info.minor}|{platform.architecture()[0]}')"
if ($LASTEXITCODE -ne 0 -or [string]$pythonProbe -ne "3.10|64bit") {
    throw "The packaged backend must be built with 64-bit Python 3.10; observed: $pythonProbe"
}
New-Item -ItemType Directory -Force -Path $UltralyticsConfigRoot | Out-Null
$env:YOLO_CONFIG_DIR = $UltralyticsConfigRoot
& $Python -c "import cv2, fastapi, fitz, paddleocr, torch, ultralytics, uvicorn; from docx import Document; from PIL import Image"
if ($LASTEXITCODE -ne 0) { throw "The isolated backend build environment is missing a required runtime dependency." }

foreach ($path in @($BackendRoot, $LegacyRoot, $ReportRulesRoot)) {
    if (-not (Test-Path -LiteralPath $path -PathType Container)) {
        throw "Required source directory is missing: $path"
    }
}
if (Test-Path -LiteralPath $OutputFolder) {
    throw "Refusing to overwrite an existing backend bundle: $OutputFolder. Archive or remove it only after verifying the previous package."
}

New-Item -ItemType Directory -Force -Path $TempRoot, $ResourceRoot, $StagedLegacyRoot, $StagedRulesRoot | Out-Null

# Build a strict resource allowlist. Never hand PyInstaller the complete legacy
# tree because it also contains local databases, patient media, logs, caches,
# virtual environments, and historical build products.
$legacyFiles = @(
    "core\__init__.py",
    "core\clinical_report.py",
    "core\exam_store.py",
    "core\data_protection.py",
    "core\fusion_engine.py",
    "core\inference_engine.py",
    "core\model_manager.py",
    "core\ocr_engine.py",
    "core\report_generator.py",
    "core\review_manager.py",
    "core\rule_engine.py",
    "core\safety_guard.py",
    "configs\app_config.json",
    "configs\medical_rules.json",
    "configs\model_config.json",
    "configs\threshold_config.json",
    "models\endoscopy_multiclass_current_best.pt",
    "models\endoscopy_polyp_specialist_v23.pt",
    "models\endoscopy_multiclass_v15_recovered_candidate.pt",
    "scripts\endoscopy_v24_ensemble_runtime.py",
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
foreach ($relative in $legacyFiles) {
    $source = Join-Path $LegacyRoot $relative
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
        throw "Required allowlisted backend resource is missing: $source"
    }
    $destination = Join-Path $StagedLegacyRoot $relative
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination) | Out-Null
    Copy-Item -LiteralPath $source -Destination $destination
}
$ruleFile = Join-Path $ReportRulesRoot "endoscopy_rules.json"
if (-not (Test-Path -LiteralPath $ruleFile -PathType Leaf)) {
    throw "Required report rule file is missing: $ruleFile"
}
Copy-Item -LiteralPath $ruleFile -Destination (Join-Path $StagedRulesRoot "endoscopy_rules.json")

# Preserve the proven PaddleX/Paddle packaging path from the legacy Windows
# release. PaddleOCR loads package metadata and native Paddle DLLs dynamically.
$MetadataCode = @'
import importlib.metadata as metadata
import paddlex
from packaging.utils import canonicalize_name

dependency_specs = getattr(paddlex.utils.deps, "DEP_SPECS", None)
if dependency_specs is None:
    raise RuntimeError("Pinned PaddleX does not expose DEP_SPECS required by the approved packaging flow.")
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
$MetadataPath = Join-Path $StagingRoot "paddlex_metadata.py"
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
foreach ($MetadataName in $MetadataNames) { $PaddleArgs += @("--copy-metadata", $MetadataName) }
$TorchRuntimeHook = Join-Path $LegacyRoot "runtime_hooks\preload_torch.py"
if (-not (Test-Path -LiteralPath $TorchRuntimeHook -PathType Leaf)) {
    throw "The approved Torch runtime preload hook is missing: $TorchRuntimeHook"
}

# The legacy modules are loaded lazily by name, so PyInstaller must collect them
# explicitly. Models and OCR assets are copied as data; no model weights change.
& $Python -m PyInstaller `
    --clean `
    --noconfirm `
    --onedir `
    --name $OutputName `
    --distpath $TempRoot `
    --workpath (Join-Path $TempRoot "work") `
    --specpath (Join-Path $TempRoot "spec") `
    --paths $WorkspaceRoot `
    --paths $LegacyRoot `
    --hidden-import ultralytics `
    --hidden-import torch `
    --hidden-import cv2 `
    --runtime-hook $TorchRuntimeHook `
    --collect-submodules backend_api `
    --hidden-import core.clinical_report `
    --hidden-import core.data_protection `
    --hidden-import core.exam_store `
    --hidden-import core.fusion_engine `
    --hidden-import core.inference_engine `
    --hidden-import core.model_manager `
    --hidden-import core.ocr_engine `
    --hidden-import core.report_generator `
    --hidden-import core.review_manager `
    --hidden-import core.rule_engine `
    --hidden-import core.safety_guard `
    --collect-all pymupdf `
    --collect-all docx `
    --collect-all cv2 `
    --collect-all PIL `
    --exclude-module tkinter `
    --exclude-module _tkinter `
    --add-data "$StagedLegacyRoot;EndoscopyAI_Software" `
    --add-data "$StagedRulesRoot;rules" `
    $PaddleArgs `
    (Join-Path $BackendRoot "desktop_server_entry.py")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed while creating the local API runtime."
}

$BuiltFolder = Join-Path $TempRoot $OutputName
$BuiltExecutable = Join-Path $BuiltFolder "$OutputName.exe"
if (-not (Test-Path -LiteralPath $BuiltExecutable -PathType Leaf)) {
    throw "The onedir backend executable was not created: $BuiltExecutable"
}
$forbiddenDesktopRuntimePattern = '(^|[\\/])(?:_tcl_data|_tk_data|tcl8|tk8)([\\/]|$)|(^|[\\/])_tkinter\.pyd$|(^|[\\/])(?:tcl|tk)86t\.dll$'
$forbiddenDesktopRuntime = Get-ChildItem -LiteralPath $BuiltFolder -Recurse -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName.Substring($BuiltFolder.Length) -match $forbiddenDesktopRuntimePattern } |
    Select-Object -First 1
if ($null -ne $forbiddenDesktopRuntime) {
    throw "Unused Tcl/Tk desktop runtime entered the headless backend bundle: $($forbiddenDesktopRuntime.FullName)"
}
& (Join-Path $PSScriptRoot "test_packaged_backend_startup.ps1") -BackendFolder $BuiltFolder -EvidenceRoot (Join-Path $StagingRoot "packaged-startup-test")
if ($LASTEXITCODE -ne 0) { throw "Packaged local backend failed its cold-start health check." }
Move-Item -LiteralPath $BuiltFolder -Destination $OutputFolder
Write-Host "Local backend runtime prepared: $OutputFolder" -ForegroundColor Green
