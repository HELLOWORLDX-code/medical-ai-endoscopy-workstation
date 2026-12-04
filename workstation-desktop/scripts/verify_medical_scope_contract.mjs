import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const root = process.cwd();
const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
const analysis = read("src/components/workstation/analysis.tsx");
const app = read("src/App.tsx");
const batch = read("src/components/workstation/batch-analysis.tsx");
const presentation = read("src/lib/analysis-presentation.ts");
const legacyRules = read("../EndoscopyAI_Software/configs/medical_rules.json");
const visibleSource = [analysis, app, batch, presentation].join("\n");

const forbiddenClaims = [
  "未发现明显疑似病灶",
  "未发现明显疑似区域",
  "未见明确疑似区域",
  "已签署",
];
const checks = [
  [forbiddenClaims.every((claim) => !visibleSource.includes(claim)), "unsafe negative or electronic-signature claims are absent"],
  [analysis.includes("未达到息肉或残渣提示阈值"), "single-image empty state is limited to model scope"],
  [visibleSource.includes("不能把“未检出”解释为图像正常") && visibleSource.includes("不能据此排除其他病变"), "single-image result rejects a broad negative inference"],
  [analysis.includes("当前模型不负责判断溃疡、糜烂、出血、炎症或肿瘤等其他病变"), "out-of-scope lesion classes are explicit"],
  [batch.includes("未达到息肉/残渣阈值"), "batch summaries use the same limited scope"],
  [app.includes("不能据此排除其他病变"), "completion notification preserves the limitation"],
  [analysis.includes("已本地复核确认") && analysis.includes("不宣称正式电子签名"), "local confirmation is not presented as an electronic signature"],
  [legacyRules.includes("不代表图像正常，也不能排除病变"), "legacy inference rule carries the same limitation"],
];

const failed = checks.filter(([passed]) => !passed);
if (failed.length) {
  for (const [, label] of failed) console.error(`FAIL: ${label}`);
  process.exit(1);
}
console.log(`Medical scope and local-confirmation contract passed (${checks.length} checks).`);
