import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const root = process.cwd();
const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
const presentation = read("src/lib/analysis-presentation.ts");
const analysis = read("src/components/workstation/analysis.tsx");

const summaryIndex = analysis.indexOf("<OcrResultSummary result={result} />");
const structuredIndex = analysis.indexOf("结构化报告字段", summaryIndex);
const rawTextIndex = analysis.indexOf("报告文字与人工修订", summaryIndex);
const checks = [
  [presentation.includes("buildImageReviewSummary"), "image summary is derived by one reusable function"],
  [presentation.includes("/息肉|polyp/i") && presentation.includes("/残渣|泡沫|遮挡|清洁|residue|debris|obstruction/i"), "summary distinguishes polyp and obstruction findings"],
  [presentation.includes("当前模型不覆盖溃疡、糜烂、出血、炎症或肿瘤"), "no-finding summary states the model coverage boundary"],
  [presentation.includes('status === "quality_insufficient"') && presentation.includes("本次没有执行有效病灶判断"), "quality-insufficient output cannot become a no-finding conclusion"],
  [!presentation.includes("其他模型提示"), "image summary is closed to the supported model categories"],
  [presentation.includes("取材或处理方案由医生结合完整检查决定"), "polyp guidance preserves the doctor decision boundary"],
  [!presentation.includes("Math.random") && !analysis.includes("Math.random"), "result presentation never randomizes a medical conclusion"],
  [analysis.includes('data-result-summary="image"') && analysis.includes("建议复核方向"), "image result summary is visible in the analysis panel"],
  [analysis.includes('data-result-summary="ocr"') && analysis.includes("结构化复核建议"), "OCR result summary is visible in the analysis panel"],
  [summaryIndex >= 0 && structuredIndex > summaryIndex && rawTextIndex > structuredIndex, "OCR displays conclusion and advice before fields and editable raw text"],
  [analysis.includes("系统不会用通用模板冒充个体化建议"), "missing OCR evidence fails visibly instead of presenting a generic personalized report"],
  [analysis.includes("未提取到检查所见") && analysis.includes("未提取到诊断意见") && analysis.includes("{findingsText || \"未提取\"}") && analysis.includes("{diagnosis || \"未提取\"}"), "OCR summary independently presents and validates findings and diagnosis"],
  [analysis.includes("AI结果仅供医生复核参考，不作为独立诊断结论。"), "mandatory medical notice remains visible"],
];

const failed = checks.filter(([passed]) => !passed);
if (failed.length) {
  for (const [, label] of failed) console.error(`FAIL: ${label}`);
  process.exit(1);
}
console.log(`Result presentation contract passed (${checks.length} checks).`);
