import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const desktopRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = (relativePath) => fs.readFileSync(path.join(desktopRoot, relativePath), "utf8");
const api = read("src/lib/local-api.ts");
const app = read("src/App.tsx");
const analysis = read("src/components/workstation/analysis.tsx");

const apiMethodStart = api.indexOf("startOcrAnalysis(");
const apiMethodEnd = api.indexOf("\n  getAnalysisTask(", apiMethodStart);
const apiMethod = api.slice(apiMethodStart, apiMethodEnd);
const recognizeBranchEnd = apiMethod.indexOf("\n    const correctedText");
const recognizeBranch = apiMethod.slice(0, recognizeBranchEnd);

const runnerStart = app.indexOf("const runLocalOcr = async");
const runnerEnd = app.indexOf("\n  const cancelLocalTask", runnerStart);
const runner = app.slice(runnerStart, runnerEnd);

const ocrUiStart = analysis.indexOf("export function OcrFindings");
const ocrUiEnd = analysis.indexOf("\nfunction StructuredRow", ocrUiStart);
const ocrUi = analysis.slice(ocrUiStart, ocrUiEnd);

const checks = [
  [api.includes('export type OcrAnalysisMode = "recognize" | "reanalyze"'), "OCR modes are explicit in the API types"],
  [api.includes('| { mode: "recognize"; examId?: string }') && api.includes('| { mode: "reanalyze"; examId?: string; correctedText: string }'), "OCR request options are a discriminated union"],
  [api.includes("source_mode?: OcrAnalysisMode") && api.includes("manual_corrected?: boolean"), "OCR result source metadata passes through the client type"],
  [api.includes("field_confidence?: Record<string, number | null>") && api.includes("confidence_gate?:"), "OCR field confidence and the safety gate are typed end to end"],
  [recognizeBranch.includes('mode: "recognize"') && !recognizeBranch.includes("corrected_text") && !recognizeBranch.includes("correctedText"), "recognize requests never serialize corrected text"],
  [apiMethod.includes("options.correctedText.trim()") && apiMethod.includes("if (!correctedText)") && apiMethod.includes('mode: "reanalyze"') && apiMethod.includes("corrected_text: correctedText"), "reanalyze requests require and serialize non-empty corrected text"],
  [runner.includes('api.startOcrAnalysis(grant.grant_id, { mode: "recognize", examId: targetExamId })'), "start and re-recognize call recognize explicitly"],
  [runner.includes('api.startOcrAnalysis(grant.grant_id, { mode: "reanalyze", examId: targetExamId, correctedText })'), "manual text analysis calls reanalyze explicitly"],
  [runner.includes('if (mode === "reanalyze" && !correctedText)') && !runner.includes("ocrAnalysis.result"), "manual text analysis neither accepts empty text nor depends on an earlier result"],
  [app.includes('const startLocalOcr = async (examIdOverride?: string) => runLocalOcr("recognize", examIdOverride)') && app.includes('const reanalyzeLocalOcr = async (examIdOverride?: string) => runLocalOcr("reanalyze", examIdOverride)'), "App exposes separate recognize and reanalyze actions"],
  [ocrUi.includes("onRecognize: () => void") && ocrUi.includes("onReanalyze: () => void") && ocrUi.includes("onClick={onRecognize}") && ocrUi.includes("onClick={onReanalyze}"), "OCR controls dispatch separate operations"],
  [ocrUi.includes('{(!readOnly || result) && <section') && ocrUi.includes("可直接粘贴报告内容继续分析") && ocrUi.includes("不需要先成功识别"), "the editable report text recovery path remains visible without an OCR result"],
  [ocrUi.includes('result?.source_mode === "reanalyze"') && ocrUi.includes("result?.manual_corrected === true") && ocrUi.includes('来源：{manualResult ? "人工修订" : "机器 OCR"}'), "result provenance is clearly derived and displayed"],
  [api.includes("export type ClinicalFactPolarity") && api.includes("clinical_facts?: ClinicalFact[]") && api.includes("pathology_status?: PathologyStatus") && api.includes("hp_status?: HpStatus") && api.includes("risk_profile?:") && api.includes("advice_sections?:"), "structured medical facts, risk evidence, pathology and HP states are typed end to end"],
  [analysis.includes('data-clinical-facts') && analysis.includes("结构化临床事实") && analysis.includes("不确定事实只触发人工复核") && analysis.includes("fact.evidence?.text"), "the OCR panel shows traceable positive, negative and uncertain facts"],
  [ocrUi.includes("<ClinicalFactsSummary result={result} />") && ocrUi.includes('label="病理结果"') && ocrUi.includes('label="幽门螺杆菌结果"'), "pathology, HP and clinical facts are rendered in the real OCR workflow"],
  [analysis.includes("复核排序与建议依据") && analysis.includes("复核排序策略") && analysis.includes("不构成临床风险评分"), "the visible OCR result explains evidence and the internal-validation boundary"],
  [analysis.includes("关键OCR字段置信度不足") && analysis.includes("识别参考：{confidenceText}"), "low-confidence OCR fields are visible to the reviewing clinician"],
];

const failed = checks.filter(([passed]) => !passed);
if (failed.length) {
  for (const [, label] of failed) console.error(`FAIL: ${label}`);
  process.exit(1);
}

console.log(`OCR recovery contract passed (${checks.length} checks).`);
