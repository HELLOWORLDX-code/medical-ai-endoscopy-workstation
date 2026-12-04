import type { ReactNode } from "react";

import { BookOpenCheck, CloudCog, FileInput, Focus, Layers3, LoaderCircle, MessageCircleMore, ShieldCheck, Stethoscope, WifiOff } from "lucide-react";

import { Button } from "../ui/button";
import type { ServiceState } from "./analysis";
import type { ApiConnectionState } from "./settings";

type StatusTone = "ai" | "confirmed" | "muted" | "review" | "critical";

const toneClass: Record<StatusTone, string> = {
  ai: "text-ai",
  confirmed: "text-confirmed",
  muted: "text-muted",
  review: "text-review",
  critical: "text-critical"
};

export function WorkstationShell({ children }: { children: ReactNode }) {
  return <main className="grid h-screen min-h-0 grid-rows-[56px_minmax(0,1fr)_auto] overflow-hidden bg-canvas text-ink">{children}</main>;
}

export function TopContextBar({ patient, examId, reviewer, serviceState, cloudState, onImport, onAssistant, onGuide, onSettings }: { patient: string; examId: string; reviewer: string; serviceState: ServiceState; cloudState: ApiConnectionState; onImport: () => void; onAssistant: () => void; onGuide: () => void; onSettings: () => void }) {
  const localStatus = serviceState === "ready"
    ? { icon: <ShieldCheck size={13} />, label: "本地服务：就绪", tone: "confirmed" as const }
    : serviceState === "checking"
      ? { icon: <LoaderCircle className="animate-spin" size={13} />, label: "本地服务：连接中", tone: "ai" as const }
      : { icon: <WifiOff size={13} />, label: serviceState === "error" ? "本地服务：异常" : "本地服务：离线", tone: serviceState === "error" ? "critical" as const : "review" as const };
  const cloudLabel = cloudState === "ready" ? "智能服务：已连接" : cloudState === "testing" ? "智能服务：连接中" : cloudState === "error" ? "智能服务：需检查" : "智能服务";
  return <header className="workstation-topbar flex h-14 items-center gap-4 border-b border-line bg-panel px-4">
    <div className="workstation-brand flex items-center gap-2 border-r border-line pr-4">
      <div className="brand-flow flex h-7 w-7 items-center justify-center rounded-workstation border border-ai/50 bg-ai/10 text-ai"><Focus size={15} /></div>
      <span className="workstation-brand-title text-sm font-semibold tracking-wide">医学 AI 肠道工作站</span>
    </div>
    <div className="workstation-case-context flex min-w-0 items-center gap-3 text-sm">
      <span className="workstation-case-label text-subtle">当前病例</span><span className="truncate font-medium">{patient}</span>
      <span className="workstation-exam-id rounded-workstation border border-line bg-panel-muted px-2 py-1 font-mono text-xs text-muted">{examId}</span>
    </div>
    <div className="workstation-top-actions ml-auto flex items-center gap-2 text-xs">
      <span className="workstation-model-status"><StatusBadge icon={<Layers3 size={13} />} label="模型：按需加载" tone="ai" /></span>
      <span className="workstation-local-status"><StatusBadge icon={localStatus.icon} label={localStatus.label} tone={localStatus.tone} /></span>
      <span className="hidden 2xl:inline-flex"><StatusBadge icon={<Stethoscope size={13} />} label={`复核医生：${reviewer.trim() || "未指定"}`} tone={reviewer.trim() ? "confirmed" : "muted"} /></span>
      <Button className="compact-only" variant="quiet" size="compact" title="导入内镜图片、视频或报告" onClick={onImport}><FileInput size={15} />导入资料</Button>
      <Button className="workstation-assistant-action" variant="quiet" size="compact" title="打开智能 AI 医学助手" onClick={onAssistant}><MessageCircleMore size={15} />AI 助手</Button>
      <Button className="workstation-guide-action" variant="quiet" size="compact" title="了解软件功能与标准流程" onClick={onGuide}><BookOpenCheck size={15} />功能介绍</Button>
      <Button variant="quiet" size="compact" title="配置 DeepSeek 智能文字服务" onClick={onSettings}><CloudCog size={15} />{cloudLabel}</Button>
    </div>
  </header>;
}

export function StatusBadge({ icon, label, tone = "muted" }: { icon?: ReactNode; label: string; tone?: StatusTone }) {
  return <span className={`flex items-center gap-1 rounded-workstation border border-line bg-panel-muted px-2 py-1 ${toneClass[tone]} ${tone === "muted" ? "" : "status-flow"}`}>{icon}{label}</span>;
}

export function ResizablePanel({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <aside className={`min-h-0 min-w-0 overflow-hidden ${className}`}>{children}</aside>;
}
