import { createHash } from "node:crypto";
import { access, readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..", "..");
const manifestPath = path.join(
  root,
  "workstation-desktop",
  "src",
  "data",
  "competition-case-library.json",
);
const disclaimer = "AI结果仅供医生复核参考，不作为独立诊断结论。";
let checks = 0;
const failures = [];

function check(condition, message) {
  checks += 1;
  if (!condition) failures.push(message);
}

async function sha256(filePath) {
  const content = await readFile(filePath);
  return createHash("sha256").update(content).digest("hex").toUpperCase();
}

async function verifyAsset(asset, label) {
  const absolute = path.join(root, ...asset.relative_path.split("/"));
  try {
    await access(absolute);
    check((await sha256(absolute)) === asset.sha256, `${label} SHA-256不一致`);
  } catch {
    check(false, `${label} 文件不存在`);
  }
}

const raw = await readFile(manifestPath, "utf8");
check(!raw.includes("\uFFFD"), "JSON包含Unicode替换字符");
for (const marker of ["锟斤拷", "绔嬩綋", "妫€"]) {
  check(!raw.includes(marker), `JSON疑似包含乱码：${marker}`);
}
const library = JSON.parse(raw);
check(library.schema_version === "1.0.0", "schema_version错误");
check(library.cases.length === 36, `应为36例，实际为${library.cases.length}`);
check(library.counts.images === 29, "图片病例应为29例");
check(library.counts.videos === 7, "视频病例应为7例");
check(new Set(library.cases.map((item) => item.case_id)).size === 36, "case_id不唯一");
check(new Set(library.cases.map((item) => item.match_token)).size === 36, "match_token不唯一");
check(
  new Set(library.cases.map((item) => item.spatial_preview.mapping_id)).size === 36,
  "3D mapping_id不唯一",
);

for (const item of library.cases) {
  const prefix = item.case_id;
  check(
    ["ai_findings", "doctor_review", "case_information", "report_draft"].every(
      (name) => item.tabs[name],
    ),
    `${prefix} 四页签不完整`,
  );
  check(item.tabs.ai_findings.model_execution.status === "not_run", `${prefix} 冒充模型已运行`);
  check(item.tabs.ai_findings.model_execution.confidence === "未提供", `${prefix} 伪造置信度`);
  check(item.tabs.doctor_review.status === "待医生复核", `${prefix} 复核状态错误`);
  check(item.tabs.doctor_review.ai_result_immutable === true, `${prefix} AI结果可被覆盖`);
  check(item.tabs.report_draft.doctor_confirmation_required === true, `${prefix} 报告未要求确认`);
  check(item.evidence.source_facts.length > 0, `${prefix} 缺少来源事实`);
  check(item.evidence.unknown_fields.length > 0, `${prefix} 缺少未知字段`);
  check(
    item.evidence.unknown_fields.every((field) => field.value === "未提供"),
    `${prefix} 未知字段值不规范`,
  );
  check(item.spatial_preview.geometry_truth === false, `${prefix} 错误声明几何真值`);
  check(item.spatial_preview.metric_scale === false, `${prefix} 错误声明毫米尺度`);
  check(item.disclaimer === disclaimer, `${prefix} 免责声明错误`);
  for (const lesion of item.tabs.doctor_review.structured_lesions) {
    check(lesion.size_mm === "未提供", `${prefix} 伪造毫米尺寸`);
    check(lesion.pathology === "未提供", `${prefix} 伪造病理结果`);
  }
  await verifyAsset(
    { relative_path: item.media.relative_path, sha256: item.media.sha256 },
    `${prefix} 媒体`,
  );
  if (item.media.expert_mask) {
    await verifyAsset(item.media.expert_mask, `${prefix} 专家掩膜`);
  }
  await verifyAsset(item.tabs.report_draft.report_image, `${prefix} 报告图片`);
  await verifyAsset(item.tabs.report_draft.report_pdf, `${prefix} 报告PDF`);
}

if (failures.length) {
  console.error(`FAILED: ${failures.length} failures / ${checks} checks`);
  for (const failure of failures) console.error(` - ${failure}`);
  process.exit(1);
}

console.log(`PASS: ${checks} checks`);
console.log(" - 36 unique cases (29 images + 7 videos)");
console.log(" - four tabs, evidence, unknown fields and 3D mappings verified");
console.log(" - media, expert masks, report images and PDFs verified by SHA-256");
console.log(" - UTF-8 Chinese text and medical boundaries verified");
