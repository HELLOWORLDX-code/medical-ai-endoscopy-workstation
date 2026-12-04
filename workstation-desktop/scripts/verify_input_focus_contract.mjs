import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const app = fs.readFileSync(path.join(root, "src", "App.tsx"), "utf8");
const analysis = fs.readFileSync(path.join(root, "src", "components", "workstation", "analysis.tsx"), "utf8");

const failures = [];

if (!app.includes("cloudAiAssistBusy || !reviewSaved || !localCase")) {
  failures.push("云端草稿恢复必须要求当前医生复核已经保存，不能跟随实时输入逐字触发。");
}

if (/const busy\s*=\s*[^;]*aiAssistRestoring/.test(analysis)) {
  failures.push("后台恢复 AI 草稿不能进入医生表单的通用禁用条件，否则 WebView2 会移除输入光标。");
}

if (!analysis.includes("const aiAssistControlBusy = busy || aiAssistRestoring")) {
  failures.push("AI 操作按钮应单独等待草稿恢复，医生输入字段仍须保持可编辑。");
}

if (failures.length) {
  console.error(failures.map((message) => `- ${message}`).join("\n"));
  process.exit(1);
}

console.log("输入焦点契约通过：实时医生输入不会触发并锁定于云端草稿恢复。");
