import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const source = readFileSync(join(root, "src", "lib", "cloud-ai-context.ts"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const runtimeModule = { exports: {} };
new Function("exports", "module", compiled)(runtimeModule.exports, runtimeModule);
const buildEvidence = runtimeModule.exports.buildDeidentifiedCloudAiEvidence;
const buildAssistantContext = runtimeModule.exports.buildDeidentifiedMedicalAssistantContext;

if (typeof buildEvidence !== "function" || typeof buildAssistantContext !== "function") throw new Error("Cloud AI context builders were not exported.");

const image = {
  request_id: "request-image",
  status: "completed",
  findings: [{ finding_id: "finding-1", label: "疑似息肉区域", confidence: 0.734, risk_level: "review", box: null, source_models: ["主模型", "息肉专用副模型"] }],
  model_versions: [],
  notice: "notice",
};
const ocr = {
  request_id: "request-ocr",
  raw_text: "SECRET_RAW_OCR",
  text_confidence: 0.88,
  structured: {
    patient_name: "SECRET_PATIENT_NAME",
    age: "60",
    exam_type: "无痛胃镜",
    findings_text: "胃体见一枚隆起性病变",
    diagnosis_text: "胃息肉待复核",
    pathology_result: "病理待回报",
    hp_result: "幽门螺杆菌阴性",
    original_recommendation: "结合病理复核",
  },
  matched_rules: ["息肉相关规则"],
  matched_rule_ids: ["polyp_review"],
  clinical_facts_schema_version: "2.0",
  clinical_facts: [{ scene: "polyp", entity: "息肉", polarity: "uncertain", location: "胃体", max_size_mm: 6, count_value: 1, disposition: "活检", pathology_status: "pending", evidence: { text: "LOCAL_EVIDENCE_SHOULD_NOT_SEND", span: [0, 12] } }],
  negated_terms: { bleeding: ["活动性出血"] },
  uncertain_terms: { polyp: ["息肉"] },
  pathology_status: "pending",
  hp_status: "negative",
  risk_profile: { policy: { version: "2026-07-19.1", validation_status: "internal_validation_only" } },
  risk_level: "review",
  suggestions: ["核对病变大小、数量及病理结果"],
  notice: "notice",
};
const fusionSummary = {
  state: "aligned",
  risk_level: "review",
  agreements: ["图像 AI 与 OCR 均提示息肉相关信息，需医生结合原图复核。"],
  conflicts: [],
  review_focus: ["复核疑似区域与报告所述病变是否为同一部位。"],
  missing_information: ["当前图像模型不能判断病理性质。"],
  image_concepts: ["polyp"],
  ocr_concepts: ["polyp"],
  notice: "notice",
};

const unconfirmed = buildEvidence({ imageAnalysis: image, ocrAnalysis: ocr, ocrFusionConfirmed: false, fusionSummary, doctorConclusion: "张三昨日出现黑便，医生暂未确认病变性质", doctorNote: "请联系张三核对资料，电话 13812345678，检查号 XJ-2026-001", doctorRecommendations: ["张三下周随访"], doctorDispositionAdvice: "张三返回门诊", excludedIdentifiers: ["李某某", "XJ-2026-001"] });
for (const expected of ["【本地图像AI证据】", "[F-IMG-002]", "可信度 73.4%", "【OCR结构化证据】", "[F-OCR-001]", "同次检查人工确认：尚未确认", "本次不发送 OCR 所见、诊断、规则或建议"]) {
  if (!unconfirmed.includes(expected)) throw new Error(`Cloud evidence is missing: ${expected}`);
}
for (const forbidden of ["SECRET_RAW_OCR", "SECRET_PATIENT_NAME", "胃体见一枚隆起性病变", "LOCAL_EVIDENCE_SHOULD_NOT_SEND", "polyp_review", "张三", "昨日出现黑便", "下周随访", "返回门诊", "13812345678", "XJ-2026-001", "【医生复核文字】"]) {
  if (unconfirmed.includes(forbidden)) throw new Error(`Cloud evidence leaked excluded data: ${forbidden}`);
}
if (unconfirmed.includes("【本地多源融合结论】")) throw new Error("Unconfirmed OCR must not expose a fusion summary.");

const confirmed = buildEvidence({ imageAnalysis: image, ocrAnalysis: ocr, ocrFusionConfirmed: true, fusionSummary, doctorConclusion: "", doctorNote: "" });
if (!confirmed.includes("同次检查人工确认：已确认")) throw new Error("Confirmed fusion state was not preserved.");
if (confirmed.includes("胃体见一枚隆起性病变")) throw new Error("Confirmed OCR source narrative must not enter the cloud payload.");
if (!confirmed.includes("polyp_review")) throw new Error("Confirmed OCR structured rule evidence was not included.");
for (const expected of ["结构化临床事实（不含原文）", "[F-OCR-030]", "实体=息肉", "极性=不确定", "最大径=6mm", "病理状态：待回报", "幽门螺杆菌状态：阴性", "复核排序策略：2026-07-19.1", "不构成临床风险评分"]) {
  if (!confirmed.includes(expected)) throw new Error(`Confirmed structured medical fact is missing: ${expected}`);
}
if (confirmed.includes("LOCAL_EVIDENCE_SHOULD_NOT_SEND")) throw new Error("Raw clinical-fact evidence text must not enter the cloud payload.");
for (const expected of ["【本地多源融合结论】", "[F-FUS-001]", "融合状态：来源一致", "综合风险提示：待复核", "图像 AI 与 OCR 均提示息肉相关信息", "当前图像模型不能判断病理性质"]) {
  if (!confirmed.includes(expected)) throw new Error(`Confirmed fusion evidence is missing: ${expected}`);
}

const conflicting = buildEvidence({
  imageAnalysis: image,
  ocrAnalysis: ocr,
  ocrFusionConfirmed: true,
  fusionSummary: { ...fusionSummary, state: "conflict", agreements: [], conflicts: ["图像 AI 提示疑似息肉区域，而 OCR 明确写有未见息肉，需核对原图与报告。"] },
  doctorConclusion: "",
  doctorNote: "",
});
if (!conflicting.includes("融合状态：存在来源冲突") || conflicting === confirmed) throw new Error("Different evidence must produce a different fusion payload.");

const oversized = buildEvidence({
  imageAnalysis: { ...image, findings: Array.from({ length: 100 }, (_, index) => ({ ...image.findings[0], finding_id: `finding-${index}` })) },
  ocrAnalysis: {
    ...ocr,
    structured: { ...ocr.structured, findings_text: "长".repeat(20_000), diagnosis_text: "长".repeat(20_000), original_recommendation: "长".repeat(20_000) },
    matched_rules: Array.from({ length: 100 }, () => "规则".repeat(200)),
    matched_rule_ids: Array.from({ length: 100 }, (_, index) => `rule-${index}`),
    suggestions: Array.from({ length: 100 }, () => "建议".repeat(300)),
  },
  ocrFusionConfirmed: true,
  fusionSummary,
  doctorConclusion: "结论".repeat(5_000),
  doctorNote: "依据".repeat(5_000),
});
if (oversized.length > 11_500) throw new Error(`Cloud evidence exceeded the request limit: ${oversized.length}`);
for (const section of ["【本地图像AI证据】", "【OCR结构化证据】", "【本地多源融合结论】"]) {
  if (!oversized.includes(section)) throw new Error(`Bounded evidence lost a complete source section: ${section}`);
}
if (oversized.includes("【医生复核文字】") || oversized.includes("结论结论")) throw new Error("Doctor narrative must never enter report-assist cloud evidence.");
if (buildEvidence({ imageAnalysis: null, ocrAnalysis: null, ocrFusionConfirmed: false, doctorConclusion: "", doctorNote: "" }) !== "") throw new Error("Empty evidence context must remain empty.");

const assistantContext = buildAssistantContext({
  imageAnalysis: image,
  ocrAnalysis: ocr,
  ocrFusionConfirmed: true,
  fusionSummary,
  doctorConclusion: "张三今日复查，医生暂未确认病变性质",
  doctorNote: "请联系张三核对资料",
  doctorRecommendations: ["张三下周随访"],
  doctorDispositionAdvice: "张三返回门诊",
});
if (assistantContext.length > 1_800) throw new Error(`Medical assistant context exceeded its per-message budget: ${assistantContext.length}`);
for (const forbidden of ["SECRET_RAW_OCR", "胃体见一枚隆起性病变", "胃息肉待复核", "病理待回报", "结合病理复核", "LOCAL_EVIDENCE_SHOULD_NOT_SEND", "【医生复核文字】", "张三", "下周随访", "返回门诊"]) {
  if (assistantContext.includes(forbidden)) throw new Error(`Medical assistant context leaked OCR narrative: ${forbidden}`);
}
for (const expected of ["【本地图像AI证据】", "实体=息肉", "最大径=6mm"]) {
  if (!assistantContext.includes(expected)) throw new Error(`Medical assistant context lost structured fact: ${expected}`);
}

console.log("Cloud AI multi-source context runtime contract passed (identity exclusion, fusion state, source labels, limits).");
