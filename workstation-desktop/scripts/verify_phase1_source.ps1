[CmdletBinding()]
param(
    [string]$ProjectRoot = ""
)

$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
    $ProjectRoot = Split-Path -Parent $PSScriptRoot
}

$required = @(
    "src/App.tsx",
    "src/styles.css",
    "src/components/workstation/analysis.tsx",
    "src/components/workstation/cases.tsx",
    "src/components/workstation/chrome.tsx",
    "src/components/workstation/states.tsx",
    "src/components/workstation/timeline.tsx",
    "src/components/workstation/viewer.tsx",
    "src-tauri/tauri.conf.json",
    "src-tauri/capabilities/default.json",
    "components.json",
    "public/mock-endoscopy.jpg"
)

foreach ($relative in $required) {
    $path = Join-Path $ProjectRoot $relative
    if (-not (Test-Path -LiteralPath $path)) {
        throw "缺少第一阶段必须文件：$relative"
    }
}

$app = Get-Content -LiteralPath (Join-Path $ProjectRoot "src/App.tsx") -Raw -Encoding UTF8
foreach ($marker in @("CaseSidebar", "MedicalViewer", "AnalysisPanel", "VideoTimeline", "startPanelResize", "startPan")) {
    if ($app -notmatch [regex]::Escape($marker)) {
        throw "工作站主界面缺少交互标记：$marker"
    }
}

$viewer = Get-Content -LiteralPath (Join-Path $ProjectRoot "src/components/workstation/viewer.tsx") -Raw -Encoding UTF8
foreach ($marker in @("imageState", "正在读取医学影像", "影像无法显示", "重新读取", "onLoad", "onError")) {
    if (-not $viewer.Contains($marker)) { throw "静态医学影像状态闭环缺少：$marker" }
}
$timeline = Get-Content -LiteralPath (Join-Path $ProjectRoot "src/components/workstation/timeline.tsx") -Raw -Encoding UTF8
foreach ($marker in @("视频播放速度", "onVideoPlaybackRate", "0.5×", "1.5×", "2×")) {
    if (-not $timeline.Contains($marker)) { throw "真实视频倍速控制缺少：$marker" }
}
$analysis = Get-Content -LiteralPath (Join-Path $ProjectRoot "src/components/workstation/analysis.tsx") -Raw -Encoding UTF8
foreach ($marker in @('role="tablist"', 'role="tab"', "aria-selected", "serviceReady", "disabled = false")) {
    if (-not $analysis.Contains($marker)) { throw "分析面板语义或离线禁用状态缺少：$marker" }
}
foreach ($marker in @('role="separator"', "aria-valuenow", "resizePanelWithKeyboard", 'serviceReady={serviceState === "ready"}', "videoPlaybackRate")) {
    if (-not $app.Contains($marker)) { throw "工作站键盘缩放、离线守卫或视频控制缺少：$marker" }
}
foreach ($marker in @("event.defaultPrevented", 'input, textarea, select, button', '[role="tab"]', '[role="separator"]')) {
    if (-not $app.Contains($marker)) { throw "全局阅片快捷键未隔离交互控件：$marker" }
}
$caseSidebar = Get-Content -LiteralPath (Join-Path $ProjectRoot "src/components/workstation/cases.tsx") -Raw -Encoding UTF8
foreach ($marker in @("CaseListLoadState", "等待连接本地病例库", "病例列表读取失败", "病例列表刷新失败", "当前仍显示上次成功读取的数据", "正在读取本地病例", "正在刷新病例列表", "尚无本地病例", "onRetry")) {
    if (-not $caseSidebar.Contains($marker)) { throw "病例列表持续状态缺少：$marker" }
}
foreach ($marker in @("caseDetailState", "caseDetailMessage", "病例详情读取失败", "正在读取病例详情", 'setCaseDetailState("failed")', "selectSidebarCase(selectedId)", 'setTab("ai")', "setRightCollapsed(false)", 'role="status"', 'role="alert"', 'Promise<"ready" | "failed" | "stale">', 'type ServiceCheckResult = "ready" | "unavailable" | "stale"', "serviceCheckSequence", "caseSequence !== caseListSequence.current", "refreshCaseSummaries(caseSequence)", 'caseIndexState === "stale"', 'result === "stale"', "setTimeout(() => void probe(), 250)")) {
    if (-not $app.Contains($marker)) { throw "病例详情持续状态或重试缺少：$marker" }
}
foreach ($marker in @("reportGenerationSequence", "fusionConfirmationSequence", "historicalReportSequence", "filePickerSequence", "pickerOperation?: number", "loadLocalImage(sourcePath, operation)", "loadLocalReport(sourcePath, operation)", "loadLocalVideo(sourcePath, operation)", "operation === reportGenerationSequence.current", "operation === fusionConfirmationSequence.current", "operation === historicalReportSequence.current", "operation !== filePickerSequence.current", "selection !== caseSelectionSequence.current")) {
    if (-not $app.Contains($marker)) { throw "异步导入、报告或图文确认响应隔离缺少：$marker" }
}

$utf8Strict = [System.Text.UTF8Encoding]::new($false, $true)
$uiTextFiles = @(
    Get-ChildItem -LiteralPath (Join-Path $ProjectRoot "src") -Recurse -File | Where-Object { $_.Extension -in ".ts", ".tsx", ".css" }
) + @(
    Get-Item -LiteralPath (Join-Path $ProjectRoot "index.html"), (Join-Path $ProjectRoot "src-tauri/tauri.conf.json")
)
$sourceParts = foreach ($file in $uiTextFiles) {
    try {
        $text = [System.IO.File]::ReadAllText($file.FullName, $utf8Strict)
    }
    catch {
        throw "前端文本文件不是有效 UTF-8：$($file.FullName)"
    }
    if ($text.Contains([string][char]0xFFFD)) {
        throw "前端文本文件包含 Unicode 替代字符（U+FFFD），中文文案可能已损坏：$($file.FullName)"
    }
    $text
}
$source = $sourceParts -join "`n"
$localizedMarkers = @(
    @{ File = "index.html"; Marker = "医学 AI 肠道工作站"; Label = "窗口标题" },
    @{ File = "src/components/workstation/chrome.tsx"; Marker = "医学 AI 肠道工作站"; Label = "顶部工作站名称" },
    @{ File = "src/components/workstation/chrome.tsx"; Marker = "当前病例"; Label = "顶部病例上下文" },
    @{ File = "src/components/workstation/cases.tsx"; Marker = "导入内镜图片"; Label = "病例侧栏导入操作" },
    @{ File = "src/components/workstation/viewer.tsx"; Marker = "AI结果仅供医生复核参考，不作为独立诊断结论。"; Label = "阅片区安全声明" }
)
foreach ($entry in $localizedMarkers) {
    $path = Join-Path $ProjectRoot $entry.File
    $text = [System.IO.File]::ReadAllText($path, $utf8Strict)
    if (-not $text.Contains($entry.Marker)) {
        throw "前端中文文案完整性检查失败：$($entry.Label) 缺少 [$($entry.Marker)]"
    }
}
if ($source -match "PyQt|QtWidgets|QMainWindow") {
    throw "新桌面视觉层不应包含 PyQt Widgets。"
}
if ($source -notmatch "AI结果仅供医生复核参考，不作为独立诊断结论。") {
    throw "缺少固定医学免责声明。"
}

Get-Content -LiteralPath (Join-Path $ProjectRoot "src-tauri/tauri.conf.json") -Raw -Encoding UTF8 | ConvertFrom-Json | Out-Null
Get-Content -LiteralPath (Join-Path $ProjectRoot "src-tauri/capabilities/default.json") -Raw -Encoding UTF8 | ConvertFrom-Json | Out-Null
$package = Get-Content -LiteralPath (Join-Path $ProjectRoot "package.json") -Raw -Encoding UTF8 | ConvertFrom-Json
if ($package.devDependencies.playwright -eq $null) {
    throw "缺少 Playwright 审计依赖。"
}
if ($package.dependencies.echarts -eq $null) {
    throw "缺少 Apache ECharts 依赖。"
}

Write-Host "第一阶段源码结构检查通过。真实 UI 仍须运行 Playwright 三分辨率审计。" -ForegroundColor Green
