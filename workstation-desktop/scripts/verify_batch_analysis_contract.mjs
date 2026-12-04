import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const root = process.cwd();
const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
const app = read("src/App.tsx");
const sidebar = read("src/components/workstation/cases.tsx");
const dialog = read("src/components/workstation/batch-analysis.tsx");
const picker = read("src/lib/native-file-picker.ts");

const checks = [
  [picker.includes("chooseLocalMediaBatch"), "native batch picker is exported"],
  [picker.includes("multiple: true"), "native picker enables multi-selection"],
  [app.includes("unique.slice(0, 200)"), "batch size is bounded to 200 images"],
  [app.includes("for (const item of batchAnalysisItems)"), "batch inference is sequential"],
  [!app.includes("Promise.all(batchAnalysisItems"), "batch inference does not fan out model jobs"],
  [app.includes("await grantSelectedMedia(item.sourcePath)"), "each file receives a one-time local grant"],
  [app.includes("api.startImageAnalysis(grant.grant_id)"), "batch jobs do not silently bind to a patient case"],
  [app.includes("await api.waitForTask(task.task_id"), "each local job reaches a terminal state before the next"],
  [app.includes("await api.cancelAnalysisTask(taskId)"), "current batch job supports cancellation"],
  [app.includes("setLocalCase(null)"), "opening a batch result clears stale patient binding"],
  [app.includes("setAnalysis({ state: \"completed\""), "completed batch output can enter the viewer"],
  [sidebar.includes("ImportCenterDialog") && sidebar.includes("批量分析图片") && sidebar.includes("onBatchImages"), "unified import center exposes the real batch workflow"],
  [app.includes("onBatchImages={() =>") && app.includes("setBatchAnalysisOpen(true)"), "import center routes batch selection to the existing batch dialog"],
  [sidebar.includes("onOpenImport") && !sidebar.includes("onImportBatch:"), "sidebar keeps one clear import entry instead of four competing actions"],
  [dialog.includes("AI结果仅供医生复核参考，不作为独立诊断结论。"), "batch UI preserves the mandatory notice"],
  [dialog.includes("workspaceBusy") && app.includes("caseAnalysisBusy"), "single and batch jobs cannot start concurrently"],
  [dialog.includes("取消剩余任务") && dialog.includes("继续未完成任务"), "batch recovery controls are visible"],
  [dialog.includes('result.status === "quality_insufficient"') && dialog.includes("图像质量不足 · 不可判读"), "quality-insufficient batch results remain explicitly unreadable"],
  [dialog.indexOf('result.status === "quality_insufficient"') < dialog.indexOf("result.findings.length"), "batch summary checks quality status before inspecting findings"],
  [dialog.includes('qualityInsufficient ? "不可判读"') && dialog.includes('qualityInsufficient ? <AlertTriangle'), "batch status and icon do not present unreadable images as successful negatives"],
  [dialog.includes("批量完成不等于已入库") && dialog.includes("只有医生明确确认或纠错并勾选后"), "learning mode distinguishes screening from admission"],
  [app.includes("training_candidate: imageTrainingCandidate") && app.includes("onTrainingCandidate={localAiRunId ? setImageTrainingCandidate : undefined}"), "reviewed image findings can enter the controlled candidate queue"],
];

const failed = checks.filter(([passed]) => !passed);
if (failed.length) {
  for (const [, label] of failed) console.error(`FAIL: ${label}`);
  process.exit(1);
}
console.log(`Batch analysis contract passed (${checks.length} checks).`);
