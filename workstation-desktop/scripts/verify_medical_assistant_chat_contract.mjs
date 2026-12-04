import fs from "node:fs";
import path from "node:path";
import ts from "typescript";

const root = path.resolve(import.meta.dirname, "..");
const files = {
  app: fs.readFileSync(path.join(root, "src", "App.tsx"), "utf8"),
  api: fs.readFileSync(path.join(root, "src", "lib", "cloud-ai-api.ts"), "utf8"),
  assistantLib: fs.readFileSync(path.join(root, "src", "lib", "medical-assistant.ts"), "utf8"),
  context: fs.readFileSync(path.join(root, "src", "lib", "cloud-ai-context.ts"), "utf8"),
  chrome: fs.readFileSync(path.join(root, "src", "components", "workstation", "chrome.tsx"), "utf8"),
  dialog: fs.readFileSync(path.join(root, "src", "components", "workstation", "medical-assistant-chat.tsx"), "utf8"),
  rust: fs.readFileSync(path.join(root, "src-tauri", "src", "main.rs"), "utf8"),
};

const checks = [
  ["fresh session on application start", files.dialog.includes("const stored = loadMedicalAssistantHistory();") && files.dialog.includes("setSessions(stored);") && files.dialog.includes("setSessionId(crypto.randomUUID());") && files.dialog.includes("setMessages(initialMessages());") && !files.dialog.includes("const latest = stored.find")],
  ["顶部入口", files.chrome.includes("AI 助手") && files.chrome.includes("onAssistant")],
  ["独立聊天对话框", files.dialog.includes('role="dialog"') && files.dialog.includes("智能 AI 医学助手")],
  ["启动欢迎语", files.dialog.includes("你好，我是智能 AI 医学助手")],
  ["欢迎语加载过程", files.dialog.includes("正在准备医学问答界面") && files.dialog.includes("assistant-init-progress") && files.dialog.includes("welcomeVisible")],
  ["连续对话", files.dialog.includes("MedicalAssistantChatMessage[]") && files.dialog.includes("requestMessages")],
  ["分阶段生成与停止", files.dialog.includes("正在整理已确认的脱敏证据") && files.dialog.includes("正在检查医学边界与信息缺口") && files.dialog.includes("stopGeneration")],
  ["病例上下文确认", files.dialog.includes("确认引用当前病例摘要") && files.dialog.includes("confirmedContextSnapshot") && files.app.includes("buildCurrentMedicalAssistantContext(localReviewForm)")],
  ["上下文版本绑定", files.dialog.includes("confirmedContextSnapshot === deidentifiedCaseContext") && files.dialog.includes("当前病例证据已更新，请重新预览并确认脱敏摘要")],
  ["聊天上下文长度与 OCR 边界", files.context.includes("MAX_ASSISTANT_CONTEXT_CHARS = 1_800") && files.context.includes("includeOcrNarrative: false") && files.dialog.includes("MAX_DRAFT_CHARS = 2_000") && files.app.includes("buildDeidentifiedMedicalAssistantContext") && files.assistantLib.includes("【经用户确认的当前病例脱敏结构化摘要】")],
  ["四项病例快捷任务", ["解读当前 AI 发现", "生成医生复核清单", "整理报告建议", "查找信息缺口"].every((label) => files.dialog.includes(label))],
  ["结构化医学回复", ["当前证据", "可能的复核方向", "需要补充的信息", "建议采取的下一步", "不能确定的内容"].every((label) => files.assistantLib.includes(label))],
  ["通用医学问答采用灵活格式", files.rust.includes("requires_medical_assistant_structure") && files.rust.includes("回答格式应根据问题自适应") && files.assistantLib.includes("不必套用固定模板") && files.dialog.includes("requiresStructuredResponse && !isCompleteMedicalAssistantStructure")],
  ["选中病例不限制通用咨询", files.dialog.includes("即使已选择病例，也可以直接咨询任意医学范围问题") && files.dialog.includes("contextConfirmed ? confirmedContextSnapshot : \"\"") && files.assistantLib.includes("if (!contextVersion)")],
  ["医学范围开放问答", files.rust.includes("只要问题属于医学或工作站范围，就应直接、完整地回答") && files.rust.includes("一般治疗原则") && files.dialog.includes("支持医学范围内问答")],
  ["生成期间输入下一题", files.dialog.includes("disabled={!configured}") && files.dialog.includes("AI 正在回答，可先输入下一条医学问题") && files.dialog.includes("生成完成后即可发送下一题")],
  ["发送同步锁防重复扣费", files.dialog.includes("const requestLock = useRef(false)") && files.dialog.includes("requestLock.current || !configured") && files.dialog.includes("requestLock.current = true") && files.dialog.includes("requestLock.current = false")],
  ["病例复核仍使用结构化格式", files.dialog.includes("requiresStructuredResponse") && files.assistantLib.includes("并区分事实、推测与信息缺口") && files.rust.includes("【经用户确认的当前病例脱敏结构化摘要】")],
  ["中英文处方与剂量边界", files.rust.includes("ENGLISH_ABSOLUTE_CLINICAL_DECISIONS") && files.rust.includes("ENGLISH_PERSONAL_OR_CASE_SOURCE_MARKERS") && files.rust.includes("source_is_pure_english_education") && files.rust.includes("ENGLISH_DOSE_TERMS") && files.rust.includes("Take omeprazole twenty milligrams twice daily") && files.rust.includes("Please take omeprazole")],
  ["医学敏感词按句匹配", files.rust.includes("contains_term_in_clause") && files.rust.includes("contains_prohibited_phrase")],
  ["受控写入报告草稿", files.dialog.includes("确认加入草稿") && files.app.includes("appendMedicalAssistantToReport") && files.app.includes("AI 助手建议（${source}，待医生确认）")],
  ["常见问题入口", files.dialog.includes("如何复核疑似息肉候选？") && files.dialog.includes("报告 OCR 识别错误时怎么处理？")],
  ["病例本地会话历史", files.assistantLib.includes("medical-assistant-conversations-v1") && files.dialog.includes("本地会话历史") && files.dialog.includes("exportMedicalAssistantSession")],
  ["隐私提醒", files.dialog.includes("患者身份信息") && files.dialog.includes("不上传影像、PDF、OCR 段落原文或患者标识")],
  ["前端真实命令", files.api.includes('invokeCloudAi("cloud_ai_chat"') && files.app.includes("chatWithMedicalAssistant")],
  ["桌面命令注册", files.rust.includes("async fn cloud_ai_chat") && files.rust.includes("cloud_ai_chat,")],
  ["真实请求取消", files.api.includes('invokeCloudAi("cloud_ai_cancel_chat"') && files.rust.includes("fn cloud_ai_cancel_chat") && files.rust.includes("request_handle.abort()")],
  ["后端结构验证", files.rust.includes("validate_medical_assistant_structure") && files.dialog.includes("isCompleteMedicalAssistantStructure")],
  ["越界回答自动安全整理", files.rust.includes("medical_assistant_safe_fallback") && files.rust.includes("finalize_medical_assistant_content") && files.rust.includes("return (medical_assistant_safe_fallback(source_text), true)") && files.dialog.includes("friendlyAssistantFailure")],
  ["失败提示不显示内部红色错误", files.dialog.includes('role=\"status\"') && !files.dialog.includes("border-critical/35 bg-critical/5") && files.dialog.includes("重新编辑")],
  ["安全整理来源明确且不写入报告", files.rust.includes("safety_fallback") && files.rust.includes("sanitize_general_medical_answer") && files.api.includes("safetyFallback: boolean") && files.dialog.includes("医学安全整理已完成") && files.dialog.includes("!message.safetyFallback")],
  ["重试状态独立于错误提示", files.dialog.includes("retryMessageId.current") && !files.dialog.includes("error\n      && messages.at(-1)")],
  ["重试不重复插入问题或请求", files.assistantLib.includes("buildGeneralAssistantRequest(history, taskText, retryLastUser)") && files.dialog.includes("if (!reusePendingQuestion)") && files.assistantLib.includes("retryLastUser ? history.slice(0, -1) : history")],
  ["固定医学角色", files.rust.includes("医学 AI 肠道工作站") && files.rust.includes("不得作出最终确诊")],
  ["身份信息阻断", files.rust.includes("消息中可能包含姓名、电话、证件号、病例号")],
  ["医学免责声明", files.rust.includes("AI结果仅供医生复核参考，不作为独立诊断结论。")],
];

const failed = checks.filter(([, passed]) => !passed);
if (failed.length) {
  for (const [name] of failed) console.error(`FAIL ${name}`);
  process.exit(1);
}
for (const [name] of checks) console.log(`PASS ${name}`);

const compiledAssistant = ts.transpileModule(files.assistantLib, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const runtimeModule = { exports: {} };
new Function("exports", "module", compiledAssistant)(runtimeModule.exports, runtimeModule);
const {
  buildGeneralAssistantRequest,
  buildMedicalAssistantRequest,
  isCompleteMedicalAssistantStructure,
  loadMedicalAssistantHistory,
  parseMedicalAssistantContent,
} = runtimeModule.exports;
const retryHistory = [
  { role: "user", content: "第一次问题" },
  { role: "assistant", content: "第一次回答" },
  { role: "user", content: "待重试问题" },
];
const retriedRequest = buildGeneralAssistantRequest(retryHistory, "待重试问题\n\n五段式要求", true);
if (retriedRequest.length !== 3 || retriedRequest.filter((message) => message.content.startsWith("待重试问题")).length !== 1) {
  throw new Error("Retry request duplicated the pending user question.");
}
const selectedCaseGeneralRequest = buildMedicalAssistantRequest(
  retryHistory.slice(0, 2),
  "反流性食管炎是什么？",
  false,
  "",
);
if (selectedCaseGeneralRequest.requiresStructuredResponse
  || selectedCaseGeneralRequest.contextVersion
  || selectedCaseGeneralRequest.messages.some((message) => message.content.includes("当前病例脱敏结构化摘要"))) {
  throw new Error("Selecting a case incorrectly forced a general medical question into case-review mode.");
}
const confirmedCaseRequest = buildMedicalAssistantRequest(
  retryHistory.slice(0, 2),
  "请整理当前病例复核重点",
  false,
  "检查类型：消化内镜\n本地提示：疑似息肉候选",
);
if (!confirmedCaseRequest.requiresStructuredResponse
  || !confirmedCaseRequest.contextVersion
  || !confirmedCaseRequest.messages.some((message) => message.content.includes("当前病例脱敏结构化摘要"))) {
  throw new Error("Confirmed case context did not enter structured case-review mode.");
}
const completeReply = [
  "当前证据\n- 结构化事实",
  "可能的复核方向\n- 待医生核对",
  "需要补充的信息\n- 暂无",
  "建议采取的下一步\n- 核对原始资料",
  "不能确定的内容\n- 不形成诊断",
].join("\n\n");
if (!isCompleteMedicalAssistantStructure(completeReply)) throw new Error("Runtime structure validator rejected a complete reply.");
if (isCompleteMedicalAssistantStructure("普通非结构化回答")) throw new Error("Runtime structure validator accepted an incomplete reply.");
const fallback = parseMedicalAssistantContent("普通非结构化回答");
if (fallback["建议采取的下一步"].length || !fallback["不能确定的内容"].length) {
  throw new Error("Unstructured output became an actionable report recommendation.");
}
const storage = new Map([["medical-assistant-conversations-v1", JSON.stringify([
  { id: "bad", scopeKey: "general", messages: [{ role: "system", content: 42 }] },
  { id: "ok", scopeKey: "general", scopeLabel: "通用医学问答", createdAt: "2026-07-27T00:00:00.000Z", updatedAt: "2026-07-27T00:00:00.000Z", messages: [{ role: "user", content: "问题" }] },
])]]);
globalThis.window = {
  localStorage: {
    getItem: (key) => storage.get(key) || null,
    setItem: (key, value) => storage.set(key, value),
  },
};
const loaded = loadMedicalAssistantHistory();
if (loaded.length !== 1 || loaded[0].id !== "ok") throw new Error("Corrupt local assistant history was not rejected.");
delete globalThis.window;
console.log("PASS 助手结构解析与损坏历史运行时验证");
