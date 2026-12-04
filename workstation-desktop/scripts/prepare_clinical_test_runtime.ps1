[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Python,
    [string]$DesktopRoot = ""
)

$ErrorActionPreference = "Stop"
if (-not $DesktopRoot) { $DesktopRoot = Split-Path -Parent $PSScriptRoot }
$DesktopRoot = [IO.Path]::GetFullPath($DesktopRoot)
$wheelhouse = Join-Path $DesktopRoot "acceptance\dependency-wheelhouse"
$packageRoot = Join-Path $DesktopRoot ".build\clinical-test-packages-opencv410-py312"
$siteCustomizeSource = Join-Path $PSScriptRoot "clinical_test_sitecustomize.py"
$approvedWheelName = "opencv_python-4.10.0.84-cp37-abi3-win_amd64.whl"
$approvedWheelSha256 = "32DBBD94C26F611DC5CC6979E6B7AA1F55A64D6B463CC1DCD3C95505A63E48FE"
$expectedNumpyVersion = "2.3.5"

if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Clinical test Python is missing: $Python"
}
if (-not (Test-Path -LiteralPath $wheelhouse -PathType Container)) {
    throw "Approved dependency wheelhouse is missing: $wheelhouse"
}
if (-not (Test-Path -LiteralPath $siteCustomizeSource -PathType Leaf)) {
    throw "Clinical test sitecustomize input is missing: $siteCustomizeSource"
}

$previousPythonPath = $env:PYTHONPATH
try {
    New-Item -ItemType Directory -Path $packageRoot -Force | Out-Null
    Copy-Item -LiteralPath $siteCustomizeSource -Destination (Join-Path $packageRoot "sitecustomize.py") -Force
    $env:PYTHONPATH = $packageRoot
    $env:WORKSTATION_CLINICAL_PACKAGE_ROOT = $packageRoot
    $env:WORKSTATION_CLINICAL_PYTHON_ROOT = Split-Path -Parent $Python
    $ErrorActionPreference = "Continue"
    & $Python -c "import os,pathlib,sys; sys.OpenCV_REPLACE_SYS_PATH_0=True; import cv2,numpy; pkg=pathlib.Path(os.environ['WORKSTATION_CLINICAL_PACKAGE_ROOT']).resolve(); py=pathlib.Path(os.environ['WORKSTATION_CLINICAL_PYTHON_ROOT']).resolve(); cv=pathlib.Path(cv2.__file__).resolve(); np=pathlib.Path(numpy.__file__).resolve(); assert cv2.__version__=='4.10.0' and numpy.__version__=='$expectedNumpyVersion'; assert pkg in cv.parents and py in np.parents; assert hasattr(cv2,'imencode'); print(cv2.__version__)" 2>$null | Out-Null
    $importExitCode = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($importExitCode -ne 0) {
        $resolvedPackageRoot = [IO.Path]::GetFullPath($packageRoot)
        $expectedPackageRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot ".build\clinical-test-packages-opencv410-py312"))
        $expectedBuildRoot = [IO.Path]::GetFullPath((Join-Path $DesktopRoot ".build")).TrimEnd('\') + '\'
        if (
            $resolvedPackageRoot -cne $expectedPackageRoot -or
            -not $resolvedPackageRoot.StartsWith($expectedBuildRoot, [StringComparison]::OrdinalIgnoreCase)
        ) {
            throw "Refusing to rebuild an unexpected clinical test package path."
        }
        if (Test-Path -LiteralPath (Join-Path $resolvedPackageRoot "cv2")) {
            throw "Immutable clinical runtime exists but failed its OpenCV probe: $resolvedPackageRoot"
        }
        $wheel = Join-Path $wheelhouse $approvedWheelName
        if (-not (Test-Path -LiteralPath $wheel -PathType Leaf)) {
            throw "Approved OpenCV wheel is missing from the local wheelhouse: $approvedWheelName"
        }
        $wheelHash = (Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash
        if ($wheelHash -ne $approvedWheelSha256) {
            throw "Approved OpenCV wheel hash mismatch. Expected $approvedWheelSha256, got $wheelHash."
        }
        & $Python -m pip install --isolated --disable-pip-version-check --no-index --no-deps `
            --target $packageRoot $wheel
        if ($LASTEXITCODE -ne 0) {
            throw "Unable to prepare the offline OpenCV clinical test runtime."
        }
        Copy-Item -LiteralPath $siteCustomizeSource -Destination (Join-Path $packageRoot "sitecustomize.py") -Force
    }

    $env:PYTHONPATH = $packageRoot
    & $Python -c "import os,pathlib,sys; sys.OpenCV_REPLACE_SYS_PATH_0=True; import cv2,numpy; pkg=pathlib.Path(os.environ['WORKSTATION_CLINICAL_PACKAGE_ROOT']).resolve(); py=pathlib.Path(os.environ['WORKSTATION_CLINICAL_PYTHON_ROOT']).resolve(); cv=pathlib.Path(cv2.__file__).resolve(); np=pathlib.Path(numpy.__file__).resolve(); assert cv2.__version__=='4.10.0' and numpy.__version__=='$expectedNumpyVersion'; assert pkg in cv.parents and py in np.parents; assert hasattr(cv2,'imencode'); print('cv2='+cv2.__version__+' numpy='+numpy.__version__+' cv2_path='+str(cv))"
    if ($LASTEXITCODE -ne 0) {
        throw "Clinical test runtime smoke test failed."
    }
}
finally {
    $env:PYTHONPATH = $previousPythonPath
    Remove-Item Env:WORKSTATION_CLINICAL_PACKAGE_ROOT -ErrorAction SilentlyContinue
    Remove-Item Env:WORKSTATION_CLINICAL_PYTHON_ROOT -ErrorAction SilentlyContinue
}

Write-Output $packageRoot
