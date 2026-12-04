import { FolderOpen, Grid3X3, LoaderCircle, X } from "lucide-react";

import type { CheckerboardCalibrationResult } from "../../lib/local-api";
import { Button } from "../ui/button";

export type CalibrationForm = {
  deviceLabel: string;
  boardColumns: number;
  boardRows: number;
  squareSizeMm: number;
  fieldOfViewDegrees: number | null;
  illuminationProfile: string;
  opticalMetadataSource: "unknown" | "manufacturer" | "measured" | "manual";
};

export function CalibrationWizard({
  open,
  imageCount,
  form,
  running,
  progress,
  message,
  result,
  onForm,
  onPick,
  onStart,
  onClose,
}: {
  open: boolean;
  imageCount: number;
  form: CalibrationForm;
  running: boolean;
  progress: number;
  message: string;
  result: CheckerboardCalibrationResult | null;
  onForm: (change: Partial<CalibrationForm>) => void;
  onPick: () => void;
  onStart: () => void;
  onClose: () => void;
}) {
  if (!open) return null;
  const canStart = imageCount >= 10 && !running && form.deviceLabel.trim().length > 0;
  return <div className="dialog-backdrop fixed inset-0 z-40 flex items-center justify-center p-4">
    <section role="dialog" aria-modal="true" aria-label="棋盘格设备标定" className="result-reveal flex max-h-[calc(100vh-32px)] w-full max-w-2xl flex-col overflow-y-auto rounded-workstation border border-line-strong bg-panel">
      <header className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
        <div className="min-w-0"><h2 className="text-base font-semibold text-ink">棋盘格设备标定</h2><p className="mt-1 text-xs leading-5 text-muted">仅使用本机选择的标定照片计算设备光学参数，不保存患者影像或标定原图。</p></div>
        <Button size="icon" variant="ghost" title="关闭设备标定" aria-label="关闭设备标定" disabled={running} onClick={onClose}><X size={17} /></Button>
      </header>
      <div className="grid gap-4 p-5 sm:grid-cols-[minmax(0,1fr)_210px]">
        <div className="space-y-4">
          <label className="block text-xs font-medium text-ink">设备名称<input value={form.deviceLabel} maxLength={120} disabled={running} onChange={(event) => onForm({ deviceLabel: event.target.value })} placeholder="例如：奥林巴斯某型号 + 镜头编号" className="mt-2 h-10 w-full rounded-workstation border border-line bg-panel-float px-3 text-sm text-ink outline-none focus:border-ai" /></label>
          <div className="grid grid-cols-3 gap-3"><NumberField label="内角点横向" value={form.boardColumns} min={3} max={20} disabled={running} onChange={(boardColumns) => onForm({ boardColumns })} /><NumberField label="内角点纵向" value={form.boardRows} min={3} max={20} disabled={running} onChange={(boardRows) => onForm({ boardRows })} /><NumberField label="方格边长 mm" value={form.squareSizeMm} min={0.1} max={100} step={0.1} disabled={running} onChange={(squareSizeMm) => onForm({ squareSizeMm })} /></div>
          <div className="rounded-workstation border border-line bg-panel-muted p-3 text-xs leading-5 text-muted"><p className="font-medium text-ink">采集要求</p><p className="mt-1">至少 10 张、分辨率一致、棋盘格完整可见，覆盖不同距离、倾角和画面位置。反光、失焦、遮挡或重复角度照片会被拒绝。</p></div>
          {running ? <div className="rounded-workstation border border-ai/30 bg-ai/5 p-3 text-xs text-ink"><div className="flex items-center gap-2"><LoaderCircle className="animate-spin text-ai" size={15} /><span>{progress}% · {message || "正在计算"}</span></div><div className="mt-2 h-1.5 overflow-hidden rounded-full bg-panel"><div className="h-full bg-ai transition-[width] duration-150" style={{ width: `${Math.min(100, Math.max(0, progress))}%` }} /></div></div> : null}
          {!running && !result && message ? <div role="alert" className="rounded-workstation border border-review/35 bg-review/5 p-3 text-xs leading-5 text-review">{message}</div> : null}
          {result ? <CalibrationResult result={result} /> : null}
        </div>
        <div className="sm:col-start-1 sm:row-start-2 rounded-workstation border border-line bg-panel-muted p-3">
          <div className="flex items-baseline justify-between gap-3"><p className="text-xs font-medium text-ink">设备光学说明</p><span className="text-[11px] text-subtle">不替代几何标定</span></div>
          <div className="mt-3 grid gap-3 sm:grid-cols-3">
            <OptionalNumberField label="视场角（度）" value={form.fieldOfViewDegrees} min={20} max={220} disabled={running} onChange={(fieldOfViewDegrees) => onForm({ fieldOfViewDegrees })} />
            <label className="block text-xs font-medium text-ink">光源特性<input value={form.illuminationProfile} maxLength={80} disabled={running} onChange={(event) => onForm({ illuminationProfile: event.target.value })} placeholder="例如：固定白光 LED" className="mt-2 h-10 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none focus:border-ai" /></label>
            <label className="block text-xs font-medium text-ink">信息来源<select value={form.opticalMetadataSource} disabled={running} onChange={(event) => onForm({ opticalMetadataSource: event.target.value as CalibrationForm["opticalMetadataSource"] })} className="mt-2 h-10 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none focus:border-ai"><option value="unknown">未记录</option><option value="manufacturer">设备资料</option><option value="measured">实测</option><option value="manual">人工录入</option></select></label>
          </div>
        </div>
        <aside className="space-y-3 rounded-workstation border border-line bg-panel-muted p-3 sm:col-start-2 sm:row-start-1 sm:row-span-2">
          <div className="flex h-9 w-9 items-center justify-center rounded-workstation border border-ai/35 bg-ai/10 text-ai"><Grid3X3 size={18} /></div>
          <p className="text-sm font-semibold text-ink">已选 {imageCount} 张</p>
          <p className="text-xs leading-5 text-muted">标定档案只在通过内参、畸变和重投影误差检查后，才允许用于后续视频相对建图。</p>
          <Button className="w-full" size="compact" variant="quiet" disabled={running} onClick={onPick}><FolderOpen size={14} />选择标定照片</Button>
          <Button className="w-full" size="compact" disabled={!canStart} onClick={onStart}>{running ? "正在标定" : "开始本机标定"}</Button>
          <p className="border-t border-line pt-3 text-[11px] leading-5 text-subtle">即使档案通过，仍需对真实连续视频完成质量、轨迹和网格验证；不能直接作为诊断或测量结论。</p>
        </aside>
      </div>
    </section>
  </div>;
}

function NumberField({ label, value, min, max, step = 1, disabled, onChange }: { label: string; value: number; min: number; max: number; step?: number; disabled: boolean; onChange: (value: number) => void }) {
  return <label className="block text-xs font-medium text-ink">{label}<input type="number" value={value} min={min} max={max} step={step} disabled={disabled} onChange={(event) => onChange(Number(event.target.value))} className="mt-2 h-10 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none focus:border-ai" /></label>;
}

function OptionalNumberField({ label, value, min, max, disabled, onChange }: { label: string; value: number | null; min: number; max: number; disabled: boolean; onChange: (value: number | null) => void }) {
  return <label className="block text-xs font-medium text-ink">{label}<input type="number" value={value ?? ""} min={min} max={max} disabled={disabled} onChange={(event) => onChange(event.target.value === "" ? null : Number(event.target.value))} placeholder="可选" className="mt-2 h-10 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none focus:border-ai" /></label>;
}

function CalibrationResult({ result }: { result: CheckerboardCalibrationResult }) {
  const passed = result.validation_state === "validated";
  return <div className={`rounded-workstation border p-3 text-xs leading-5 ${passed ? "border-success/35 bg-success/5 text-success" : "border-review/35 bg-review/5 text-review"}`}><p className="font-medium">{passed ? "设备档案已验证" : "设备档案仅保存为草稿"}</p><p className="mt-1 text-muted">有效照片 {result.accepted_count}/{result.input_count} · 重投影误差 {result.rms_reprojection_error_px.toFixed(3)} px · 拒绝 {result.rejected.length} 张</p><p className="mt-2 text-muted">{result.message}</p></div>;
}
