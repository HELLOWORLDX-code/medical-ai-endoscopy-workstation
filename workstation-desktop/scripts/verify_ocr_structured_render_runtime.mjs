import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { build } from "esbuild";
import { mkdir, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const desktopRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
let temporaryBundleDirectory;

async function loadOcrFindingsForContract() {
  temporaryBundleDirectory = path.join(desktopRoot, ".build", `ocr-render-contract-${process.pid}-${Date.now()}`);
  const bundlePath = path.join(temporaryBundleDirectory, "analysis-contract.cjs");
  await mkdir(temporaryBundleDirectory, { recursive: true });
  await build({
    entryPoints: [path.join(desktopRoot, "src", "components", "workstation", "analysis.tsx")],
    outfile: bundlePath,
    bundle: true,
    format: "cjs",
    platform: "node",
    target: "node20",
    packages: "external",
    jsx: "automatic",
    logLevel: "silent",
  });
  return createRequire(bundlePath)(bundlePath).OcrFindings;
}

try {
  const OcrFindings = await loadOcrFindingsForContract();
  const result = {
    request_id: "ocr-render-contract",
    raw_text: "检查所见：胃体见血痂，无活动性渗血；胃窦疑似4mm息肉。",
    source_mode: "reanalyze",
    manual_corrected: true,
    text_confidence: 0.92,
    field_confidence: { "检查所见": 0.61, "诊断意见": 0.93 },
    confidence_gate: {
      applied: true,
      reason: "关键OCR字段置信度不足，风险已转为人工复核。",
      low_confidence_fields: ["检查所见"],
    },
    structured: {
      patient_name: "脱敏患者",
      age: "52岁",
      exam_type: "电子胃镜",
      findings_text: "胃体见血痂，无活动性渗血；胃窦疑似4mm息肉。",
      diagnosis_text: "建议结合医生复核。",
      pathology_result: "活检待回报",
      hp_result: "阳性",
      original_recommendation: "结合病理结果复核。",
    },
    matched_rules: ["非活动性出血复核", "疑似息肉人工复核"],
    matched_rule_ids: ["non_active_bleeding", "polyp_uncertain"],
    clinical_facts_schema_version: "v2",
    clinical_facts: [
      { scene: "bleeding", entity: "血痂", polarity: "positive", location: "胃体", evidence: { text: "胃体见血痂" } },
      { scene: "bleeding", entity: "渗血", polarity: "negative", location: "胃体", evidence: { text: "无活动性渗血" } },
      { scene: "polyp", entity: "息肉", polarity: "uncertain", location: "胃窦", max_size_mm: 4, evidence: { text: "胃窦疑似4mm息肉" } },
    ],
    scene_id: "non_active_bleeding",
    risk_profile: {
      status: "non_active_bleeding_review",
      policy: {
        id: "report_review_priority",
        version: "2026-07-19.1",
        validation_status: "internal_validation_only",
        scope_code: "review_priority_not_clinical_risk",
      },
    },
    advice_sections: {
      evidence: ["命中非活动性出血复核：血痂与无活动性渗血。", "疑似息肉不按已确认病灶升级。"],
      procedure: ["不进入急诊止血分支。"],
    },
    pathology_status: "pending",
    hp_status: "positive",
    risk_level: "中风险",
    suggestions: ["结合内镜过程与医生复核。"],
    notice: "AI结果仅供医生复核参考，不作为独立诊断结论。",
  };
  const html = renderToStaticMarkup(React.createElement(OcrFindings, {
    serviceState: "ready",
    serviceMessage: "本地服务已就绪",
    analysis: { state: "completed", progress: 100, message: "已完成", result, error: null },
    correctedText: result.raw_text,
    onCorrectedText: () => undefined,
    onCheckService: () => undefined,
    onOpenLogs: () => undefined,
    onRecognize: () => undefined,
    onReanalyze: () => undefined,
    onCancel: () => undefined,
  }));
  const required = [
    "疾病规则与临床事实候选未采用",
    "临床事实候选未采用",
    "系统不会展示或使用由当前 OCR 自动提取的阳性疾病事实",
    "结构化报告字段",
    "关键OCR字段置信度不足，风险已转为人工复核。",
    "识别参考：61%",
    "AI结果仅供医生复核参考，不作为独立诊断结论。",
  ];
  const forbidden = ["非活动性出血复核", "疑似息肉人工复核", "结合内镜过程与医生复核。"];
  const missing = required.filter((value) => !html.includes(value));
  const leaked = forbidden.filter((value) => html.includes(value));
  if (missing.length || leaked.length) {
    for (const value of missing) console.error(`FAIL: OCR structured render is missing: ${value}`);
    for (const value of leaked) console.error(`FAIL: gated OCR render leaked an unadopted rule or suggestion: ${value}`);
    process.exitCode = 1;
  } else {
    console.log(`OCR structured render contract passed (${required.length} visible evidence checks).`);
  }
} finally {
  if (temporaryBundleDirectory) await rm(temporaryBundleDirectory, { recursive: true, force: true });
}
