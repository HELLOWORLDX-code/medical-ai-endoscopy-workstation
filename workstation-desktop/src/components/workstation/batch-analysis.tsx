import { AlertTriangle, CheckCircle2, Images, LoaderCircle, Play, Square, X } from "lucide-react";

import type { ImageAnalysis } from "../../lib/local-api";
import { Button } from "../ui/button";

export type BatchAnalysisState = "queued" | "authorizing" | "running" | "completed" | "failed" | "cancelled";

export type BatchAnalysisItem = {
  id: string;
  sourcePath: string;
  label: string;
  state: BatchAnalysisState;
  progress: number;
  message: string;
  result: ImageAnalysis | null;
  error: string | null;
};

const stateLabel: Record<BatchAnalysisState, string> = {
  queued: "等待分析",
  authorizing: "正在授权",
  running: "正在分析",
  completed: "分析完成",
  failed: "未完成",
  cancelled: "已取消",
};

export function describeBatchResult(result: ImageAnalysis | null): string {
  if (!result) return "结果不可用";
  if (result.status === "quality_insufficient") return "图像质量不足 · 不可判读";
  if (result.status === "no_clear_finding") return "未达到息肉/残渣阈值";
  const maxConfidence = result.findings.reduce((value, finding) => Math.max(value, finding.confidence), 0);
  return result.findings.length
    ? `${result.findings.length} 处息肉/残渣提示 · ${Math.round(maxConfidence * 100)}%`
    : "分析完成 · 无可展示发现";
}

export function BatchAnalysisDialog({
  open,
  mode = "analysis",
  items,
  running,
  serviceReady,
  workspaceBusy,
  onChoose,
  onStart,
  onCancel,
  onOpenResult,
  onClose,
}: {
  open: boolean;
  mode?: "analysis" | "learning";
  items: BatchAnalysisItem[];
  running: boolean;
  serviceReady: boolean;
  workspaceBusy: boolean;
  onChoose: () => void;
  onStart: () => void;
  onCancel: () => void;
  onOpenResult: (item: BatchAnalysisItem) => void;
  onClose: () => void;
}) {
  if (!open) return null;
  const completed = items.filter((item) => item.state === "completed").length;
  const failed = items.filter((item) => item.state === "failed").length;
  const cancelled = items.filter((item) => item.state === "cancelled").length;
  const pending = items.filter((item) => item.state !== "completed").length;
  const overall = items.length
    ? Math.round(items.reduce((sum, item) => sum + (item.state === "completed" || item.state === "failed" || item.state === "cancelled" ? 100 : item.progress), 0) / items.length)
    : 0;
  const canStart = serviceReady && !workspaceBusy && !running && items.length > 0 && pending > 0;

  return <div className="dialog-backdrop fixed inset-0 z-40 flex items-center justify-center p-4">
    <section role="dialog" aria-modal="true" aria-labelledby="batch-analysis-title" className="flex max-h-[min(820px,calc(100vh-32px))] w-full max-w-4xl flex-col overflow-hidden rounded-workstation border border-line-strong bg-panel">
      <header className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
        <div className="flex min-w-0 items-start gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-workstation border border-ai/35 bg-ai/10 text-ai"><Images size={18} /></div>
          <div className="min-w-0"><h2 id="batch-analysis-title" className="text-base font-semibold text-ink">{mode === "learning" ? "模型验证与候选筛选" : "批量内镜图像分析"}</h2><p className="mt-1 text-xs leading-5 text-muted">{mode === "learning" ? "用新图片验证现有三模型并筛选值得复核的样本。点击完成项进入阅片；只有医生明确确认或纠错并勾选后，才会进入待质控候选库。" : "按文件顺序串行调用现有三模型，避免重复加载和显存争用。结果仅用于医生复核，不自动写入患者病例。"}</p></div>
        </div>
        <Button size="icon" variant="ghost" title={running ? "请先取消或等待批次完成" : "关闭批量分析"} disabled={running} onClick={onClose}><X size={17} /></Button>
      </header>

      <div className="border-b border-line px-5 py-3">
        <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-4 text-muted"><span>共 <strong className="font-semibold text-ink">{items.length}</strong> 张</span><span>已完成 <strong className="font-semibold text-confirmed">{completed}</strong></span><span>未完成 <strong className="font-semibold text-critical">{failed}</strong></span>{cancelled > 0 ? <span>已取消 <strong className="font-semibold text-review">{cancelled}</strong></span> : null}</div>
          <span className="font-mono text-ai">{overall}%</span>
        </div>
        <div className="mt-2 h-1.5 overflow-hidden rounded-workstation bg-panel-float"><div className="h-full bg-ai transition-[width] duration-workstation" style={{ width: `${overall}%` }} /></div>
        {!serviceReady ? <div className="mt-3 flex items-center gap-2 rounded-workstation border border-review/30 bg-review/5 px-3 py-2 text-xs text-review"><AlertTriangle size={14} />本地分析服务尚未就绪，暂时不能启动批量任务。</div> : null}
        {serviceReady && workspaceBusy ? <div className="mt-3 flex items-center gap-2 rounded-workstation border border-review/30 bg-review/5 px-3 py-2 text-xs text-review"><AlertTriangle size={14} />当前单图或 OCR 任务尚未结束，请完成或取消后再启动批量分析。</div> : null}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {items.length === 0 ? <div className="flex min-h-56 flex-col items-center justify-center gap-3 text-center"><Images className="text-subtle" size={26} /><div><p className="text-sm font-medium text-ink">尚未选择内镜图片</p><p className="mt-1 text-xs leading-5 text-muted">一次可选择最多 200 张 JPG、PNG、BMP、WebP 或 TIFF 图片。</p></div><Button variant="quiet" onClick={onChoose}><Images size={15} />选择多张图片</Button></div> : <div className="divide-y divide-line overflow-hidden rounded-workstation border border-line bg-panel-muted">
          {items.map((item, index) => {
            const qualityInsufficient = item.result?.status === "quality_insufficient";
            const interactive = !running && item.state === "completed" && Boolean(item.result);
            return <button key={item.id} type="button" disabled={!interactive} onClick={() => onOpenResult(item)} className="grid min-h-14 w-full grid-cols-[36px_minmax(0,1fr)_110px_150px] items-center gap-3 px-3 py-2 text-left transition-workstation enabled:hover:bg-panel-float disabled:cursor-default">
              <span className="font-mono text-[11px] text-subtle">{String(index + 1).padStart(3, "0")}</span>
              <span className="min-w-0"><span className="block truncate text-xs font-medium text-ink">{item.label}</span><span className={`mt-1 block truncate text-[11px] ${item.error ? "text-critical" : "text-subtle"}`}>{item.error || item.message}</span></span>
              <span className={`flex items-center gap-1.5 text-xs ${qualityInsufficient ? "text-review" : "text-muted"}`}>{item.state === "running" || item.state === "authorizing" ? <LoaderCircle className="animate-spin text-ai" size={14} /> : qualityInsufficient ? <AlertTriangle className="text-review" size={14} /> : item.state === "completed" ? <CheckCircle2 className="text-confirmed" size={14} /> : item.state === "failed" ? <AlertTriangle className="text-critical" size={14} /> : item.state === "cancelled" ? <Square className="text-review" size={13} /> : <span className="h-2 w-2 rounded-full bg-subtle" />}{qualityInsufficient ? "不可判读" : stateLabel[item.state]}</span>
              <span className={`text-right text-[11px] ${qualityInsufficient ? "text-review" : "text-muted"}`}>{item.state === "completed" ? describeBatchResult(item.result) : `${Math.round(item.progress)}%`}</span>
            </button>;
          })}
        </div>}
      </div>

      <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 py-4">
        <p className="text-[11px] leading-5 text-subtle">{mode === "learning" ? "批量完成不等于已入库：医生复核、候选质控和版本验证缺一不可；系统不会边使用边改动模型权重。" : "AI结果仅供医生复核参考，不作为独立诊断结论。"}</p>
        <div className="flex flex-wrap justify-end gap-2"><Button variant="ghost" disabled={running} onClick={onChoose}><Images size={15} />{items.length ? "重新选择" : "选择图片"}</Button>{running ? <Button variant="quiet" onClick={onCancel}><Square size={14} />取消剩余任务</Button> : <Button disabled={!canStart} onClick={onStart}><Play size={15} />{completed > 0 ? "继续未完成任务" : "开始批量分析"}</Button>}<Button variant="ghost" disabled={running} onClick={onClose}>关闭</Button></div>
      </footer>
    </section>
  </div>;
}
