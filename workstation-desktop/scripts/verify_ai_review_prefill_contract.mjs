import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const desktopRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const appSource = fs.readFileSync(path.join(desktopRoot, "src", "App.tsx"), "utf8");
const analysisSource = fs.readFileSync(path.join(desktopRoot, "src", "components", "workstation", "analysis.tsx"), "utf8");
const confidenceSource = fs.readFileSync(path.join(desktopRoot, "src", "lib", "ocr-confidence.ts"), "utf8");
const tauriSource = fs.readFileSync(path.join(desktopRoot, "src-tauri", "src", "main.rs"), "utf8");
const failures = [];
const fail = (message) => failures.push(message);
const decodeUnicodeEscapes = (value) => value.replace(/\\u([0-9a-f]{4})/gi, (_match, hex) => String.fromCharCode(Number.parseInt(hex, 16)));

for (const required of [
  "const buildAiReviewPrefill",
  "AI \\u521d\\u6b65\\u503e\\u5411\\uff1a\\u672c\\u6b21\\u56fe\\u50cf\\u5b58\\u5728",
  "structuralPolypFindings",
  "lowConfidencePolypFindings",
  "\\u4e0d\\u81ea\\u52a8\\u4f5c\\u4e3a\\u7ed3\\u6784\\u5316\\u75c5\\u7076",
  "location: \"\"",
  "max_diameter: \"\"",
  "morphology_description: \"\"",
  "handling: \"\"",
  "\\u5f85\\u533b\\u751f\\u786e\\u8ba4\\u6216\\u6392\\u9664",
  "currentImage?.status === \"quality_insufficient\" ? []",
  "doctorEditedReviewFields.current.add(field)",
  "doctorEditedFields.has(\"conclusion\")",
  "doctorEditedFields.has(\"structuredLesions\")",
  "buildAiReviewPrefill(previous, imageResult, localCase?.ocr_analysis || null, true, doctorEditedReviewFields.current)",
  "buildAiReviewPrefill(previous, analysis.result || localCase?.ai_analysis || null, ocrResult, false, doctorEditedReviewFields.current)",
  "autoAnalysisSource.current = key",
  "void startLocalAnalysis()",
  "void startLocalOcr()",
  "setTab(\"doctor\")",
  "(!localAiRunId && !localOcrDocumentId && !competitionPrefill)",
  "ocr_document_id: localOcrDocumentId",
  "hasImageAiRun={Boolean(localAiRunId)}",
  "aiPrefilled={Boolean(competitionPrefill) || isAiPrefilledText(localReviewForm.conclusion) || isAiPrefilledText(localReviewForm.note)}",
  "const buildDraftReviewGuidance",
  "imageAnalysis: analysis.result || localCase?.ai_analysis || null",
  "ocrAnalysis: ocrAnalysis.result || localCase?.ocr_analysis || null",
  "\u672c\u6b21\u8d44\u6599\u4e0e\u8bc1\u636e\u8986\u76d6",
  "\u56fe\u50cf AI \u91cf\u5316\u8bc1\u636e",
  "\u539f\u62a5\u544a OCR \u7ed3\u6784\u5316\u6458\u8981",
  "\u53ef\u4fe1\u5ea6\u8868\u793a\u6a21\u578b\u5bf9\u5019\u9009\u533a\u57df\u7684\u53c2\u8003\u5206\u6570",
  "\u667a\u80fd\u8f85\u52a9\u6574\u5408\u610f\u89c1",
  "\u75c5\u4f8b\u4e13\u5c5e\u533b\u751f\u590d\u6838\u6e05\u5355",
  "\u5f71\u50cf\u771f\u5b9e\u6027\u4e0e\u75c5\u7076\u6838\u5bf9",
  "\u5efa\u8bae\u8865\u5168\u7684\u68c0\u67e5\u8bb0\u5f55",
  "\u540e\u7eed\u5904\u7f6e\u8ba8\u8bba\u8def\u5f84",
  "AI \u5019\u9009\u6846\u7684\u50cf\u7d20\u8303\u56f4\u4e0d\u80fd\u76f4\u63a5\u6362\u7b97\u4e3a\u6beb\u7c73",
]) {
  if (!appSource.includes(decodeUnicodeEscapes(required))) fail(`Automatic review prefill is missing: ${required}`);
}

const imageCompletionStart = appSource.indexOf('if (completed.state === "completed" && isImageAnalysis(completed.result))');
const imageCompletionEnd = appSource.indexOf('if (completed.state === "cancelled")', imageCompletionStart);
const imageCompletion = appSource.slice(imageCompletionStart, imageCompletionEnd);
if (imageCompletion.includes("doctorEditedReviewFields.current.clear()") || imageCompletion.includes("emptyReviewForm()") || imageCompletion.includes("review: null") || imageCompletion.includes("setReviewFormBinding(null)")) {
  fail("Image completion must preserve doctor edits made while inference is running.");
}

const helperStart = appSource.indexOf("const buildAiReviewPrefill");
const helperEnd = appSource.indexOf("function App()", helperStart);
if (helperStart < 0 || helperEnd < 0) {
  fail("Cannot locate the AI prefill helper.");
} else {
  const helper = appSource.slice(helperStart, helperEnd);
  for (const forbidden of ["reviewedBy:", "decision:", "doctorResult:", "api.signDoctorReview", "api.generateReport", "estimatedMajorMm", "estimatedMinorMm"]) {
    if (helper.includes(forbidden)) fail(`AI prefill must not set doctor-owned fields or invent measurements: ${forbidden}`);
  }
}

for (const required of [
  "aiPrefilled = false",
  "aiGenerationProgress",
  "aiGenerationResult",
  "AI 本次调用已完成",
  "已复用本病例审计结果",
  "已写入待确认草稿",
  "调用模型：",
  "transition-[width] duration-200",
  "data-clinical-facts-suppressed",
  "!hasImageAiRun",
  "disabled={!hasImageAiRun || !serviceReady || busy}",
  "\\u533b\\u751f\\u786e\\u8ba4\\uff1a\\u606f\\u8089",
  "\\u90e8\\u4f4d\\uff08\\u9009\\u586b\\uff09",
  "\\u6709\\u6807\\u5c3a\\u4f9d\\u636e\\u65f6\\u586b\\u5199",
  "\\u5b9e\\u9645\\u53d1\\u751f\\u5904\\u7f6e\\u540e\\u518d\\u586b\\u5199",
  "AI \\u521d\\u6b65\\u5224\\u65ad",
  "\\u7591\\u4f3c\\u606f\\u8089\\u5019\\u9009\\uff0c\\u5efa\\u8bae\\u533b\\u751f\\u4f18\\u5148\\u6838\\u5bf9",
  "\\u5f53\\u524d\\u5f71\\u50cf\\u8d28\\u91cf\\u53d7\\u9650\\uff0c\\u5efa\\u8bae\\u8865\\u5145\\u6e05\\u6670\\u8d44\\u6599\\u540e\\u5224\\u65ad",
  "\\u5b58\\u5728\\u6b8b\\u6e23\\u3001\\u6ce1\\u6cab\\u6216\\u906e\\u6321\\u63d0\\u793a",
  "\\u5f53\\u524d\\u8bc1\\u636e\\u672a\\u5f62\\u6210\\u660e\\u786e\\u606f\\u8089\\u5019\\u9009",
]) {
  if (!analysisSource.includes(decodeUnicodeEscapes(required))) fail(`Doctor review UI is missing: ${required}`);
}

for (const required of [
  "force_json_output: bool",
  'body["response_format"] = json!({ "type": "json_object" })',
  "1800,\n        true,",
  "16,\n        false,",
]) {
  if (!tauriSource.includes(required)) fail(`Cloud AI JSON-output contract is missing: ${required}`);
}

for (const required of [
  "/diagnosis|findings|\\u8bca\\u65ad|\\u6240\\u89c1/i",
  "result.text_confidence == null",
  "confidence == null",
  "result.source_mode === \"reanalyze\"",
  "textLayerOnly",
]) {
  if (!confidenceSource.includes(decodeUnicodeEscapes(required))) fail(`OCR clinical-confidence gate is missing: ${required}`);
}

if (failures.length) {
  failures.forEach((message) => console.error(`FAIL: ${message}`));
  process.exit(1);
}

console.log("Automatic review prefill contract passed (confidence-tiered candidates, no invented image measurements, doctor result remains manual).");
