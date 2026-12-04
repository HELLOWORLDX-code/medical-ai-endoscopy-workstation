import fs from "node:fs";
import path from "node:path";

const root = process.cwd();
const read = (relativePath) => fs.readFileSync(path.join(root, relativePath), "utf8");
const app = read("src/App.tsx");
const analysis = read("src/components/workstation/analysis.tsx");
const cases = read("src/components/workstation/cases.tsx");
const viewer = read("src/components/workstation/viewer.tsx");
const timeline = read("src/components/workstation/timeline.tsx");
const reportFile = read("src/lib/report-file.ts");
const desktopShell = read("src-tauri/src/main.rs");
const fixtures = JSON.parse(read("acceptance/test-reports/cases.json"));

const checks = [
  ["draft watermark", app.includes("待医生复核 · 非正式报告")],
  ["draft is previewed immediately", app.includes("generatedReport?.preview_html || draftReportHtml")],
  ["draft can be downloaded", app.includes("downloadReviewDraft") && analysis.includes("下载待复核草稿")],
  ["desktop draft uses native save", app.includes("saveAndOpenReviewDraft") && reportFile.includes('"save_and_open_report_draft"') && desktopShell.includes("fn save_and_open_report_draft(")],
  ["draft hides internal AI audit", app.includes("cloudAiDraftForPresentation") && app.includes("reportVisibleReviewText") && !app.includes("safe(input.externalAi.content)")],
  ["AI audit details are collapsed", analysis.includes("<details") && analysis.includes("AI 调用与校验记录")],
  ["doctor fields exclude raw AI audit", app.includes("note: reportVisibleReviewText(review.evidence || review.note)") && app.includes("setAdoptedCloudAiDraftId(draft.auditDraftId)") && !app.includes("note: replaceGeneratedEvidence ? [marker")],
  ["formal report gate remains", analysis.includes("生成正式报告") && app.includes("reportCanGenerate")],
  ["review is the next action", analysis.includes("去医生复核") && app.includes('onOpenReview={() => setTab("doctor")}')],
  ["active and history scopes", cases.includes("当前工作") && cases.includes("本地历史")],
  ["completed records leave active queue", app.includes('item.status === "已完成"') && app.includes('item.status !== "已完成"')],
  ["manually archived records leave active queue", app.includes("item.workspaceArchived || item.status") && app.includes("!item.workspaceArchived && item.status")],
  ["archived records remain locally restorable", cases.includes("归档并从当前工作隐藏") && cases.includes("恢复到当前工作") && app.includes("setCaseWorkspaceArchived")],
  ["presentation mode defaults on", app.includes("useState(true)") && viewer.includes("汇报视图已隐藏原始内镜画面")],
  ["raw image remains opt-in", viewer.includes("显示原图")],
  ["real video is hidden in presentation mode", viewer.includes('presentationMode && (sourceMode === "image" || sourceMode === "prototype" || sourceMode === "video" || sourceMode === "history") ? presentationSummary : video ? videoPlayer')],
  ["real video thumbnails are hidden", timeline.includes("presentationMode={presentationMode}") && timeline.includes("keyframe.thumbnail_jpeg_base64")],
  ["OCR opens report directly", app.includes('setCorrectedOcrText(ocrResult.raw_text)') && app.indexOf('setTab("report")', app.indexOf('setCorrectedOcrText(ocrResult.raw_text)')) > 0],
  ["medical disclaimer retained", app.includes("AI结果仅供医生复核参考，不作为独立诊断结论")],
  ["synthetic report matrix is broad", fixtures.length >= 10 && new Set(fixtures.map((item) => item.expected_rule)).size >= 8],
  ["synthetic data is visibly marked", read("acceptance/test-reports/README.md").includes("全部由程序生成")],
];

for (const [name, passed] of checks) {
  console.log(`${passed ? "PASS" : "FAIL"}: ${name}`);
}
if (checks.some(([, passed]) => !passed)) process.exit(1);
console.log(`competition usability contract: ${checks.length}/${checks.length}`);
