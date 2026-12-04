import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const app = fs.readFileSync(path.join(root, "src", "App.tsx"), "utf8");
const bridge = fs.readFileSync(path.join(root, "src-tauri", "src", "main.rs"), "utf8");
const scenes = JSON.parse(fs.readFileSync(path.join(root, "src", "data", "image-3d-demo-cases.json"), "utf8"));

const videoScenes = scenes.filter((item) => String(item.id).startsWith("video-demo-"));
const checks = [
  [videoScenes.length === 7, "应包含七个视频代表帧空间场景"],
  [videoScenes.every((item) => item.maskUrl === ""), "公开视频没有帧级真值时不得生成病灶掩膜"],
  [videoScenes.every((item) => item.scene?.lesionDepth === 0), "公开视频没有几何真值时不得生成病灶凸起或深度"],
  [app.includes("hashSelectedMedia(sourcePath)"), "导入比赛资料前必须计算真实文件 SHA-256"],
  [app.includes('match.confidence === "exact_sha256"'), "仅允许 SHA-256 完全一致的资料自动绑定病例包"],
  [app.includes("effectiveBoundCase"), "已选病例不得覆盖匹配到的比赛病例身份"],
  [app.includes("setCompetitionPrefill(null)"), "切换病例时必须清除上一病例预填"],
  [app.includes("competitionPrefillForExamId"), "读取历史比赛病例时应按检查编号恢复对应预填"],
  [!app.includes('reviewed_by: "比赛演示预填（待指定医生）"'), "不得伪造关键帧医生复核记录"],
  [bridge.includes("fn hash_scoped_media("), "Tauri 必须在已授权文件作用域内提供哈希校验"],
  [app.includes("competitionReportSummary"), "报告页必须直接展示病例包结构化草稿"],
  [app.includes("competitionPrefill.ai.findings.map"), "AI发现页必须展示结构化发现而非只有通用摘要"],
];

const failures = checks.filter(([passed]) => !passed).map(([, message]) => message);
if (failures.length) {
  console.error(`比赛病例安全与展示契约失败：\n- ${failures.join("\n- ")}`);
  process.exit(1);
}

console.log(`Competition demo case contract passed (${checks.length}/${checks.length}).`);
