import { AlertTriangle, CheckCircle2, CircleAlert, LoaderCircle, WifiOff, X } from "lucide-react";
import { useEffect } from "react";
import type { ReactNode } from "react";

import { Button } from "../ui/button";

export function LoadingState({ title = "正在准备本地服务", detail }: { title?: string; detail?: string }) {
  return <div className="flex min-h-40 flex-col items-center justify-center gap-3 px-6 text-center"><LoaderCircle className="animate-spin text-ai" size={22} /><p className="text-sm font-medium">{title}</p>{detail && <p className="text-xs text-muted">{detail}</p>}</div>;
}

export function EmptyState({ title, detail, action }: { title: string; detail: string; action?: ReactNode }) {
  return <div className="flex min-h-40 flex-col items-center justify-center gap-2 px-6 text-center"><p className="text-sm font-medium">{title}</p><p className="max-w-sm text-xs leading-5 text-muted">{detail}</p>{action}</div>;
}

export function ErrorState({ title, detail, retryLabel = "重新连接", onRetry }: { title: string; detail: string; retryLabel?: string; onRetry?: () => void }) {
  return <div className="rounded-workstation border border-critical/40 bg-critical/5 p-4"><div className="flex gap-2"><AlertTriangle className="mt-0.5 shrink-0 text-critical" size={17} /><div><p className="text-sm font-medium">{title}</p><p className="mt-1 text-xs leading-5 text-muted">{detail}</p>{onRetry && <Button className="mt-3" size="compact" variant="quiet" onClick={onRetry}>{retryLabel}</Button>}</div></div></div>;
}

export function OfflineState() { return <div className="flex items-center gap-2 rounded-workstation border border-review/35 bg-review/5 px-3 py-2 text-xs text-review"><WifiOff size={14} />本地服务未连接；不会发送病例数据到互联网。</div>; }

export function Toast({ message, onDismiss }: { message: string; onDismiss: () => void }) { return <div role="status" className="workstation-toast toast-enter fixed bottom-36 left-1/2 z-30 flex -translate-x-1/2 items-center gap-3 rounded-workstation border border-line-strong bg-panel-float px-4 py-2 text-sm text-ink"><span>{message}</span><button className="flex h-7 w-7 shrink-0 items-center justify-center rounded-workstation text-muted transition-workstation duration-workstation hover:bg-panel-muted hover:text-ink" title="关闭提示" aria-label="关闭提示" onClick={onDismiss}><X size={15} /></button></div>; }

export function ConfirmDialog({ open, title, detail, confirmLabel = "确认", hideCancel = false, onConfirm, onCancel }: { open: boolean; title: string; detail: string; confirmLabel?: string; hideCancel?: boolean; onConfirm: () => void; onCancel: () => void }) {
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCancel();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onCancel]);

  if (!open) return null;
  return <div className="dialog-backdrop fixed inset-0 z-40 flex items-center justify-center p-4" onMouseDown={(event) => { if (event.target === event.currentTarget && !hideCancel) onCancel(); }}><section role="dialog" aria-modal="true" aria-label={title} className="w-full max-w-md rounded-workstation border border-line-strong bg-panel p-5"><div className="flex items-start justify-between gap-4"><p className="text-base font-semibold">{title}</p>{!hideCancel ? <button type="button" className="flex h-8 w-8 shrink-0 items-center justify-center rounded-workstation text-muted transition-workstation hover:bg-panel-muted hover:text-ink" aria-label="关闭对话框" title="关闭" onClick={onCancel}><X size={17} /></button> : null}</div><p className="mt-2 text-sm leading-6 text-muted">{detail}</p><div className="mt-5 flex justify-end gap-2">{!hideCancel ? <Button variant="ghost" onClick={onCancel}>取消</Button> : null}<Button variant="default" onClick={onConfirm}>{confirmLabel}</Button></div></section></div>;
}

export function FinishCaseDialog({ open, caseId, ready, blockers, onContinue, onFinish, onCancel }: { open: boolean; caseId: string; ready: boolean; blockers: string[]; onContinue: () => void; onFinish: () => void; onCancel: () => void }) {
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCancel();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onCancel]);

  if (!open) return null;
  return <div className="dialog-backdrop fixed inset-0 z-40 flex items-center justify-center p-4" onMouseDown={(event) => { if (event.target === event.currentTarget) onCancel(); }}>
    <section role="dialog" aria-modal="true" aria-labelledby="finish-case-title" className="w-full max-w-lg rounded-workstation border border-line-strong bg-panel p-5">
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 items-start gap-3">
          <span className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-workstation border ${ready ? "border-confirmed/40 bg-confirmed/10 text-confirmed" : "border-review/40 bg-review/10 text-review"}`}>{ready ? <CheckCircle2 size={19} /> : <CircleAlert size={19} />}</span>
          <div className="min-w-0"><p id="finish-case-title" className="text-base font-semibold text-ink">{ready ? "结束并归档当前病例" : "完成当前病例"}</p><p className="mt-1 break-all font-mono text-[11px] text-subtle">{caseId}</p></div>
        </div>
        <button type="button" className="flex h-8 w-8 shrink-0 items-center justify-center rounded-workstation text-muted transition-workstation hover:bg-panel-muted hover:text-ink" aria-label="关闭对话框" title="关闭" onClick={onCancel}><X size={17} /></button>
      </div>
      {ready ? <div className="mt-4 rounded-workstation border border-confirmed/30 bg-confirmed/5 p-3 text-sm leading-6 text-muted"><p className="font-medium text-confirmed">医生复核已经完成本地确认。</p><p className="mt-1">结束后将清空当前工作区，病例、AI 结果、OCR、医生复核和报告记录继续保存在“本地历史”，以后仍可搜索和打开。</p></div> : <div className="mt-4"><p className="text-sm text-muted">还需完成以下步骤：</p><ol className="mt-2 space-y-2">{blockers.map((item, index) => <li key={item} className="flex items-start gap-2 rounded-workstation border border-line bg-panel-float px-3 py-2 text-sm leading-5 text-ink"><span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-review/50 text-[10px] text-review">{index + 1}</span><span>{item}</span></li>)}</ol><p className="mt-3 text-xs leading-5 text-subtle">完成医生复核并点击“本地确认”后，病例状态会变为“已完成”，再从这里结束归档。</p></div>}
      <div className="mt-5 flex justify-end gap-2"><Button variant="ghost" onClick={onCancel}>取消</Button><Button variant="default" onClick={ready ? onFinish : onContinue}>{ready ? "确认结束病例" : "去完成复核"}</Button></div>
    </section>
  </div>;
}
