import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const library = JSON.parse(fs.readFileSync(
  path.join(root, "src", "data", "competition-case-library.json"),
  "utf8",
));
const cases = library.cases;
const validHash = /^[A-F0-9]{64}$/;

const fail = (message) => {
  console.error(`FAIL ${message}`);
  process.exitCode = 1;
};
const pass = (message) => console.log(`PASS ${message}`);
const expect = (condition, message) => condition ? pass(message) : fail(message);
const uniqueCount = (selector) => new Set(cases.map(selector)).size;

expect(cases.length === 36, "比赛资料库固定包含 36 个可追溯病例");
expect(cases.filter((item) => item.media.kind === "image").length === 29, "包含 29 个单图病例");
expect(cases.filter((item) => item.media.kind === "video").length === 7, "包含 7 个视频病例");
expect(uniqueCount((item) => item.case_id) === 36, "病例编号无重复");
expect(uniqueCount((item) => item.media.sha256) === 36, "原始图片与视频指纹无串档");
expect(uniqueCount((item) => item.tabs.ai_findings.summary) === 36, "36 例 AI 所见均为病例专属文本");
expect(uniqueCount((item) => item.tabs.report_draft.findings) === 36, "36 例报告所见均为病例专属文本");
expect(uniqueCount((item) => item.tabs.report_draft.recommendations.join("\n")) === 36, "36 例复核建议均有差异");
expect(uniqueCount((item) => item.spatial_preview.mapping_ref) === 36, "36 例空间预览映射均独立");

const acceptedHashes = [];
for (const item of cases) {
  for (const [label, report] of [
    ["PNG", item.tabs.report_draft.report_image],
    ["PDF", item.tabs.report_draft.report_pdf],
  ]) {
    const aliases = report.accepted_sha256;
    expect(Array.isArray(aliases) && aliases.length >= 2, `${item.case_id} ${label} 保留当前版与资料包版指纹`);
    if (!Array.isArray(aliases)) continue;
    expect(aliases[0] === report.sha256, `${item.case_id} ${label} 当前版指纹保持首选`);
    expect(aliases.every((value) => validHash.test(value)), `${item.case_id} ${label} 指纹格式有效`);
    acceptedHashes.push(...aliases);
  }
}
expect(new Set(acceptedHashes).size === acceptedHashes.length, "所有报告兼容指纹跨病例无冲突");

if (process.exitCode) process.exit(process.exitCode);
console.log("Competition showcase matrix contract passed.");
