export type DeepSeekModel = "deepseek-v4-flash" | "deepseek-v4-pro";

export type DeepSeekResult = {
  provider: "DeepSeek";
  model: DeepSeekModel;
  content: string;
  notice: string;
  auditDraftId?: string;
  outputSha256?: string;
  generatedAt?: string;
};

type CommandError = { code?: string; message?: string; retryable?: boolean };

async function invokeDeepSeek<T>(command: string, request: object): Promise<T> {
  if (!("__TAURI_INTERNALS__" in window)) {
    throw new Error("DeepSeek 仅可在 Windows 桌面版中调用。");
  }
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    return await invoke<T>(command, { request });
  } catch (error) {
    const payload = error as CommandError;
    throw new Error(payload?.message || (error instanceof Error ? error.message : "DeepSeek 调用失败。"));
  }
}

export function testDeepSeekConnection(apiKey: string, model: DeepSeekModel): Promise<DeepSeekResult> {
  return invokeDeepSeek("deepseek_test_connection", { apiKey, model });
}

export function assistReportWithDeepSeek(input: {
  apiKey: string;
  model: DeepSeekModel;
  deidentifiedText: string;
  deidentifiedConfirmed: boolean;
  examId: string;
  aiRunId: string;
  requestId: string;
  inputSha256: string;
  actor: string;
}): Promise<DeepSeekResult> {
  return invokeDeepSeek("deepseek_assist_report", input);
}
