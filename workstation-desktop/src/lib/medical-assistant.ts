import type { MedicalAssistantChatMessage } from "./cloud-ai-api";

export const MEDICAL_ASSISTANT_NOTICE = "AI结果仅供医生复核参考，不作为独立诊断结论。";

export const MEDICAL_ASSISTANT_SECTION_TITLES = [
  "当前证据",
  "可能的复核方向",
  "需要补充的信息",
  "建议采取的下一步",
  "不能确定的内容",
] as const;

export type MedicalAssistantSectionTitle = typeof MEDICAL_ASSISTANT_SECTION_TITLES[number];

export type MedicalAssistantStructuredContent = Record<MedicalAssistantSectionTitle, string[]>;

export type MedicalAssistantHistorySession = {
  id: string;
  scopeKey: string;
  scopeLabel: string;
  createdAt: string;
  updatedAt: string;
  messages: MedicalAssistantChatMessage[];
};

export function buildGeneralAssistantRequest(
  history: MedicalAssistantChatMessage[],
  taskText: string,
  retryLastUser: boolean,
): MedicalAssistantChatMessage[] {
  const baseHistory = retryLastUser ? history.slice(0, -1) : history;
  return [...baseHistory, { role: "user" as const, content: taskText }].slice(-15);
}

export type MedicalAssistantRequestPlan = {
  messages: MedicalAssistantChatMessage[];
  contextVersion: string;
  requiresStructuredResponse: boolean;
};

export function buildMedicalAssistantRequest(
  history: MedicalAssistantChatMessage[],
  question: string,
  retryLastUser: boolean,
  confirmedCaseContext = "",
): MedicalAssistantRequestPlan {
  const contextVersion = confirmedCaseContext.trim();
  if (!contextVersion) {
    const taskText = `${question.trim()}\n\n请根据问题自然、专业地回答；可按内容需要使用小标题或列表，不必套用固定模板。`;
    return {
      messages: buildGeneralAssistantRequest(history, taskText, retryLastUser),
      contextVersion: "",
      requiresStructuredResponse: false,
    };
  }

  const taskText = `${question.trim()}\n\n请严格按“当前证据、可能的复核方向、需要补充的信息、建议采取的下一步、不能确定的内容”五个标题回答，并区分事实、推测与信息缺口。`;
  return {
    messages: [
      { role: "user", content: `【经用户确认的当前病例脱敏结构化摘要】\n${contextVersion}` },
      { role: "user", content: `【本次任务】\n${taskText}` },
    ],
    contextVersion,
    requiresStructuredResponse: true,
  };
}

const HISTORY_STORAGE_KEY = "medical-assistant-conversations-v1";

function cleanLine(line: string): string {
  return line
    .replace(/^\s{0,3}#{1,6}\s*/, "")
    .replace(/^\s*[-*•]\s*/, "")
    .replace(/^\s*\d+[.)、]\s*/, "")
    .replace(/^\*\*(.+?)\*\*\s*([:：]?)$/, "$1$2")
    .trim();
}

export function parseMedicalAssistantContent(content: string): MedicalAssistantStructuredContent {
  const sections = Object.fromEntries(
    MEDICAL_ASSISTANT_SECTION_TITLES.map((title) => [title, [] as string[]]),
  ) as MedicalAssistantStructuredContent;
  let activeTitle: MedicalAssistantSectionTitle | null = null;

  for (const sourceLine of content.replace(MEDICAL_ASSISTANT_NOTICE, "").split(/\r?\n/)) {
    const line = cleanLine(sourceLine);
    if (!line) continue;
    const matchedTitle = MEDICAL_ASSISTANT_SECTION_TITLES.find((title) => (
      line === title || line.startsWith(`${title}：`) || line.startsWith(`${title}:`)
    ));
    if (matchedTitle) {
      activeTitle = matchedTitle;
      const inline = line.slice(matchedTitle.length).replace(/^[:：]\s*/, "").trim();
      if (inline) sections[matchedTitle].push(inline);
      continue;
    }
    if (activeTitle) sections[activeTitle].push(line);
  }

  if (!MEDICAL_ASSISTANT_SECTION_TITLES.some((title) => sections[title].length)) {
    const fallback = content
      .replace(MEDICAL_ASSISTANT_NOTICE, "")
      .split(/\r?\n/)
      .map(cleanLine)
      .filter(Boolean);
    sections["不能确定的内容"] = fallback.length ? fallback : ["本次回复未形成可采用的结构化内容，请补充问题后重新生成。"];
  }
  return sections;
}

export function isCompleteMedicalAssistantStructure(content: string): boolean {
  const sections = parseMedicalAssistantContent(content);
  return MEDICAL_ASSISTANT_SECTION_TITLES.every((title) => sections[title].some((line) => line.trim()));
}

export function structuredContentToText(content: MedicalAssistantStructuredContent): string {
  return MEDICAL_ASSISTANT_SECTION_TITLES
    .filter((title) => content[title].length)
    .map((title) => `${title}\n${content[title].map((item) => `- ${item}`).join("\n")}`)
    .join("\n\n");
}

export function loadMedicalAssistantHistory(): MedicalAssistantHistorySession[] {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(HISTORY_STORAGE_KEY) || "[]") as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is MedicalAssistantHistorySession => {
      if (typeof item !== "object" || item === null) return false;
      const session = item as MedicalAssistantHistorySession;
      return typeof session.id === "string"
        && typeof session.scopeKey === "string"
        && typeof session.scopeLabel === "string"
        && typeof session.createdAt === "string"
        && !Number.isNaN(Date.parse(session.createdAt))
        && typeof session.updatedAt === "string"
        && !Number.isNaN(Date.parse(session.updatedAt))
        && Array.isArray(session.messages)
        && session.messages.every((message) => (
          typeof message === "object"
          && message !== null
          && (message.role === "user" || message.role === "assistant")
          && typeof message.content === "string"
          && message.content.length <= 8_000
        ));
    }).slice(0, 40);
  } catch {
    return [];
  }
}

export function saveMedicalAssistantHistory(sessions: MedicalAssistantHistorySession[]): void {
  const compact = sessions
    .sort((left, right) => right.updatedAt.localeCompare(left.updatedAt))
    .slice(0, 40)
    .map((session) => ({
      ...session,
      messages: session.messages.slice(-16).map((message) => ({
        ...message,
        content: message.content.slice(0, 8_000),
      })),
    }));
  try {
    window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(compact));
  } catch {
    try {
      window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(compact.slice(0, 10)));
    } catch {
      // A full or disabled local store must not break the clinical workspace.
    }
  }
}

export function exportMedicalAssistantSession(session: MedicalAssistantHistorySession): void {
  const lines = [
    "智能 AI 医学助手本地会话",
    `会话范围：${session.scopeLabel}`,
    `更新时间：${new Date(session.updatedAt).toLocaleString("zh-CN")}`,
    "",
    ...session.messages.flatMap((message) => [
      message.role === "user" ? "用户" : "AI 助手",
      message.content,
      "",
    ]),
    MEDICAL_ASSISTANT_NOTICE,
  ];
  const url = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `医学助手会话_${session.scopeLabel.replace(/[\\/:*?"<>|]/g, "_")}_${session.updatedAt.slice(0, 10)}.txt`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
