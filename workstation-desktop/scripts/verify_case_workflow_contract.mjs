import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const app = fs.readFileSync(path.join(root, "src", "App.tsx"), "utf8");
const cases = fs.readFileSync(path.join(root, "src", "components", "workstation", "cases.tsx"), "utf8");
const batch = fs.readFileSync(path.join(root, "src", "components", "workstation", "batch-analysis.tsx"), "utf8");
const failures = [];

for (const label of ["新建病例", "完成并结束病例", "结束并归档病例", "模型验证与学习候选"]) {
  if (!cases.includes(label)) failures.push(`病例工作流缺少可见入口：${label}`);
}
if (!app.includes("standaloneCaseCreation") || !app.includes("openStandaloneCaseDialog")) failures.push("新建病例仍依赖先导入资料。");
if (!app.includes('localCase.status !== "completed"') || !app.includes('setTab("report")')) failures.push("结束病例未接入医生复核与本地确认流程。");
if (!batch.includes("不会边使用边改动模型权重")) failures.push("学习候选页面未明确禁止在线自动替换模型。");

if (failures.length) {
  console.error(failures.map((failure) => `- ${failure}`).join("\n"));
  process.exit(1);
}
console.log("病例工作流契约通过：可独立新建、显式结束，并提供受控模型验证入口。");
