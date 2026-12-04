import { Archive, ArchiveRestore, ArrowRight, BrainCircuit, CheckCircle2, ChevronDown, CircleDot, FileImage, FileText, Film, Images, MoreHorizontal, PanelLeftClose, RefreshCw, Search, Sparkles, Stethoscope, UserPlus, X } from "lucide-react";
import { useEffect, useState, type ChangeEvent, type MouseEvent } from "react";
import { createPortal } from "react-dom";

import { Button } from "../ui/button";
import { EmptyState, ErrorState, LoadingState } from "./states";
import type { CaseStatus } from "../../mock/cases";

export type CaseListRecord = {
  id: string;
  patient: string;
  age?: number | null;
  exam: string;
  date: string;
  status: CaseStatus;
  workspaceArchived?: boolean;
};
export type CaseListLoadState = "idle" | "loading" | "ready" | "empty" | "failed";

const statusColor: Record<CaseStatus, string> = { 待分析: "bg-subtle", 待复核: "bg-review", 复核草稿: "bg-ai", 已完成: "bg-confirmed" };

export function CaseSidebar({
  collapsed, cases, selectedId, filter, status, scope, sourceLabel, loadState = "ready", loadMessage = "", currentCaseCompleted = false, onFilter, onStatus, onScope, onSelect, onArchive, onRestore, onRetry, onCollapse, onNewCase, onFinishCurrent, onOpenImport
}: {
  collapsed: boolean; cases: CaseListRecord[]; selectedId: string; filter: string; status: CaseStatus | "全部"; scope: "active" | "history"; sourceLabel: string;
  loadState?: CaseListLoadState; loadMessage?: string;
  onFilter: (value: string) => void; onStatus: (value: CaseStatus | "全部") => void; onSelect: (id: string) => void;
  onArchive: (id: string) => void; onRestore: (id: string) => void;
  currentCaseCompleted?: boolean; onScope: (value: "active" | "history") => void; onRetry?: () => void; onCollapse: () => void; onNewCase: () => void; onFinishCurrent: () => void; onOpenImport: () => void;
}) {
  const [contextMenu, setContextMenu] = useState<{ item: CaseListRecord; x: number; y: number } | null>(null);
  useEffect(() => {
    if (!contextMenu) return;
    const close = () => setContextMenu(null);
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    window.addEventListener("pointerdown", close);
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", close);
    window.addEventListener("scroll", close, true);
    return () => {
      window.removeEventListener("pointerdown", close);
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", close);
      window.removeEventListener("scroll", close, true);
    };
  }, [contextMenu]);
  if (collapsed) return <div className="flex h-full flex-col items-center gap-3 py-3"><Button size="icon" variant="ghost" title="展开病例列表" onClick={onCollapse}><PanelLeftClose className="rotate-180" size={18} /></Button><CircleDot className="text-review" size={17} /></div>;
  const openContextMenu = (event: MouseEvent<HTMLElement>, item: CaseListRecord) => {
    event.preventDefault();
    event.stopPropagation();
    const menuWidth = 228;
    const menuHeight = 52;
    setContextMenu({
      item,
      x: Math.min(event.clientX, window.innerWidth - menuWidth - 8),
      y: Math.min(event.clientY, window.innerHeight - menuHeight - 8),
    });
  };
  const records = cases.map((item) => <CaseListItem key={item.id} item={item} selected={selectedId === item.id} onClick={() => onSelect(item.id)} onContextMenu={(event) => openContextMenu(event, item)} onOpenMenu={(event) => openContextMenu(event, item)} />);
  const listContent = loadState === "idle"
    ? <EmptyState title="等待连接本地病例库" detail={loadMessage || "本地服务就绪后将读取病例索引。"} />
    : loadState === "loading" && cases.length === 0
      ? <LoadingState title="正在读取本地病例" detail={loadMessage || "正在查询本机 SQLite 病例索引。"} />
      : loadState === "failed" && cases.length === 0
        ? <ErrorState title="病例列表读取失败" detail={loadMessage || "本地病例索引暂时不可用。"} retryLabel="重试读取" onRetry={onRetry} />
        : cases.length > 0
          ? <>{loadState === "loading" ? <p className="mb-2 rounded-workstation border border-line bg-panel px-2 py-1.5 text-xs text-muted">正在刷新病例列表，当前显示上次成功读取的数据。</p> : null}{loadState === "failed" ? <div className="mb-2"><ErrorState title="病例列表刷新失败" detail={`${loadMessage || "暂时无法刷新。"} 当前仍显示上次成功读取的数据。`} retryLabel="重新刷新" onRetry={onRetry} /></div> : null}{records}</>
          : loadState === "empty" && !filter && status === "全部"
            ? <EmptyState title="尚无本地病例" detail="请先点击“新建病例”，再向该病例导入图片、视频或检查报告。" />
            : <EmptyState title="未找到匹配病例" detail="请清空搜索词或调整状态筛选。" />;
  return <div className="flex h-full min-w-0 flex-col">
      <div className="flex items-center justify-between border-b border-line px-3 py-3"><div><p className="text-sm font-semibold">病例工作区</p><p className="mt-0.5 text-xs text-subtle">{sourceLabel} · {loadState === "loading" ? "读取中" : `${cases.length} 条检查`}</p></div><Button size="icon" variant="ghost" title="收起病例列表" onClick={onCollapse}><PanelLeftClose size={17} /></Button></div>
    <div className="space-y-2 border-b border-line p-3">
      <div className="grid grid-cols-2 gap-1 rounded-workstation border border-line bg-canvas p-1">
        <button onClick={() => onScope("active")} className={`flex min-h-8 items-center justify-center gap-1.5 rounded-workstation px-2 text-xs ${scope === "active" ? "bg-panel-float text-ink ring-1 ring-line-strong" : "text-muted hover:text-ink"}`}><Stethoscope size={13} />当前工作</button>
        <button onClick={() => onScope("history")} className={`flex min-h-8 items-center justify-center gap-1.5 rounded-workstation px-2 text-xs ${scope === "history" ? "bg-panel-float text-ink ring-1 ring-line-strong" : "text-muted hover:text-ink"}`}><Archive size={13} />本地历史</button>
      </div>
      <label className="flex h-8 items-center gap-2 rounded-workstation border border-line bg-canvas px-2 text-muted"><Search size={14} /><input aria-label="搜索病例" className="h-full min-h-6 min-w-0 flex-1 bg-transparent text-xs text-ink outline-none placeholder:text-subtle" placeholder="姓名、编号、日期" value={filter} onChange={(event: ChangeEvent<HTMLInputElement>) => onFilter(event.target.value)} /></label>
      {scope === "active" ? <div className="flex flex-wrap gap-1">{(["全部", "待分析", "待复核", "复核草稿"] as const).map((item) => <button key={item} onClick={() => onStatus(item)} className={`min-h-6 rounded-workstation px-2 py-1 text-xs transition-workstation duration-workstation ${status === item ? "bg-panel-float text-ink ring-1 ring-line-strong" : "text-muted hover:text-ink"}`}>{item}</button>)}</div> : <p className="px-1 text-[11px] leading-4 text-subtle">已完成或手动归档的病例保存在本机；右键可恢复到当前工作。</p>}
    </div>
    <div className="min-h-0 flex-1 overflow-y-auto p-2">{listContent}</div>
    <div className="space-y-2 border-t border-line p-2">
      <Button className="w-full" variant="default" title="先建立病例，作为本次资料的归属" onClick={onNewCase}><UserPlus size={15} />新建病例</Button>
      <Button className="w-full" variant="quiet" title="向当前病例导入一张或多张图片、报告或视频" aria-keyshortcuts="Control+O" onClick={onOpenImport}><Sparkles size={15} />导入检查资料</Button>
      {selectedId ? <Button className="w-full justify-between" variant={currentCaseCompleted ? "default" : "quiet"} title={currentCaseCompleted ? "结束当前工作并将病例保留在本地历史" : "查看完成当前病例所需步骤"} onClick={onFinishCurrent}><span className="flex items-center gap-2"><CheckCircle2 size={15} />{currentCaseCompleted ? "结束并归档病例" : "完成并结束病例"}</span><ArrowRight size={14} /></Button> : null}
      <p className="text-center text-[11px] text-subtle">先建病例，再导入资料；同一病例可保存多张图片</p>
    </div>
    {contextMenu ? createPortal(
      <div
        role="menu"
        aria-label={`${contextMenu.item.patient} 病例操作`}
        className="fixed z-[80] w-[220px] rounded-workstation border border-line-strong bg-panel-float p-1 shadow-sm"
        style={{ left: contextMenu.x, top: contextMenu.y }}
        onPointerDown={(event) => event.stopPropagation()}
      >
        {scope === "history" && contextMenu.item.workspaceArchived
          ? <button role="menuitem" className="flex min-h-10 w-full items-center gap-2 rounded-workstation px-3 text-left text-xs text-ink hover:bg-ai/10 hover:text-ai" onClick={() => { const id = contextMenu.item.id; setContextMenu(null); onRestore(id); }}><ArchiveRestore size={15} />恢复到当前工作</button>
          : <button role="menuitem" className="flex min-h-10 w-full items-center gap-2 rounded-workstation px-3 text-left text-xs text-ink hover:bg-panel" onClick={() => { const id = contextMenu.item.id; setContextMenu(null); onArchive(id); }}><Archive size={15} />归档并从当前工作隐藏</button>}
      </div>,
      document.body,
    ) : null}
  </div>;
}

export function ImportCenterDialog({ open, imageActionLabel = "导入内镜图片", videoActionLabel = "导入检查视频", reportActionLabel = "识别检查报告", caseBindingLabel, onSingleImage, onRestoreImage, onBatchImages, onLearningImages, onVideo, onReport, onClose }: {
  open: boolean;
  imageActionLabel?: string;
  videoActionLabel?: string;
  reportActionLabel?: string;
  caseBindingLabel?: string;
  onSingleImage: () => void | Promise<void>;
  onRestoreImage?: () => void | Promise<void>;
  onBatchImages: () => void | Promise<void>;
  onLearningImages: () => void | Promise<void>;
  onVideo: () => void | Promise<void>;
  onReport: () => void | Promise<void>;
  onClose: () => void;
}) {
  if (!open) return null;
  const primaryActions = [
    { icon: FileImage, title: imageActionLabel, detail: "可一次选择多张图片，全部保存到当前病例；打开图片后由本地三模型分析并生成待复核草稿。", recommended: true, run: onSingleImage },
    { icon: FileText, title: reportActionLabel, detail: caseBindingLabel ? `上传报告图片或 PDF，识别文字、结构化字段并写入病例 ${caseBindingLabel}。` : "上传报告图片或 PDF，识别中文文字并生成结构化建议。", run: onReport },
    { icon: Film, title: videoActionLabel, detail: videoActionLabel === "重新授权检查视频" ? "重新选择当前病例原视频并恢复时间轴与空间记录。" : "读取真实视频、关键帧和相对空间分析入口。", run: onVideo },
  ];
  const advancedActions = [
    ...(onRestoreImage ? [{ icon: RefreshCw, title: "恢复当前病例原始影像", detail: "重新选择同一张原图并核对 SHA-256；新图片请使用上方入口。", run: onRestoreImage }] : []),
    { icon: Images, title: "批量分析图片", detail: "按顺序分析多张图片并汇总结果。", run: onBatchImages },
    { icon: BrainCircuit, title: "模型验证与学习候选", detail: "整理经医生复核的学习候选，不自动替换模型。", run: onLearningImages },
  ];
  const choose = async (run: () => void | Promise<void>) => {
    try {
      await run();
    } finally {
      onClose();
    }
  };
  return <div className="dialog-backdrop fixed inset-0 z-50 flex items-center justify-center p-4" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <section role="dialog" aria-modal="true" aria-labelledby="import-center-title" className="flex max-h-[calc(100vh-32px)] w-full max-w-2xl flex-col overflow-hidden rounded-workstation border border-line-strong bg-panel">
      <header className="flex items-center justify-between border-b border-line px-5 py-4"><div><p id="import-center-title" className="text-base font-semibold text-ink">导入资料</p><p className="mt-1 text-xs text-muted">{caseBindingLabel ? `当前资料将写入病例 ${caseBindingLabel}；同一病例可连续导入多张内镜图片。` : "请先建立或选择病例，再导入本次检查资料。"}</p></div><Button size="icon" variant="ghost" title="关闭导入中心" onClick={onClose}><X size={17} /></Button></header>
      <div className="min-h-0 overflow-y-auto">
        <div className="grid gap-3 p-5">{primaryActions.map(({ icon: Icon, title, detail, recommended, run }) => <button key={title} type="button" onClick={() => choose(run)} className="group flex min-h-20 items-center gap-4 rounded-workstation border border-line bg-panel-muted p-4 text-left transition-workstation hover:border-ai/55 hover:bg-ai/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ai/70"><span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-workstation border border-line-strong bg-panel-float text-ai"><Icon size={19} /></span><span className="min-w-0 flex-1"><span className="flex items-center gap-2 text-sm font-semibold text-ink">{title}{recommended ? <span className="rounded-workstation border border-ai/35 bg-ai/10 px-1.5 py-0.5 text-[10px] font-normal text-ai">推荐</span> : null}</span><span className="mt-1 block text-xs leading-5 text-muted">{detail}</span></span><ArrowRight className="shrink-0 text-subtle transition-transform group-hover:translate-x-0.5 group-hover:text-ai" size={15} /></button>)}
          <details className="rounded-workstation border border-line bg-canvas">
            <summary className="flex min-h-10 cursor-pointer list-none items-center justify-between px-4 text-xs font-medium text-muted hover:text-ink">高级工具<span className="flex items-center gap-1 text-[11px] text-subtle">批量验证与学习候选<ChevronDown size={14} /></span></summary>
            <div className="grid gap-2 border-t border-line p-3 sm:grid-cols-2">{advancedActions.map(({ icon: Icon, title, detail, run }) => <button key={title} type="button" onClick={() => choose(run)} className="flex items-start gap-3 rounded-workstation border border-line bg-panel-muted p-3 text-left hover:border-ai/45"><Icon className="mt-0.5 shrink-0 text-ai" size={16} /><span><span className="block text-xs font-semibold text-ink">{title}</span><span className="mt-1 block text-[11px] leading-4 text-muted">{detail}</span></span></button>)}</div>
          </details>
        </div>
      </div>
      <footer className="flex items-center justify-between gap-3 border-t border-line px-5 py-3 text-[11px] leading-4 text-subtle"><span>文件默认只在本机处理 · Ctrl+O</span><span className="text-right">AI结果仅供医生复核参考，不作为独立诊断结论。</span></footer>
    </section>
  </div>;
}

export function CaseListItem({ item, selected, onClick, onContextMenu, onOpenMenu }: { item: CaseListRecord; selected: boolean; onClick: () => void; onContextMenu: (event: MouseEvent<HTMLElement>) => void; onOpenMenu: (event: MouseEvent<HTMLButtonElement>) => void }) {
  return <div onContextMenu={onContextMenu} className={`group mb-1 flex items-stretch rounded-workstation border transition-workstation ${selected ? "border-ai/70 bg-ai/10" : "border-transparent hover:border-line hover:bg-panel"}`}>
    <button onClick={onClick} title="打开病例" className="min-w-0 flex-1 px-3 py-2 text-left">
      <div className="flex items-center justify-between gap-2"><span className="truncate text-sm font-medium">{item.patient}</span><span className={`h-2 w-2 shrink-0 rounded-full ${statusColor[item.status]}`} title={item.status} /></div>
      <div className="mt-1 flex items-center justify-between gap-2 text-xs text-subtle"><span>{item.exam}{typeof item.age === "number" ? ` · ${item.age} 岁` : ""}</span><span>{item.date ? item.date.slice(5, 10) : "未注明"}</span></div>
      <div className="mt-1 truncate font-mono text-[11px] text-muted">{item.id}</div>
    </button>
    <button type="button" aria-label={`打开 ${item.patient} 病例操作`} title={item.workspaceArchived ? "病例操作：恢复" : "病例操作：归档"} onClick={onOpenMenu} className="my-1.5 mr-1 flex w-8 shrink-0 items-center justify-center rounded-workstation text-subtle opacity-70 hover:bg-panel-float hover:text-ink focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ai/70 group-hover:opacity-100">
      <MoreHorizontal size={16} />
    </button>
  </div>;
}
