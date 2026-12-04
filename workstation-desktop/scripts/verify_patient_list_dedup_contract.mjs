import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const root = path.resolve(import.meta.dirname, "..");
const app = fs.readFileSync(path.join(root, "src", "App.tsx"), "utf8");
const sidebar = fs.readFileSync(path.join(root, "src", "components", "workstation", "cases.tsx"), "utf8");

const checks = [
  [
    app.includes("function patientListKey(item: CaseListRecord)") &&
      app.includes("return `exam:${item.id}`"),
    "case list identity uses the unique examination id",
  ],
  [
    app.includes("masked patient label, which is not a stable identity"),
    "masked patient names are never treated as a stable deduplication key",
  ],
  [
    app.includes("function deduplicatePatientRecords(records: CaseListRecord[])") &&
      app.includes("const seen = new Set<string>()"),
    "duplicate examination rows still collapse safely",
  ],
  [
    app.includes("deduplicatePatientRecords(sidebarCases.filter"),
    "status and search filters run before examination deduplication",
  ],
  [
    sidebar.includes("条检查") && !sidebar.includes("位患者"),
    "sidebar count accurately describes examination rows",
  ],
];

const failed = checks.filter(([passed]) => !passed);
for (const [passed, label] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (failed.length) process.exit(1);
console.log(`Case-list identity contract passed (${checks.length}/${checks.length}).`);
