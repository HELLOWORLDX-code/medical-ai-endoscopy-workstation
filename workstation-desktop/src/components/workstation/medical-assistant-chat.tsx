import {
  Bot,
  ClipboardCheck,
  Download,
  Eraser,
  FilePlus2,
  FileSearch,
  History,
  ListChecks,
  LoaderCircle,
  Maximize2,
  Minimize2,
  SendHorizontal,
  Settings2,
  ShieldCheck,
  Sparkles,
  Square,
  Stethoscope,
  Trash2,
  UserRound,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent } from "react";

import type { MedicalAssistantChatMessage, MedicalAssistantChatResult } from "../../lib/cloud-ai-api";
import {
  buildMedicalAssistantRequest,
  exportMedicalAssistantSession,
  isCompleteMedicalAssistantStructure,
  loadMedicalAssistantHistory,
  MEDICAL_ASSISTANT_NOTICE,
  MEDICAL_ASSISTANT_SECTION_TITLES,
  parseMedicalAssistantContent,
  saveMedicalAssistantHistory,
  structuredContentToText,
  type MedicalAssistantHistorySession,
  type MedicalAssistantStructuredContent,
} from "../../lib/medical-assistant";
import { Button } from "../ui/button";

const WELCOME_MESSAGE = [
  "你好，我是智能 AI 医学助手。",
  "我支持医学范围内问答与健康知识解释，协助理解医学术语，并重点支持消化内镜、病例复核和报告建议，也可以解答本工作站的使用流程。",
  "请勿输入姓名、电话、身份证号、病历号等患者身份信息。",
  "",
  MEDICAL_ASSISTANT_NOTICE,
].join("\n");
const MAX_DRAFT_CHARS = 2_000;

const QUICK_TASKS = [
  { label: "解读当前 AI 发现", prompt: "请仅依据已确认的当前病例脱敏摘要，解释本地 AI 发现的临床复核意义，并明确哪些结论不能由现有证据得出。", icon: Stethoscope },
  { label: "生成医生复核清单", prompt: "请根据当前病例脱敏摘要，生成一份可逐项执行的医生复核清单，按证据核对、影像质量、病灶复核和信息补充排序。", icon: ClipboardCheck },
  { label: "整理报告建议", prompt: "请把当前病例脱敏摘要整理为报告草稿建议，保持事实、推测和信息缺口分离，不新增尺寸、部位、病理或处置事实。", icon: FileSearch },
  { label: "查找信息缺口", prompt: "请检查当前病例脱敏摘要中影响复核和报告形成的信息缺口，并说明每项缺口为什么重要、建议如何补充。", icon: ListChecks },
] as const;

const COMMON_QUESTIONS = [
  "如何复核疑似息肉候选？",
  "报告 OCR 识别错误时怎么处理？",
  "三维空间预览能说明什么？",
] as const;

type ChatEntry = MedicalAssistantChatMessage & {
  id: string;
  provider?: string;
  model?: string;
  contextVersion?: string;
  safetyFallback?: boolean;
};

type AssistantDialogMode = "compact" | "standard" | "fullscreen";

export type AssistantReportAddition = {
  sourceText: string;
  structured: MedicalAssistantStructuredContent;
  provider: string;
  model: string;
  generatedAt: string;
  contextVersion: string;
};

export type AssistantLocalDocument = {
  name: string;
  summary: string;
};

const initialMessages = (): ChatEntry[] => [{
  id: "medical-assistant-welcome",
  role: "assistant",
  content: WELCOME_MESSAGE,
}];

function historyMessages(messages: ChatEntry[]): MedicalAssistantChatMessage[] {
  return messages
    .filter((message) => message.id !== "medical-assistant-welcome")
    .map(({ role, content }) => ({ role, content }));
}

function entriesFromHistory(messages: MedicalAssistantChatMessage[]): ChatEntry[] {
  return [
    ...initialMessages(),
    ...messages.map((message) => ({ ...message, id: crypto.randomUUID() })),
  ];
}

function sectionTone(title: string): string {
  if (title === "不能确定的内容" || title === "需要补充的信息") return "border-review/30 bg-review/5";
  if (title === "建议采取的下一步") return "border-ai/30 bg-ai/5";
  return "border-line bg-panel-float";
}

function inlineEmphasis(text: string) {
  return text.split(/(\*\*[^*]+\*\*)/g).filter(Boolean).map((part, index) => {
    const match = part.match(/^\*\*(.+)\*\*$/);
    return match
      ? <strong key={`${part}-${index}`} className="font-semibold text-ink">{match[1]}</strong>
      : <span key={`${part}-${index}`}>{part}</span>;
  });
}

function assistantSubheading(text: string): string | null {
  const trimmed = text.trim();
  const bold = trimmed.match(/^\*{1,2}(.+?)\*{1,2}[:：]?$/);
  if (bold) return bold[1].trim();
  if (trimmed.length <= 32 && /[:：]$/.test(trimmed) && !/[。！？]$/.test(trimmed)) {
    return trimmed.replace(/[:：]$/, "").trim();
  }
  if (
    trimmed.length <= 28
    && !/[。！？；：]$/.test(trimmed)
    && /^(?:常见|可能|建议|需要|不能|注意|下一步|处理|复核|调整|危险信号)/.test(trimmed)
  ) {
    return trimmed;
  }
  return null;
}

function AssistantSectionHeading({ children, level = 3 }: { children: string; level?: 3 | 4 }) {
  const className = level === 3
    ? "flex items-center gap-2 text-[16px] font-semibold leading-7 text-ink"
    : "mt-2 flex items-center gap-2 text-[15px] font-semibold leading-6 text-ink";
  const content = <>
    <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-ai" aria-hidden="true" />
    <span>{inlineEmphasis(children)}</span>
  </>;
  return level === 3
    ? <h3 className={className}>{content}</h3>
    : <h4 className={className}>{content}</h4>;
}

function StructuredAssistantSection({ title, items }: { title: string; items: string[] }) {
  return <section className={`rounded-workstation border px-4 py-3 ${sectionTone(title)}`}>
    <AssistantSectionHeading>{title}</AssistantSectionHeading>
    <div className="mt-1.5 space-y-1.5">
      {items.map((item, index) => {
        const text = item.trim().replace(/^(?:[-•·]|[*](?![*]))\s*/, "");
        const subheading = assistantSubheading(text);
        return subheading
          ? <AssistantSectionHeading key={`${title}-${index}`} level={4}>{subheading}</AssistantSectionHeading>
          : <p key={`${title}-${index}`} className="text-[14px] leading-7 text-muted">{inlineEmphasis(text)}</p>;
      })}
    </div>
  </section>;
}

function AssistantMessageCopy({ content }: { content: string }) {
  const lines = content.split(/\r?\n/);
  let visibleLineIndex = 0;

  return <div className="assistant-message-copy">
    {lines.map((line, index) => {
      const text = line.trim();
      if (!text) return <div key={`space-${index}`} className="h-2" aria-hidden="true" />;
      if (/^-{3,}$/.test(text)) return <hr key={`rule-${index}`} className="my-3 border-line" />;

      const firstVisibleLine = visibleLineIndex++ === 0;
      const markdownHeading = text.match(/^#{1,3}\s+(.+)$/);
      const standaloneBold = text.match(/^\*\*(.+?)\*\*[:：]?$/);
      const shortHeading = text.length <= 28 && /[:：]$/.test(text) && !/[。！？!?]$/.test(text);
      if (markdownHeading || standaloneBold || shortHeading || (firstVisibleLine && /^你好[，,]/.test(text))) {
        const heading = markdownHeading?.[1] || standaloneBold?.[1] || text.replace(/[:：]$/, "");
        return <h3 key={`heading-${index}`} className={firstVisibleLine ? "text-base font-semibold leading-7 text-ink" : "mt-1 text-[15px] font-semibold leading-6 text-ink"}>
          {inlineEmphasis(heading)}
        </h3>;
      }

      const bullet = text.match(/^(?:[-•·]|[*](?![*]))\s*(.+)$/);
      if (bullet) {
        const subheading = assistantSubheading(bullet[1]);
        return subheading
          ? <AssistantSectionHeading key={`bullet-heading-${index}`} level={4}>{subheading}</AssistantSectionHeading>
          : <p key={`bullet-paragraph-${index}`} className="text-[14px] leading-7 text-muted">{inlineEmphasis(bullet[1])}</p>;
      }

      const numbered = text.match(/^(\d+[.、])\s*(.+)$/);
      if (numbered) {
        return <div key={`number-${index}`} className="flex gap-2.5 text-[14px] leading-6 text-muted">
          <span className="shrink-0 font-medium text-ai">{numbered[1]}</span>
          <span className="min-w-0">{inlineEmphasis(numbered[2])}</span>
        </div>;
      }

      return <p key={`paragraph-${index}`} className="text-[14px] leading-7 text-muted">
        {inlineEmphasis(text)}
      </p>;
    })}
  </div>;
}

function friendlyAssistantFailure(error: unknown): string {
  const message = error instanceof Error ? error.message : "";
  if (/API Key|凭据|模型权限/.test(message)) return "智能服务凭据暂不可用，请在“智能服务”中检查配置后重试。";
  if (/网络|连接|频繁|额度|服务商/.test(message)) return "智能服务暂时没有完成本次回答，请稍后重试。";
  return "本次回答暂未完成，可以重新编辑问题后再试一次。";
}

export function MedicalAssistantChatDialog({
  open,
  configured,
  providerLabel,
  model,
  caseScopeId,
  caseScopeLabel,
  deidentifiedCaseContext,
  onSend,
  onCancel,
  onReadLocalDocument,
  onAppendToReport,
  onOpenSettings,
  onClose,
}: {
  open: boolean;
  configured: boolean;
  providerLabel: string;
  model: string;
  caseScopeId?: string | null;
  caseScopeLabel?: string;
  deidentifiedCaseContext?: string;
  onSend: (messages: MedicalAssistantChatMessage[], requestId: string) => Promise<MedicalAssistantChatResult>;
  onCancel: (requestId: string) => Promise<boolean>;
  onReadLocalDocument: () => Promise<AssistantLocalDocument | null>;
  onAppendToReport: (addition: AssistantReportAddition) => void;
  onOpenSettings: () => void;
  onClose: () => void;
}) {
  const scopeKey = caseScopeId ? `case:${caseScopeId}` : "general";
  const scopeLabel = caseScopeId
    ? `通用医学问答 · 可选引用${caseScopeLabel || "当前病例（脱敏）"}`
    : "通用医学问答";
  const [messages, setMessages] = useState<ChatEntry[]>(initialMessages);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [statusMessage, setStatusMessage] = useState("");
  const [generationStage, setGenerationStage] = useState("");
  const [generationProgress, setGenerationProgress] = useState(0);
  const [streamingEntryId, setStreamingEntryId] = useState<string | null>(null);
  const [welcomeVisible, setWelcomeVisible] = useState(false);
  const [contextPreviewOpen, setContextPreviewOpen] = useState(false);
  const [confirmedContextSnapshot, setConfirmedContextSnapshot] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [sessions, setSessions] = useState<MedicalAssistantHistorySession[]>([]);
  const [sessionId, setSessionId] = useState<string>(() => crypto.randomUUID());
  const [hydratedScope, setHydratedScope] = useState("");
  const [pendingAppend, setPendingAppend] = useState<ChatEntry | null>(null);
  const [localDocument, setLocalDocument] = useState<AssistantLocalDocument | null>(null);
  const [pendingLocalDocument, setPendingLocalDocument] = useState<AssistantLocalDocument | null>(null);
  const [localDocumentBusy, setLocalDocumentBusy] = useState(false);
  const [dialogMode, setDialogMode] = useState<AssistantDialogMode>("standard");
  const messageEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const requestSequence = useRef(0);
  const requestLock = useRef(false);
  const activeNativeRequestId = useRef<string | null>(null);
  const retryMessageId = useRef<string | null>(null);
  const progressTimers = useRef<number[]>([]);
  const revealTimer = useRef<number | null>(null);

  const clearGenerationTimers = () => {
    progressTimers.current.forEach((timer) => window.clearTimeout(timer));
    progressTimers.current = [];
    if (revealTimer.current !== null) window.clearInterval(revealTimer.current);
    revealTimer.current = null;
  };

  useEffect(() => () => clearGenerationTimers(), []);

  useEffect(() => {
    if (!open || welcomeVisible) return;
    const timer = window.setTimeout(() => setWelcomeVisible(true), 800);
    return () => window.clearTimeout(timer);
  }, [open, welcomeVisible]);

  useEffect(() => {
    requestSequence.current += 1;
    const activeRequestId = activeNativeRequestId.current;
    activeNativeRequestId.current = null;
    requestLock.current = false;
    clearGenerationTimers();
    setBusy(false);
    setStreamingEntryId(null);
    setConfirmedContextSnapshot("");
    setContextPreviewOpen(false);
    setHistoryOpen(false);
    const stored = loadMedicalAssistantHistory();
    setSessions(stored);
    setSessionId(crypto.randomUUID());
    setMessages(initialMessages());
    setHydratedScope(scopeKey);
    setDraft("");
    setError("");
    setStatusMessage("");
    setLocalDocument(null);
    setPendingLocalDocument(null);
    setLocalDocumentBusy(false);
    if (activeRequestId) void onCancel(activeRequestId);
  }, [scopeKey]);

  useEffect(() => {
    if (!confirmedContextSnapshot || confirmedContextSnapshot === deidentifiedCaseContext) return;
    requestSequence.current += 1;
    const activeRequestId = activeNativeRequestId.current;
    activeNativeRequestId.current = null;
    clearGenerationTimers();
    setBusy(false);
    if (streamingEntryId) setMessages((current) => current.filter((message) => message.id !== streamingEntryId));
    setStreamingEntryId(null);
    setConfirmedContextSnapshot("");
    setStatusMessage("当前病例证据已更新，请重新预览并确认脱敏摘要。");
    if (activeRequestId) void onCancel(activeRequestId);
  }, [confirmedContextSnapshot, deidentifiedCaseContext, onCancel, streamingEntryId]);

  useEffect(() => {
    if (hydratedScope !== scopeKey || busy || streamingEntryId) return;
    const persistedMessages = historyMessages(messages);
    if (!persistedMessages.length) return;
    const now = new Date().toISOString();
    setSessions((current) => {
      const existing = current.find((session) => session.id === sessionId);
      const nextSession: MedicalAssistantHistorySession = {
        id: sessionId,
        scopeKey,
        scopeLabel,
        createdAt: existing?.createdAt || now,
        updatedAt: now,
        messages: persistedMessages,
      };
      const next = [nextSession, ...current.filter((session) => session.id !== sessionId)];
      saveMedicalAssistantHistory(next);
      return next;
    });
  }, [busy, hydratedScope, messages, scopeKey, scopeLabel, sessionId, streamingEntryId]);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => inputRef.current?.focus(), 80);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    messageEndRef.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [busy, messages, open, welcomeVisible]);

  useEffect(() => {
    if (!open) return;
    const closeOnEscape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape" || busy) return;
      event.preventDefault();
      if (pendingAppend) setPendingAppend(null);
      else if (contextPreviewOpen) setContextPreviewOpen(false);
      else if (historyOpen) setHistoryOpen(false);
      else onClose();
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [busy, contextPreviewOpen, historyOpen, onClose, open, pendingAppend]);

  const scopedSessions = useMemo(
    () => sessions.filter((session) => session.scopeKey === scopeKey),
    [scopeKey, sessions],
  );

  if (!open) return null;

  const contextConfirmed = Boolean(
    confirmedContextSnapshot
    && deidentifiedCaseContext
    && confirmedContextSnapshot === deidentifiedCaseContext,
  );
  const combinedContext = [
    contextConfirmed ? confirmedContextSnapshot : "",
    localDocument ? `【经用户确认的本地资料脱敏结构化摘要】\n${localDocument.summary}` : "",
  ].filter(Boolean).join("\n\n");

  const stopGeneration = () => {
    if (!busy) return;
    requestSequence.current += 1;
    const nativeRequestId = activeNativeRequestId.current;
    activeNativeRequestId.current = null;
    clearGenerationTimers();
    if (streamingEntryId) setMessages((current) => current.filter((message) => message.id !== streamingEntryId));
    setStreamingEntryId(null);
    setBusy(false);
    setGenerationStage("");
    setGenerationProgress(0);
    setStatusMessage("已停止本次生成，后续返回内容不会写入当前会话。");
    if (nativeRequestId) void onCancel(nativeRequestId);
    window.setTimeout(() => inputRef.current?.focus(), 0);
  };

  const revealResult = (
    result: MedicalAssistantChatResult,
    requestId: number,
    contextVersion: string,
    requiresStructuredResponse: boolean,
  ) => new Promise<void>((resolve) => {
    const entryId = crypto.randomUUID();
    const fullContent = result.content.trim();
    let visibleLength = 0;
    setMessages((current) => [...current, {
      id: entryId,
      role: "assistant",
      content: "",
      provider: result.provider,
      model: result.model,
      contextVersion: contextVersion || undefined,
      safetyFallback: result.safetyFallback,
    }]);
    setStreamingEntryId(entryId);
    setGenerationStage(requiresStructuredResponse ? "正在呈现结构化复核建议" : "正在呈现医学回答");
    setGenerationProgress(92);
    revealTimer.current = window.setInterval(() => {
      if (requestSequence.current !== requestId) {
        clearGenerationTimers();
        resolve();
        return;
      }
      visibleLength = Math.min(fullContent.length, visibleLength + Math.max(10, Math.ceil(fullContent.length / 75)));
      setMessages((current) => current.map((message) => (
        message.id === entryId ? { ...message, content: fullContent.slice(0, visibleLength) } : message
      )));
      if (visibleLength >= fullContent.length) {
        clearGenerationTimers();
        setStreamingEntryId(null);
        setGenerationProgress(100);
        resolve();
      }
    }, 28);
  });

  const requestAssistant = async (
    requestMessages: MedicalAssistantChatMessage[],
    contextVersion = "",
    requiresStructuredResponse = false,
  ) => {
    const requestId = requestSequence.current + 1;
    const nativeRequestId = crypto.randomUUID();
    requestSequence.current = requestId;
    activeNativeRequestId.current = nativeRequestId;
    clearGenerationTimers();
    setError("");
    setStatusMessage("");
    setBusy(true);
    setGenerationStage(requiresStructuredResponse ? "正在整理已确认的脱敏证据" : "正在理解医学问题");
    setGenerationProgress(18);
    progressTimers.current = [
      window.setTimeout(() => {
        if (requestSequence.current !== requestId) return;
        setGenerationStage(requiresStructuredResponse ? "正在生成医生复核重点" : "正在组织医学知识");
        setGenerationProgress(48);
      }, 900),
      window.setTimeout(() => {
        if (requestSequence.current !== requestId) return;
        setGenerationStage(requiresStructuredResponse ? "正在检查医学边界与信息缺口" : "正在检查回答准确性与安全边界");
        setGenerationProgress(72);
      }, 2100),
    ];
    try {
      const result = await onSend(requestMessages, nativeRequestId);
      if (requestSequence.current !== requestId) return;
      if (requiresStructuredResponse && !isCompleteMedicalAssistantStructure(result.content)) {
        throw new Error("智能服务未返回完整的五段式复核内容，本次结果未写入会话，请重试。");
      }
      clearGenerationTimers();
      await revealResult(result, requestId, contextVersion, requiresStructuredResponse);
      if (requestSequence.current !== requestId) return;
      setStatusMessage(result.safetyFallback
        ? "AI 建议已生成完毕，内容已按安全边界整理，可继续追问。"
        : requiresStructuredResponse
          ? "AI 建议已生成完毕，可继续追问或加入待确认报告草稿。"
          : "AI 医学回答已生成完毕，可继续追问。");
    } catch (caught) {
      if (requestSequence.current !== requestId) return;
      setError(friendlyAssistantFailure(caught));
    } finally {
      if (requestSequence.current === requestId) {
        activeNativeRequestId.current = null;
        clearGenerationTimers();
        setBusy(false);
        setGenerationStage("");
        setGenerationProgress(0);
        window.setTimeout(() => inputRef.current?.focus(), 0);
      }
    }
  };

  const send = async () => {
    const text = draft.trim();
    if (!text || busy || requestLock.current || !configured) return;
    requestLock.current = true;
    const reusePendingQuestion = Boolean(
      retryMessageId.current
      && retryMessageId.current === messages.at(-1)?.id
      && messages.at(-1)?.role === "user"
      && messages.at(-1)?.content.trim() === text,
    );
    const userEntry: ChatEntry = { id: crypto.randomUUID(), role: "user", content: text };
    const conversationHistory = historyMessages(messages);
    const requestPlan = buildMedicalAssistantRequest(
      conversationHistory,
      text,
      reusePendingQuestion,
      combinedContext,
    );
    retryMessageId.current = null;
    if (!reusePendingQuestion) setMessages((current) => [...current, userEntry]);
    setDraft("");
    try {
      await requestAssistant(
        requestPlan.messages,
        requestPlan.contextVersion,
        requestPlan.requiresStructuredResponse,
      );
    } finally {
      requestLock.current = false;
    }
  };

  const retry = async () => {
    if (busy || !configured) return;
    const lastUser = [...messages].reverse().find((message) => message.role === "user");
    if (!lastUser) return;
    retryMessageId.current = lastUser.id;
    setDraft(lastUser.content);
    setError("");
    window.setTimeout(() => inputRef.current?.focus(), 0);
  };

  const handleInputKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    void send();
  };

  const resetConversation = () => {
    if (busy) return;
    setSessionId(crypto.randomUUID());
    retryMessageId.current = null;
    setMessages(initialMessages());
    setWelcomeVisible(false);
    setDraft("");
    setError("");
    setStatusMessage("");
    setConfirmedContextSnapshot("");
    setLocalDocument(null);
    setPendingLocalDocument(null);
    window.setTimeout(() => inputRef.current?.focus(), 0);
  };

  const readLocalDocument = async () => {
    if (busy || localDocumentBusy) return;
    setLocalDocumentBusy(true);
    setError("");
    setStatusMessage("正在本机读取资料并提取脱敏结构化摘要。");
    try {
      const document = await onReadLocalDocument();
      if (!document) {
        setStatusMessage("");
        return;
      }
      setPendingLocalDocument(document);
      setStatusMessage("");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "本地资料读取未完成，请检查文件格式或换一份清晰资料后重试。");
      setStatusMessage("");
    } finally {
      setLocalDocumentBusy(false);
      window.setTimeout(() => inputRef.current?.focus(), 0);
    }
  };

  const choosePrompt = (prompt: string, requiresCase = false) => {
    setDraft(prompt);
    setError("");
    if (requiresCase && deidentifiedCaseContext && !contextConfirmed) setContextPreviewOpen(true);
    else window.setTimeout(() => inputRef.current?.focus(), 0);
  };

  const openSession = (session: MedicalAssistantHistorySession) => {
    if (busy) return;
    setSessionId(session.id);
    setMessages(entriesFromHistory(session.messages));
    setHistoryOpen(false);
    setError("");
    setStatusMessage("已恢复本地会话。");
  };

  const deleteSession = (id: string) => {
    const next = sessions.filter((session) => session.id !== id);
    saveMedicalAssistantHistory(next);
    setSessions(next);
    if (id === sessionId) resetConversation();
  };

  const confirmReportAppend = () => {
    if (!pendingAppend) return;
    if (!pendingAppend.contextVersion || pendingAppend.contextVersion !== deidentifiedCaseContext || !isCompleteMedicalAssistantStructure(pendingAppend.content)) {
      setPendingAppend(null);
      setStatusMessage("病例证据已变化或回复结构不完整，已阻止加入报告草稿。");
      return;
    }
    const structured = parseMedicalAssistantContent(pendingAppend.content);
    onAppendToReport({
      sourceText: pendingAppend.content,
      structured,
      provider: pendingAppend.provider || providerLabel,
      model: pendingAppend.model || model,
      generatedAt: new Date().toISOString(),
      contextVersion: pendingAppend.contextVersion,
    });
    setPendingAppend(null);
    setStatusMessage("已加入待确认报告草稿，医生保存或签署前仍可修改。");
  };

  const dialogSizeClass = dialogMode === "fullscreen"
    ? "h-full w-full max-w-none rounded-none"
    : dialogMode === "compact"
      ? "h-[min(680px,calc(100vh-32px))] w-[min(760px,calc(100vw-32px))] rounded-workstation"
      : "h-[min(820px,calc(100vh-32px))] w-[min(1280px,calc(100vw-32px))] resize rounded-workstation";

  return <div className={`dialog-backdrop fixed inset-0 z-50 flex items-center justify-center ${dialogMode === "fullscreen" ? "p-0" : "p-4"}`}>
    <section role="dialog" aria-modal="true" aria-labelledby="medical-assistant-title" className={`medical-assistant-dialog flex min-h-[520px] min-w-[640px] max-h-full max-w-full flex-col overflow-hidden border border-line-strong bg-panel ${dialogSizeClass}`}>
      <header className="flex shrink-0 items-center justify-between border-b border-line px-5 py-4">
        <div className="flex min-w-0 items-center gap-3">
          <div className="brand-flow flex h-9 w-9 shrink-0 items-center justify-center rounded-workstation border border-ai/45 bg-ai/10 text-ai"><Sparkles size={18} /></div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 id="medical-assistant-title" className="text-lg font-semibold text-ink">智能 AI 医学助手</h2>
              <span className={`rounded-workstation border px-2 py-0.5 text-[11px] ${configured ? "border-confirmed/30 bg-confirmed/5 text-confirmed" : "border-review/35 bg-review/5 text-review"}`}>{configured ? "智能服务已就绪" : "等待配置智能服务"}</span>
              <span className="rounded-workstation border border-line px-2 py-0.5 text-[11px] text-muted">{contextConfirmed ? "已引用当前病例" : "通用医学咨询"}</span>
            </div>
            <p className="mt-1 truncate text-[13px] text-muted">{configured ? `${providerLabel} · ${model}` : "配置并测试连接后即可开始对话"}</p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button size="compact" variant="ghost" disabled={busy} title="查看本地会话历史" onClick={() => setHistoryOpen(true)}><History size={15} />历史</Button>
          <Button size="compact" variant="ghost" disabled={busy} title="开始新的本地会话" onClick={resetConversation}><Eraser size={15} />新会话</Button>
          <Button size="icon" variant="ghost" title="紧凑窗口，仅显示对话区域" onClick={() => setDialogMode("compact")}><Minimize2 size={16} /></Button>
          <Button size="icon" variant="ghost" title={dialogMode === "fullscreen" ? "恢复标准窗口" : "全屏显示"} onClick={() => setDialogMode(dialogMode === "fullscreen" ? "standard" : "fullscreen")}><Maximize2 size={16} /></Button>
          <Button size="icon" variant="ghost" disabled={busy} title="关闭智能助手" onClick={onClose}><X size={17} /></Button>
        </div>
      </header>

      <div className={`assistant-main-layout grid min-h-0 flex-1 ${dialogMode === "compact" ? "grid-cols-1" : "grid-cols-[minmax(0,1fr)_248px]"}`}>
        <div className="min-h-0 overflow-y-auto bg-canvas/60 px-5 py-5" aria-live="polite">
          <div className="mx-auto flex w-full max-w-4xl flex-col gap-4">
            {!welcomeVisible ? <article className="flex items-start gap-3" aria-label="智能医学助手正在初始化">
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-workstation border border-ai/35 bg-ai/10 text-ai"><LoaderCircle className="animate-spin" size={16} /></div>
              <div className="w-72 rounded-workstation border border-line bg-panel-muted px-4 py-3">
                <p className="text-sm font-medium text-ink">正在准备医学问答界面</p>
                <p className="mt-1 text-xs text-muted">载入使用说明与隐私提示</p>
                <div className="mt-3 h-1 overflow-hidden rounded-full bg-panel-float"><span className="assistant-init-progress block h-full origin-left rounded-full bg-ai" /></div>
              </div>
            </article> : null}
            {messages.map((message) => {
              if (message.id === "medical-assistant-welcome" && !welcomeVisible) return null;
              const structured = message.role === "assistant" && message.id !== "medical-assistant-welcome"
                ? parseMedicalAssistantContent(message.content)
                : null;
              const hasStructuredSections = structured && MEDICAL_ASSISTANT_SECTION_TITLES.some((title) => structured[title].length);
              return <article key={message.id} className={`flex items-start gap-3 ${message.role === "user" ? "flex-row-reverse" : ""} ${message.id === "medical-assistant-welcome" ? "assistant-welcome-enter" : ""}`}>
                <div className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-workstation border ${message.role === "assistant" ? "border-ai/35 bg-ai/10 text-ai" : "border-line-strong bg-panel-float text-ink"}`}>{message.role === "assistant" ? <Bot size={16} /> : <UserRound size={16} />}</div>
                <div className={`max-w-[90%] rounded-workstation border px-4 py-3 ${message.role === "assistant" ? "border-line bg-panel-muted" : "border-action/35 bg-action/10"}`}>
                  {hasStructuredSections ? <div className="space-y-2">
                    {MEDICAL_ASSISTANT_SECTION_TITLES.filter((title) => structured[title].length).map((title) => <StructuredAssistantSection key={title} title={title} items={structured[title]} />)}
                  </div> : <AssistantMessageCopy content={message.content} />}
                  {message.provider ? <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2">
                    <p className="text-[10px] text-subtle">{message.safetyFallback ? "医学安全整理已完成" : `${message.provider} · ${message.model}`}</p>
                    {caseScopeId && !message.safetyFallback && message.content && message.contextVersion === deidentifiedCaseContext && isCompleteMedicalAssistantStructure(message.content) ? <Button size="compact" variant="ghost" disabled={busy} onClick={() => setPendingAppend(message)}><FilePlus2 size={13} />加入报告草稿</Button> : null}
                  </div> : null}
                </div>
              </article>;
            })}
            {busy ? <article className="flex items-start gap-3">
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-workstation border border-ai/35 bg-ai/10 text-ai"><Bot size={16} /></div>
              <div className="w-80 rounded-workstation border border-line bg-panel-muted px-4 py-3">
                <div className="flex items-center justify-between gap-3 text-sm text-muted"><span className="flex items-center gap-2"><LoaderCircle className="animate-spin text-ai" size={15} />{generationStage || "正在生成"}</span><button type="button" onClick={stopGeneration} className="flex items-center gap-1 text-xs text-review hover:text-ink"><Square size={11} />停止生成</button></div>
                <div className="mt-3 h-1 overflow-hidden rounded-full bg-panel-float"><span className="block h-full rounded-full bg-ai transition-[width] duration-200" style={{ width: `${generationProgress}%` }} /></div>
              </div>
            </article> : null}
            {statusMessage ? <div className="ml-11 rounded-workstation border border-ai/25 bg-ai/5 px-3 py-2 text-xs text-ai">{statusMessage}</div> : null}
            {error ? <div role="status" className="ml-11 flex items-start justify-between gap-3 rounded-workstation border border-review/30 bg-review/5 px-4 py-3 text-xs leading-5 text-review"><span>{error}</span><Button size="compact" variant="ghost" disabled={busy} onClick={() => void retry()}>重新编辑</Button></div> : null}
            <div ref={messageEndRef} />
          </div>
        </div>

        <aside className={`assistant-sidebar min-h-0 overflow-y-auto border-l border-line bg-panel px-3 py-4 ${dialogMode === "compact" ? "hidden" : ""}`}>
          <p className="px-1 text-xs font-semibold text-muted">咨询模式</p>
          <div className="mt-2 rounded-workstation border border-line bg-panel-muted p-3">
            <p className="text-sm font-medium text-ink">通用医学咨询</p>
            <p className="mt-1 text-xs leading-5 text-muted">即使已选择病例，也可以直接咨询任意医学范围问题。</p>
            {deidentifiedCaseContext ? <button type="button" onClick={() => {
              if (contextConfirmed) {
                setConfirmedContextSnapshot("");
                setStatusMessage("已切换为通用医学咨询，后续问题不会引用病例摘要。");
                window.setTimeout(() => inputRef.current?.focus(), 0);
              } else {
                setContextPreviewOpen(true);
              }
            }} className={`mt-2 w-full rounded-workstation border px-2.5 py-2 text-left text-[13px] leading-5 transition-colors ${contextConfirmed ? "border-confirmed/35 bg-confirmed/5 text-confirmed" : "border-ai/30 bg-ai/5 text-ai hover:border-ai/55"}`}>
              {contextConfirmed ? "停止引用病例，切换通用咨询" : "需要时引用当前病例摘要"}
            </button> : <p className="mt-2 text-xs leading-5 text-muted">当前没有可引用的病例摘要，不影响通用医学咨询。</p>}
          </div>
          <p className="mt-5 px-1 text-xs font-semibold text-muted">病例快捷任务</p>
          <div className="mt-2 space-y-2">
            {QUICK_TASKS.map((task) => <button key={task.label} type="button" disabled={!deidentifiedCaseContext || busy} onClick={() => choosePrompt(task.prompt, true)} className="medical-assistant-quick-task flex w-full items-center gap-2 rounded-workstation border border-line bg-panel-muted px-3 py-2.5 text-left text-[13px] text-muted transition-colors hover:border-ai/40 hover:text-ink disabled:cursor-not-allowed">
              <task.icon className="shrink-0 text-ai" size={14} />{task.label}
            </button>)}
          </div>
          <p className="mt-5 px-1 text-xs font-semibold text-muted">常见问题</p>
          <div className="mt-2 flex flex-col gap-2">
            {COMMON_QUESTIONS.map((question) => <button key={question} type="button" disabled={busy} onClick={() => choosePrompt(question)} className="rounded-workstation border border-line px-3 py-2.5 text-left text-xs leading-5 text-muted transition-colors hover:border-line-strong hover:bg-panel-float hover:text-ink">{question}</button>)}
          </div>
        </aside>
      </div>

      <footer className="shrink-0 border-t border-line bg-panel px-5 py-4">
        <div className="mx-auto w-full max-w-4xl">
          {!configured ? <div className="mb-3 flex items-center justify-between gap-3 rounded-workstation border border-review/35 bg-review/5 px-3 py-2 text-xs text-review"><span>智能服务尚未配置或连接测试未通过。</span><Button size="compact" variant="quiet" onClick={onOpenSettings}><Settings2 size={14} />打开智能服务设置</Button></div> : null}
          {localDocument ? <div className="mb-2 flex items-center justify-between gap-3 rounded-workstation border border-ai/30 bg-ai/5 px-3 py-2 text-xs"><span className="min-w-0 truncate text-ai">已引用本地资料：{localDocument.name}</span><Button size="compact" variant="ghost" disabled={busy} onClick={() => setLocalDocument(null)}>移除</Button></div> : null}
          <div className="assistant-composer grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-2 rounded-workstation border border-line-strong bg-panel-float p-2 focus-within:border-ai/55">
            <Button className="assistant-document-button h-11 px-3" size="compact" variant="ghost" title="导入并读取本地资料" disabled={busy || localDocumentBusy} onClick={() => void readLocalDocument()}>{localDocumentBusy ? <LoaderCircle className="animate-spin" size={17} /> : <FilePlus2 size={17} />}<span>导入资料</span></Button>
            <textarea
              ref={inputRef}
              value={draft}
              rows={2}
              maxLength={MAX_DRAFT_CHARS}
              disabled={!configured}
              placeholder={configured ? (busy ? "AI 正在回答，可先输入下一条医学问题" : "输入医学或工作站使用问题，Enter 发送，Shift+Enter 换行") : "请先配置智能服务"}
              onChange={(event) => { setDraft(event.target.value); setError(""); setStatusMessage(""); }}
              onKeyDown={handleInputKeyDown}
              className="max-h-32 min-h-[52px] min-w-0 resize-none bg-transparent px-2 py-2 text-[15px] leading-6 text-ink outline-none placeholder:text-muted disabled:cursor-not-allowed disabled:opacity-60"
            />
            <Button className="h-11 w-11" size="icon" title="发送消息" disabled={!configured || busy || !draft.trim()} onClick={() => void send()}>{busy ? <LoaderCircle className="animate-spin" size={17} /> : <SendHorizontal size={17} />}</Button>
          </div>
          <div className="mt-2 flex items-center justify-between gap-3 text-[11px] leading-4 text-subtle">
            <span className="flex items-center gap-1"><ShieldCheck size={12} />{busy ? "AI 正在回答，输入框仍可编辑；生成完成后即可发送下一题。" : "本地资料先在本机解析；仅发送经确认的脱敏结构化摘要，不上传影像、PDF、OCR 段落原文或患者标识。"}</span>
            <span>{draft.length}/{MAX_DRAFT_CHARS}</span>
          </div>
        </div>
      </footer>

      {contextPreviewOpen ? <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/65 p-5">
        <section role="dialog" aria-modal="true" aria-labelledby="context-preview-title" className="w-full max-w-2xl rounded-workstation border border-line-strong bg-panel p-5">
          <div className="flex items-start justify-between gap-4">
            <div><h3 id="context-preview-title" className="text-base font-semibold text-ink">确认引用当前病例摘要</h3><p className="mt-1 text-xs text-muted">下方是本次可能发送给智能服务的完整内容。仅含本地模型事实、结构化 OCR 事实和脱敏复核文字，不含姓名、检查编号、路径、图片、PDF 或 OCR 段落原文。</p></div>
            <Button size="icon" variant="ghost" onClick={() => setContextPreviewOpen(false)}><X size={16} /></Button>
          </div>
          <pre className="mt-4 max-h-[48vh] overflow-auto whitespace-pre-wrap rounded-workstation border border-line bg-canvas p-4 text-xs leading-5 text-muted">{deidentifiedCaseContext || "当前没有可引用的脱敏病例证据。"}</pre>
          <div className="mt-4 flex justify-end gap-2"><Button variant="ghost" onClick={() => setContextPreviewOpen(false)}>暂不引用</Button><Button disabled={!deidentifiedCaseContext} onClick={() => { setConfirmedContextSnapshot(deidentifiedCaseContext || ""); setContextPreviewOpen(false); setStatusMessage("已确认引用当前版本的病例脱敏结构化摘要。"); window.setTimeout(() => inputRef.current?.focus(), 0); }}><ShieldCheck size={15} />确认引用当前版本</Button></div>
        </section>
      </div> : null}

      {pendingLocalDocument ? <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/65 p-5">
        <section role="dialog" aria-modal="true" aria-labelledby="local-document-preview-title" className="w-full max-w-2xl rounded-workstation border border-line-strong bg-panel p-5">
          <div className="flex items-start justify-between gap-4">
            <div><h3 id="local-document-preview-title" className="text-base font-semibold text-ink">确认引用本地资料</h3><p className="mt-1 text-xs text-muted">资料已在本机完成 OCR 或文字提取与结构化整理。请检查下方内容；确认后只会把这份脱敏摘要用于当前 AI 对话。</p></div>
            <Button size="icon" variant="ghost" onClick={() => setPendingLocalDocument(null)}><X size={16} /></Button>
          </div>
          <p className="mt-4 text-xs font-medium text-ai">{pendingLocalDocument.name}</p>
          <pre className="mt-2 max-h-[48vh] overflow-auto whitespace-pre-wrap rounded-workstation border border-line bg-canvas p-4 text-xs leading-5 text-muted">{pendingLocalDocument.summary}</pre>
          <div className="mt-4 flex justify-end gap-2"><Button variant="ghost" onClick={() => setPendingLocalDocument(null)}>暂不引用</Button><Button onClick={() => { setLocalDocument(pendingLocalDocument); setPendingLocalDocument(null); setStatusMessage("本地资料脱敏摘要已加入当前对话，可直接提问。"); }}><ShieldCheck size={15} />确认引用脱敏摘要</Button></div>
        </section>
      </div> : null}

      {historyOpen ? <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/65 p-5">
        <section role="dialog" aria-modal="true" aria-labelledby="assistant-history-title" className="flex max-h-[75vh] w-full max-w-2xl flex-col rounded-workstation border border-line-strong bg-panel p-5">
          <div className="flex items-start justify-between gap-4"><div><h3 id="assistant-history-title" className="text-base font-semibold text-ink">本地会话历史</h3><p className="mt-1 text-xs text-muted">仅显示“{scopeLabel}”范围内的会话，内容保存在本机。</p></div><Button size="icon" variant="ghost" onClick={() => setHistoryOpen(false)}><X size={16} /></Button></div>
          <div className="mt-4 min-h-0 flex-1 space-y-2 overflow-auto">
            {scopedSessions.length ? scopedSessions.map((session) => <article key={session.id} className="flex items-center gap-3 rounded-workstation border border-line bg-panel-muted p-3">
              <button type="button" className="min-w-0 flex-1 text-left" onClick={() => openSession(session)}><p className="truncate text-sm text-ink">{session.messages.find((message) => message.role === "user")?.content || "未命名会话"}</p><p className="mt-1 text-[10px] text-subtle">{new Date(session.updatedAt).toLocaleString("zh-CN")} · {session.messages.length} 条消息</p></button>
              <Button size="icon" variant="ghost" title="导出本地会话" onClick={() => exportMedicalAssistantSession(session)}><Download size={15} /></Button>
              <Button size="icon" variant="ghost" title="删除本地会话" onClick={() => deleteSession(session.id)}><Trash2 size={15} /></Button>
            </article>) : <div className="rounded-workstation border border-dashed border-line p-8 text-center text-sm text-subtle">当前范围还没有历史会话。</div>}
          </div>
        </section>
      </div> : null}

      {pendingAppend ? <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/65 p-5">
        <section role="dialog" aria-modal="true" aria-labelledby="assistant-append-title" className="w-full max-w-xl rounded-workstation border border-line-strong bg-panel p-5">
          <h3 id="assistant-append-title" className="text-base font-semibold text-ink">加入待确认报告草稿</h3>
          <p className="mt-2 text-xs leading-5 text-muted">只追加本次 AI 回复中的“建议采取的下一步”和“需要补充的信息”，不会覆盖医生已填写内容，也不会自动保存或签署报告。</p>
          <pre className="mt-4 max-h-64 overflow-auto whitespace-pre-wrap rounded-workstation border border-line bg-canvas p-3 text-xs leading-5 text-muted">{structuredContentToText(parseMedicalAssistantContent(pendingAppend.content))}</pre>
          <div className="mt-4 flex justify-end gap-2"><Button variant="ghost" onClick={() => setPendingAppend(null)}>取消</Button><Button onClick={confirmReportAppend}><FilePlus2 size={15} />确认加入草稿</Button></div>
        </section>
      </div> : null}
    </section>
  </div>;
}
