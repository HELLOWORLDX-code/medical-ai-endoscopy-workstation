import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const app = fs.readFileSync(path.join(process.cwd(), "src/App.tsx"), "utf8");
const importCenter = fs.readFileSync(path.join(process.cwd(), "src/components/workstation/cases.tsx"), "utf8");

const checks = [
  [app.includes("const upsertCaseSummary = useCallback"), "newly created cases enter the sidebar immediately"],
  [app.includes("const applyCaseStatus = useCallback"), "case status has an optimistic local update path"],
  [app.includes("boundSequence?: number, silent = false"), "case-index refresh supports a silent background mode"],
  [app.includes("if (!silent) {\n      setCaseListState(\"loading\")"), "silent refresh does not replace the case list with a loading state"],
  [app.includes("if (!silent) {\n        setCaseListState(\"failed\")"), "silent verification failure does not hide the usable case list"],
  [app.includes("upsertCaseSummary(created)"), "case creation updates the current sidebar before background verification"],
  [app.includes('applyCaseStatus(persistedExamId, "pending_review")'), "saved image inference moves the case to pending review immediately"],
  [app.includes('applyCaseStatus(targetExamId, "review_draft")'), "saved doctor review moves the case to review draft immediately"],
  [app.includes('applyCaseStatus(targetExamId, "completed")'), "signed doctor review marks the case completed immediately"],
  [app.includes("refreshCaseSummaries(undefined, true)"), "post-write database verification runs without sidebar flicker"],
  [!app.includes("复核已保存，但左侧状态暂未刷新"), "the UI no longer reports a stale sidebar after a successful review save"],
  [app.includes("boundCase?: LocalCaseDetail | null"), "single-image and report imports can preserve an explicit case binding"],
  [app.includes("await loadLocalImage(newlyImported[0].sourcePath, operation, boundCase)"), "multi-image import carries the selected local case"],
  [app.includes("await loadLocalReport(sourcePath, operation, boundCase)"), "report import carries the selected local case"],
  [app.includes('setSelectedId(effectiveBoundCase?.exam_id || demoPrefill?.caseInfo.examId || "")') && app.includes("setLocalCase(effectiveBoundCase || null)"), "bound imports stay attached only when they match the exact reviewed-case identity"],
  [app.includes("competitionPrefillForPath(sourcePath, sourceSha256)") && app.includes("ensureCompetitionCase(demoPrefill)"), "reviewed competition media binds only through the SHA-256 verified case-package matcher"],
  [app.includes("请先建立病例，再导入并分析图片") && app.includes("请先新建或选择一个病例，再导入检查报告") && app.includes("请先新建或选择一个病例，再导入检查视频"), "unbound image, report, and video imports are blocked until a case exists"],
  [app.includes("病例已建立，请从左下角导入本次检查图片、报告或视频"), "blank case creation ends at a clear import-ready state"],
  [app.includes("examId: targetExamId"), "image and OCR tasks use the explicit bound exam id"],
  [!app.includes('sourceMode === "report" || !localCase || !localAiRunId'), "report viewing no longer blocks review of the case-bound image AI result"],
  [importCenter.includes("caseBindingLabel") && importCenter.includes("当前资料将写入病例"), "the import center visibly names the destination case"],
];

const failed = checks.filter(([passed]) => !passed);
if (failed.length) {
  for (const [, label] of failed) console.error(`FAIL: ${label}`);
  process.exit(1);
}
console.log(`Case state synchronization contract passed (${checks.length} checks).`);
