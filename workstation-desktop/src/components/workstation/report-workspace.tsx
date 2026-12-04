import { ArrowLeft, Download, FileText } from "lucide-react";
import { useEffect } from "react";

import { Button } from "../ui/button";

type ReportWorkspaceProps = {
  open: boolean;
  html: string;
  examId: string;
  status: string;
  generatedAt?: string;
  downloadLabel: string;
  onDownload: () => void;
  onClose: () => void;
};

export function ReportWorkspace({ open, html, examId, status, generatedAt, downloadLabel, onDownload, onClose }: ReportWorkspaceProps) {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open || !html) return null;

  const statusLabel = status === "signed" ? "已本地复核确认" : "待医生复核草稿";
  return <section role="dialog" aria-modal="true" aria-labelledby="report-workspace-title" className="fixed inset-0 z-[70] flex min-h-0 flex-col bg-canvas">
    <header className="flex h-14 shrink-0 items-center gap-3 border-b border-line bg-panel px-4">
      <Button size="compact" variant="ghost" onClick={onClose}><ArrowLeft size={15} />返回工作站</Button>
      <span className="h-5 w-px bg-line" />
      <FileText className="shrink-0 text-ai" size={18} />
      <div className="min-w-0 flex-1">
        <h1 id="report-workspace-title" className="truncate text-sm font-semibold text-ink">独立报告阅览</h1>
        <p className="truncate text-[11px] text-subtle">{examId} · {statusLabel}{generatedAt ? ` · ${generatedAt}` : ""}</p>
      </div>
      <Button variant="default" onClick={onDownload}><Download size={15} />{downloadLabel}</Button>
    </header>
    <div className="min-h-0 flex-1 overflow-auto bg-[#080A0D] p-4 sm:p-6">
      <div className="mx-auto h-full min-h-[640px] w-full max-w-[980px] overflow-hidden rounded-workstation border border-line-strong bg-white">
        <iframe title="独立医生复核报告" sandbox="" srcDoc={html} className="h-full min-h-[640px] w-full bg-white" />
      </div>
    </div>
    <footer className="flex h-9 shrink-0 items-center justify-between border-t border-line bg-panel px-4 text-[11px] text-subtle">
      <span>按 Esc 返回工作站</span>
      <span>AI结果仅供医生复核参考，不作为独立诊断结论。</span>
    </footer>
  </section>;
}
