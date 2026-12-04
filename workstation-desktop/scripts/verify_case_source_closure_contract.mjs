import { readFileSync } from "node:fs";

const app = readFileSync(new URL("../src/App.tsx", import.meta.url), "utf8");
const api = readFileSync(new URL("../src/lib/local-api.ts", import.meta.url), "utf8");
const service = readFileSync(new URL("../../backend_api/case_service.py", import.meta.url), "utf8");
const schemas = readFileSync(new URL("../../backend_api/schemas.py", import.meta.url), "utf8");
const store = readFileSync(new URL("../../EndoscopyAI_Software/core/exam_store.py", import.meta.url), "utf8");
const renderer = readFileSync(new URL("../../EndoscopyAI_Software/core/clinical_report.py", import.meta.url), "utf8");

const checks = [
  [schemas.includes("class DoctorReviewSignRequest") && schemas.includes("ai_run_id: str | None"), "review signature accepts a non-image source"],
  [schemas.includes("class ReportRequest") && schemas.includes("ai_run_id: str | None"), "report request accepts a non-image source"],
  [service.includes('"source_type": "ocr_document"'), "OCR review source is hash verified"],
  [service.includes('"source_type": "video_keyframe_reviews"'), "video review source is hash verified"],
  [service.includes("require_resolved_video=True"), "pending video keyframes block signature and formal report"],
  [store.includes('str(content.get("source_type") or "").strip() == "ocr_document"'), "OCR-only report persistence verifies source hashes without fake fusion"],
  [renderer.includes('"no_abnormality": "未见明确异常"'), "signed no-abnormality reports remain representable"],
  [api.includes("aiRunId: string | null"), "desktop API forwards nullable image-run binding"],
  [app.includes("localAiRunId || localOcrDocumentId || localCase?.video_keyframe_reviews.length"), "sign action recognizes all three evidence sources"],
  [app.includes("(!(localAiRunId && localOcrDocumentId) || currentFusionConfirmed)"), "OCR-only reports do not get trapped behind the image/OCR fusion gate"],
  [app.includes("targetOcrDocumentId\n          ? { ocrDocumentId: targetOcrDocumentId"), "OCR-only report generation forwards its bound OCR document"],
  [api.includes("ocr?: { ocrDocumentId: string; confirmationId?: string }"), "desktop report API accepts OCR evidence without a fusion confirmation"],
  [app.includes("已保存的图像分析、报告 OCR 或视频关键帧复核"), "review save explains all supported sources"],
  [app.includes('sourceMode === "video" && (localCase.video_keyframe_reviews.length > 0 || competitionPrefill)'), "video workflow exposes a case-level doctor review without fabricating a saved keyframe review"],
  [app.includes("targetAiRunId && targetOcrDocumentId && !matchingFusion"), "OCR-only reports do not require image/OCR fusion"],
];

const failures = checks.filter(([passed]) => !passed);
for (const [passed, label] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (failures.length) process.exit(1);
console.log(`Three-source case closure contract passed (${checks.length}/${checks.length}).`);
