import type { MediaGrant } from "./local-api";
import { open as openDialog } from "@tauri-apps/plugin-dialog";

export type LocalMediaKind = "endoscopy-image" | "report-document" | "endoscopy-video" | "assistant-document";
export type CaseMediaKind = "image" | "report" | "video";
export type ArchivedCaseMedia = { sourcePath: string; fileName: string; mediaKind: CaseMediaKind; sourceHash: string };
export type CaseResultSnapshotKind = "ai-analysis" | "ocr-analysis";
export type CaseResultSnapshot = { path: string; documentKind: CaseResultSnapshotKind };
type DropEventPayload = { type: "over" | "drop" | "cancel"; paths?: string[] };
type GrantBridgeResponse = { status: number; body: unknown };
type PublicErrorBody = { code?: unknown; message?: unknown; retryable?: unknown; detail?: { code?: unknown; message?: unknown; retryable?: unknown } };

type TauriWindow = Window & { __TAURI_INTERNALS__?: unknown };

export class NativeFilePickerUnavailableError extends Error {
  constructor() {
    super("原生文件选择仅可在已安装的医学 AI 工作站中使用。");
    this.name = "NativeFilePickerUnavailableError";
  }
}

export function isTauriDesktop(): boolean {
  return Boolean((window as TauriWindow).__TAURI_INTERNALS__);
}

export async function chooseLocalMedia(kind: LocalMediaKind): Promise<string | null> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  try {
    const selected = await invokeNativeMediaPicker(kind, false);
    return selected[0] || null;
  } catch (nativeError) {
    try {
      return await chooseLocalMediaWithPlugin(kind);
    } catch (pluginError) {
      throw new Error(buildPickerErrorMessage(nativeError, pluginError));
    }
  }
}

async function chooseLocalMediaWithPlugin(kind: LocalMediaKind): Promise<string | null> {
  const filters = kind === "endoscopy-image"
    ? [{ name: "内镜图片", extensions: ["jpg", "jpeg", "png", "bmp", "webp", "tif", "tiff"] }]
    : kind === "endoscopy-video"
      ? [{ name: "可播放的内镜检查视频", extensions: ["mp4", "m4v", "webm"] }]
      : kind === "assistant-document"
        ? [{ name: "本地资料", extensions: ["jpg", "jpeg", "png", "bmp", "webp", "tif", "tiff", "pdf", "txt", "md", "json", "csv", "docx", "xlsx"] }]
      : [{ name: "报告图片或 PDF", extensions: ["jpg", "jpeg", "png", "bmp", "webp", "tif", "tiff", "pdf"] }];
  const selected = await openDialog({
    title: kind === "endoscopy-image" ? "选择内镜图片" : kind === "endoscopy-video" ? "选择内镜检查视频" : kind === "assistant-document" ? "选择供 AI 助手阅读的本地资料" : "选择检查报告",
    multiple: false,
    directory: false,
    filters,
  });
  return typeof selected === "string" ? selected : null;
}

export async function chooseLocalMediaBatch(kind: "endoscopy-image"): Promise<string[]> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  try {
    const selected = await invokeNativeMediaPicker(kind, true);
    return selected.filter((path) => isAllowedMediaPath(path, kind));
  } catch (nativeError) {
    try {
      const selected = await openDialog({
        title: "选择多张内镜图片",
        multiple: true,
        directory: false,
        filters: [{ name: "内镜图片", extensions: ["jpg", "jpeg", "png", "bmp", "webp", "tif", "tiff"] }],
      });
      if (!Array.isArray(selected)) return typeof selected === "string" ? [selected] : [];
      return selected.filter((path): path is string => typeof path === "string" && isAllowedMediaPath(path, kind));
    } catch (pluginError) {
      throw new Error(buildPickerErrorMessage(nativeError, pluginError));
    }
  }
}

async function invokeNativeMediaPicker(kind: LocalMediaKind, multiple: boolean): Promise<string[]> {
  const { invoke } = await import("@tauri-apps/api/core");
  const selected = await invoke<unknown>("pick_local_media", { kind, multiple });
  if (!Array.isArray(selected)) throw new Error("桌面文件选择器返回了无效结果。");
  return selected.filter((path): path is string => typeof path === "string" && isAllowedMediaPath(path, kind));
}

function buildPickerErrorMessage(nativeError: unknown, pluginError: unknown): string {
  const detail = errorText(pluginError) || errorText(nativeError);
  const suffix = detail ? ` 原因：${detail}` : "";
  return `Windows 文件选择窗口暂时无法打开，请关闭当前提示后重试；若仍失败，请重新启动工作站。${suffix}`;
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message.trim();
  if (typeof error === "string") return error.trim();
  if (error && typeof error === "object" && "message" in error && typeof error.message === "string") return error.message.trim();
  return "";
}

export async function subscribeToLocalMediaDrop(
  kind: LocalMediaKind,
  onDrop: (sourcePath: string) => void,
  onHoverChange: (active: boolean) => void,
): Promise<() => void> {
  if (!isTauriDesktop()) return () => undefined;
  const { getCurrentWebview } = await import("@tauri-apps/api/webview");
  return getCurrentWebview().onDragDropEvent((event) => {
    const payload = event.payload as unknown as DropEventPayload;
    if (payload.type === "over") {
      onHoverChange(true);
      return;
    }
    onHoverChange(false);
    if (payload.type !== "drop") return;
    const sourcePath = payload.paths?.[0];
    if (!sourcePath || !isAllowedMediaPath(sourcePath, kind)) return;
    onDrop(sourcePath);
  });
}

export async function localMediaAssetUrl(sourcePath: string): Promise<string> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { convertFileSrc } = await import("@tauri-apps/api/core");
  return convertFileSrc(sourcePath);
}

export async function localImageObjectUrl(sourcePath: string): Promise<string> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { invoke } = await import("@tauri-apps/api/core");
  const bytes = await invoke<ArrayBuffer>("read_scoped_image_bytes", { sourcePath });
  return URL.createObjectURL(new Blob([bytes]));
}

export async function hashSelectedMedia(sourcePath: string): Promise<string> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<string>("hash_scoped_media", { sourcePath });
}

export async function grantSelectedMedia(sourcePath: string): Promise<MediaGrant> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { invoke } = await import("@tauri-apps/api/core");
  const response = await invoke<GrantBridgeResponse>("grant_selected_media", { sourcePath });
  if (response.status < 200 || response.status >= 300) {
    const body = response.body && typeof response.body === "object" ? response.body as PublicErrorBody : {};
    const detail = body.detail && typeof body.detail === "object" ? body.detail : undefined;
    const message = typeof body.message === "string" ? body.message : typeof detail?.message === "string" ? detail.message : "本地资料授权失败，请重新选择文件。";
    const code = typeof body.code === "string" ? body.code : typeof detail?.code === "string" ? detail.code : "";
    const retryable = typeof body.retryable === "boolean"
      ? body.retryable
      : typeof detail?.retryable === "boolean"
        ? detail.retryable
        : false;
    throw Object.assign(new Error(message), { code, retryable });
  }
  return response.body as MediaGrant;
}

export async function archiveCaseMedia(examId: string, sourcePath: string, mediaKind: CaseMediaKind): Promise<ArchivedCaseMedia> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<ArchivedCaseMedia>("archive_case_media", { examId, sourcePath, mediaKind });
}

export async function getArchivedCaseImage(examId: string): Promise<ArchivedCaseMedia | null> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<ArchivedCaseMedia | null>("get_archived_case_image", { examId });
}

export async function listArchivedCaseImages(examId: string): Promise<ArchivedCaseMedia[]> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<ArchivedCaseMedia[]>("list_archived_case_images", { examId });
}

export async function getArchivedCaseVideo(examId: string): Promise<ArchivedCaseMedia | null> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<ArchivedCaseMedia | null>("get_archived_case_video", { examId });
}

export async function getArchivedCaseReport(examId: string): Promise<ArchivedCaseMedia | null> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<ArchivedCaseMedia | null>("get_archived_case_report", { examId });
}

export async function saveCaseResultSnapshot(examId: string, documentKind: CaseResultSnapshotKind, content: unknown): Promise<CaseResultSnapshot> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<CaseResultSnapshot>("save_case_result_snapshot", {
    examId,
    documentKind,
    content: JSON.stringify(content),
  });
}

export async function openCaseMediaDirectory(examId: string): Promise<void> {
  if (!isTauriDesktop()) throw new NativeFilePickerUnavailableError();
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("open_case_media_directory", { examId });
}

function isAllowedMediaPath(sourcePath: string, kind: LocalMediaKind): boolean {
  const extension = sourcePath.split(".").pop()?.toLowerCase();
  const images = ["jpg", "jpeg", "png", "bmp", "webp", "tif", "tiff"];
  const videos = ["mp4", "m4v", "webm"];
  return kind === "endoscopy-video"
    ? videos.includes(extension || "")
    : kind === "assistant-document"
      ? [...images, "pdf", "txt", "md", "json", "csv", "docx", "xlsx"].includes(extension || "")
      : images.includes(extension || "") || (kind === "report-document" && extension === "pdf");
}
