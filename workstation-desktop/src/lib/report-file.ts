import type { GeneratedReport } from "./local-api";

export type SavedReportFile = {
  path: string;
  opened: boolean;
  caseArchivePath?: string | null;
};

function decodeReportContent(report: GeneratedReport): Uint8Array {
  const binary = window.atob(report.content_base64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

async function verifyReportContent(report: GeneratedReport, bytes: Uint8Array): Promise<void> {
  const digest = await window.crypto.subtle.digest("SHA-256", bytes);
  const contentHash = Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
  if (contentHash !== report.content_sha256.toLowerCase()) {
    throw new Error("报告文件完整性校验失败，请重新生成报告。");
  }
}

export async function saveAndOpenReport(report: GeneratedReport): Promise<SavedReportFile> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<SavedReportFile>("save_and_open_report", {
    reportId: report.report_id,
  });
}

export async function saveAndOpenReviewDraft(
  examId: string | null,
  fileName: string,
  html: string,
): Promise<SavedReportFile> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<SavedReportFile>("save_and_open_report_draft", {
    examId,
    fileName,
    html,
  });
}

export async function downloadReportInBrowser(report: GeneratedReport): Promise<void> {
  const bytes = decodeReportContent(report);
  await verifyReportContent(report, bytes);
  const url = URL.createObjectURL(new Blob([bytes], { type: report.mime_type }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = report.file_name;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
