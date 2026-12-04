export type CloudAiProvider = "deepseek" | "qwen" | "zhipu" | "openai-compatible";
export type CloudAiEvidenceSource = {
  sourceType: "image_ai" | "ocr_document" | "video_review_bundle";
  sourceId: string;
  sourceHash: string;
};

export const cloudAiProviderOptions: Array<{ id: CloudAiProvider; label: string; models: string[] }> = [
  { id: "deepseek", label: "DeepSeek", models: ["deepseek-v4-flash", "deepseek-v4-pro"] },
  { id: "qwen", label: "通义千问", models: ["qwen-flash", "qwen-plus", "qwen-max"] },
  { id: "zhipu", label: "智谱 GLM", models: ["glm-4.7-flash", "glm-4.5-air", "glm-5.2"] },
  { id: "openai-compatible", label: "OpenAI 兼容服务", models: [] },
];

export type CloudAiResult = {
  provider: string;
  model: string;
  content: string;
  notice: string;
  auditDraftId?: string;
  outputSha256?: string;
  generatedAt?: string;
  cacheHit?: boolean;
  validationWarnings?: Array<{ field: string; reason: string }>;
  requestId?: string;
};

export type MedicalAssistantChatMessage = {
  role: "user" | "assistant";
  content: string;
};

export type MedicalAssistantChatResult = {
  provider: string;
  model: string;
  content: string;
  notice: string;
  safetyFallback: boolean;
};

export type CloudAiProgressEvent = {
  requestId: string;
  stage: "checking_local_audit" | "cache_hit" | "calling_cloud_service" | "validating_response" | "writing_local_audit" | "completed";
  progress: number;
  message: string;
};

type CommandError = { code?: string; message?: string; retryable?: boolean };

function isBrowserAuditRuntime(): boolean {
  return window.location.hostname === "127.0.0.1"
    && new URLSearchParams(window.location.search).get("__workstation_audit") === "1";
}

async function sha256Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
}

async function saveBrowserAuditDraft(
  request: Record<string, unknown>,
  content: string,
): Promise<Record<string, unknown>> {
  const providerLabels: Record<string, string> = {
    deepseek: "DeepSeek",
    qwen: "通义千问",
    zhipu: "智谱 GLM",
    "openai-compatible": "OpenAI 兼容服务",
  };
  const response = await fetch(`/api/v1/cases/${encodeURIComponent(String(request.examId || ""))}/external-ai/drafts`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source: request.source ? {
        source_type: (request.source as CloudAiEvidenceSource).sourceType,
        source_id: (request.source as CloudAiEvidenceSource).sourceId,
        source_hash: (request.source as CloudAiEvidenceSource).sourceHash,
      } : undefined,
      ai_run_id: request.source ? undefined : request.aiRunId,
      request_id: request.requestId,
      provider: providerLabels[String(request.provider)] || "DeepSeek",
      model: request.model,
      purpose: "doctor_report_wording",
      prompt_version: "cloud-evidence-report-json-v5",
      service_identity: "browser-audit-isolated-loopback-v1",
      input_sha256: request.inputSha256,
      input_text: request.deidentifiedText,
      output_text: content,
      output_sha256: await sha256Hex(content),
      actor: request.actor,
    }),
  });
  const payload = await response.json().catch(() => null) as Record<string, unknown> | null;
  if (!response.ok || !payload) {
    throw new Error(String(payload?.message || "隔离验收未能写入本地 AI 审计草稿。"));
  }
  return payload;
}

async function invokeBrowserAuditCloudAi<T>(command: string, request: Record<string, unknown>): Promise<T> {
  const auditDelay = command === "cloud_ai_assist_report" ? 350 : command === "cloud_ai_chat" ? 650 : 80;
  await new Promise((resolve) => window.setTimeout(resolve, auditDelay));
  if (command === "cloud_ai_credential_status") {
    return { provider: request.provider, configured: false } as T;
  }
  if (command === "cloud_ai_credential_save") {
    return { provider: request.provider, configured: true } as T;
  }
  if (command === "cloud_ai_credential_delete") {
    return { provider: request.provider, configured: false } as T;
  }
  if (command === "cloud_ai_restore_draft") return null as T;
  if (command === "cloud_ai_test_connection") {
    return {
      provider: request.provider,
      model: request.model,
      content: "隔离验收传输已响应；未访问外部网络。",
      notice: "AI结果仅供医生复核参考，不作为独立诊断结论。",
      requestId: "browser-audit-connection",
    } as T;
  }
  if (command === "cloud_ai_chat") {
    return {
      provider: request.provider,
      model: request.model,
      content: [
        "当前证据",
        "- 当前为隔离界面验收，未访问外部网络，也未读取患者资料。",
        "",
        "可能的复核方向",
        "- 可按影像质量、候选区域和现有报告事实逐项核对。",
        "",
        "需要补充的信息",
        "- 尚需医生结合原始影像与病例资料确认。",
        "",
        "建议采取的下一步",
        "- 先核对当前本地证据，再记录医生复核意见。",
        "",
        "不能确定的内容",
        "- 隔离验收回复不能形成个体诊断或处置结论。",
        "",
        "AI结果仅供医生复核参考，不作为独立诊断结论。",
      ].join("\n"),
      notice: "AI结果仅供医生复核参考，不作为独立诊断结论。",
    } as T;
  }
  if (command === "cloud_ai_cancel_chat") return true as T;
  if (command === "cloud_ai_assist_report") {
    const content = [
      "- [AI结论草稿] 当前本地图像 AI 结果提示存在需要医生定位复核的候选区域。",
      "- [AI复核依据] 依据当前病例已保存的本地图像 AI 结果与候选区域信息。",
      "- [AI建议] 建议医生逐一核对候选框、原始影像与图像质量是否一致。",
      "- [信息缺口] 当前证据未提供病理结果。",
      "- [AI随访提示] 后续处置由医生结合复核结果和必要的病理资料决定。",
      "- [事实引用] F-IMG-001",
      "AI结果仅供医生复核参考，不作为独立诊断结论。",
    ].join("\n");
    const audit = await saveBrowserAuditDraft(request, content);
    return {
      provider: request.provider,
      model: request.model,
      content,
      notice: "AI结果仅供医生复核参考，不作为独立诊断结论。",
      auditDraftId: audit.draft_id,
      outputSha256: audit.output_sha256,
      generatedAt: audit.generated_at,
      cacheHit: false,
      validationWarnings: [],
      requestId: String(request.requestId || "browser-audit-request"),
    } as T;
  }
  throw new Error(`隔离验收传输不支持命令：${command}`);
}

async function invokeCloudAi<T>(command: string, request: object): Promise<T> {
  if (isBrowserAuditRuntime()) {
    return invokeBrowserAuditCloudAi<T>(command, request as Record<string, unknown>);
  }
  if (!("__TAURI_INTERNALS__" in window)) throw new Error("云端智能服务仅可在 Windows 桌面版中调用。");
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    return await invoke<T>(command, { request });
  } catch (error) {
    const payload = error as CommandError;
    throw new Error(payload?.message || (error instanceof Error ? error.message : "云端智能服务调用失败。"));
  }
}

export type CloudAiConfig = { provider: CloudAiProvider; apiKey: string; model: string; endpoint?: string };

export type CloudAiCredentialStatus = { provider: CloudAiProvider; configured: boolean };

export function getCloudAiCredentialStatus(provider: CloudAiProvider, endpoint?: string): Promise<CloudAiCredentialStatus> {
  return invokeCloudAi("cloud_ai_credential_status", { provider, endpoint });
}

export function saveCloudAiCredential(provider: CloudAiProvider, apiKey: string, endpoint?: string): Promise<CloudAiCredentialStatus> {
  return invokeCloudAi("cloud_ai_credential_save", { provider, apiKey, endpoint });
}

export function deleteCloudAiCredential(provider: CloudAiProvider, endpoint?: string): Promise<CloudAiCredentialStatus> {
  return invokeCloudAi("cloud_ai_credential_delete", { provider, endpoint });
}

export function testCloudAiConnection(config: CloudAiConfig): Promise<CloudAiResult> {
  return invokeCloudAi("cloud_ai_test_connection", config);
}

export function chatWithMedicalAssistant(input: CloudAiConfig & {
  messages: MedicalAssistantChatMessage[];
  requestId: string;
}): Promise<MedicalAssistantChatResult> {
  return invokeCloudAi("cloud_ai_chat", input);
}

export function cancelMedicalAssistantChat(requestId: string): Promise<boolean> {
  return invokeCloudAi("cloud_ai_cancel_chat", { requestId });
}

export function assistReportWithCloudAi(input: CloudAiConfig & {
  deidentifiedText: string;
  deidentifiedConfirmed: boolean;
  examId: string;
  aiRunId: string;
  source: CloudAiEvidenceSource;
  requestId: string;
  inputSha256: string;
  actor: string;
}): Promise<CloudAiResult> {
  return invokeCloudAi("cloud_ai_assist_report", input);
}

export function restoreCloudAiDraft(input: Omit<CloudAiConfig, "apiKey"> & {
  deidentifiedText: string;
  examId: string;
  aiRunId: string;
  source: CloudAiEvidenceSource;
  inputSha256: string;
}): Promise<CloudAiResult | null> {
  return invokeCloudAi("cloud_ai_restore_draft", input);
}
