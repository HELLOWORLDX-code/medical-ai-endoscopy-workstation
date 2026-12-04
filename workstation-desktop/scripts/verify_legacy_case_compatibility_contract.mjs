import fs from "node:fs";
import path from "node:path";

const root = process.cwd();
const apiSource = fs.readFileSync(path.join(root, "src/lib/local-api.ts"), "utf8");
const appSource = fs.readFileSync(path.join(root, "src/App.tsx"), "utf8");
const mainSource = fs.readFileSync(path.join(root, "src/main.tsx"), "utf8");

const checks = [
  ["old reviews default external AI draft ids", apiSource.includes("Array.isArray(review.external_ai_draft_ids) ? review.external_ai_draft_ids : []")],
  ["old reviews default recommendations", apiSource.includes("Array.isArray(review.recommendations) ? review.recommendations : []")],
  ["old reviews default structured lesions", apiSource.includes("Array.isArray(review.structured_lesions) ? review.structured_lesions : []")],
  ["case details are normalized after loading", apiSource.includes("return normalizeLocalCaseDetail(detail);")],
  ["draft adoption remains null-safe", appSource.includes("external_ai_draft_ids?.includes")],
  ["render failures have a visible recovery boundary", mainSource.includes("WorkstationErrorBoundary") && mainSource.includes("重新加载工作站")],
];

const failed = checks.filter(([, passed]) => !passed);
for (const [name, passed] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${name}`);
if (failed.length) process.exit(1);
console.log(`Legacy case compatibility contract passed (${checks.length}/${checks.length}).`);
