import { Box, Eye, EyeOff, Expand, FileInput, Focus, ImageOff, Layers3, LoaderCircle, Maximize2, PanelRightOpen, RotateCcw, ScanLine, ShieldCheck, ZoomIn, ZoomOut } from "lucide-react";
import { useEffect, useState } from "react";
import type { PointerEvent, Ref, RefObject } from "react";

import type { WorkstationFinding } from "../../lib/analysis-presentation";
import { Button } from "../ui/button";

export type ViewerSourceMode = "prototype" | "image" | "video" | "report" | "history";
type AnalysisState = "idle" | "preparing" | "running" | "completed" | "failed" | "cancelled";

export function ViewerToolbar({ overlay, presentationMode, zoom, sourceMode, hasSource = true, hasImageFindings = false, hasThreeDimensionalSource = false, localAnalysisState, onOverlay, onPresentationMode, onZoom, onThreeDimensional, onFullscreen, onOpenAnalysis, onRestoreHistoricalImage, historicalSourceLabel = "原图" }: { overlay: boolean; presentationMode: boolean; zoom: number; sourceMode: ViewerSourceMode; hasSource?: boolean; hasImageFindings?: boolean; hasThreeDimensionalSource?: boolean; localAnalysisState?: AnalysisState; onOverlay: () => void; onPresentationMode: () => void; onZoom: (value: number) => void; onThreeDimensional: () => void; onFullscreen: () => void; onOpenAnalysis?: () => void; onRestoreHistoricalImage?: () => void; historicalSourceLabel?: "原图" | "原视频" | "原报告" }) {
  const local = sourceMode !== "prototype";
  const report = sourceMode === "report";
  const video = sourceMode === "video";
  const history = sourceMode === "history";
  const localDone = localAnalysisState === "completed";
  const singleImageLumenReady = hasSource && (sourceMode === "prototype" || sourceMode === "image" || sourceMode === "history" || (sourceMode === "report" && hasThreeDimensionalSource));
  const threeDimensionalReady = hasSource && (sourceMode === "video" || singleImageLumenReady);
  const threeDimensionalTitle = sourceMode === "video"
    ? "打开连续视频的相对空间地图；质量不足时不会执行。"
    : singleImageLumenReady
      ? "打开基于当前图片纹理与候选位置的可旋转内腔三维示意，不作为真实三维重建或测量。"
      : "当前资料没有可追溯的配套影像，不能仅根据报告文字生成三维结构。";
  const threeDimensionalLabel = sourceMode === "video" ? "空间地图" : singleImageLumenReady ? "内腔示意" : "三维查看";
  const localStage = video
    ? localDone ? "视频 AI 已完成" : localAnalysisState === "running" || localAnalysisState === "preparing" ? "视频 AI 识别中" : "本地阅片"
    : localDone ? report ? "已识别" : "已分析" : localAnalysisState === "running" || localAnalysisState === "preparing" ? report ? "识别中" : "分析中" : report ? "待识别" : "待分析";
  const sourceTitle = history ? "本地历史病例" : !hasSource ? "本地病例工作区" : video ? "本地检查视频" : report ? "本地报告资料" : local ? "本地导入影像" : "预置资料影像";

  const originalCanBeShown = !presentationMode && !(history && !hasSource);
  const displayedSourceLabel = video ? "视频" : historicalSourceLabel;
  const originalToggleLabel = originalCanBeShown ? `关闭${displayedSourceLabel}` : `显示${displayedSourceLabel}`;
  const originalToggleTitle = originalCanBeShown
    ? "关闭原图并切换到汇报摘要"
    : history && !hasSource
      ? `从本地病例资料夹恢复已归档${historicalSourceLabel}`
      : "显示原始内镜画面";
  const toggleOriginal = history && !hasSource ? onRestoreHistoricalImage : onPresentationMode;

  return <div className="flex h-12 items-center gap-3 border-b border-line bg-panel px-3">
    <div className="flex min-w-0 items-center gap-2 text-xs text-muted"><span className="hidden shrink-0 font-medium text-ink 2xl:inline">{sourceTitle}</span><span className="hidden 2xl:inline">原图比例保持</span><span className="shrink-0 rounded-workstation border border-line px-2 py-1">{history ? "资料已导入" : !hasSource ? "等待选择" : local ? localStage : "阶段一"}</span><span className="hidden truncate text-subtle 2xl:inline" title="AI结果仅供医生复核参考，不作为独立诊断结论。">AI结果仅供医生复核参考，不作为独立诊断结论。</span></div>
    <div className="ml-auto flex shrink-0 items-center gap-1"><Button size="compact" variant={presentationMode ? "default" : "quiet"} title={originalToggleTitle} onClick={toggleOriginal} disabled={!hasSource && !history || report || (history && !hasSource && !onRestoreHistoricalImage)}>{originalCanBeShown ? <EyeOff size={14} /> : <Eye size={14} />}{originalToggleLabel}</Button><Button size="compact" variant={overlay ? "default" : "quiet"} title="切换 AI 标注（O）" onClick={onOverlay} disabled={presentationMode || !hasSource || (report && !hasImageFindings) || (local && !localDone && !video)}><Layers3 size={14} />AI 标注</Button><Button size="compact" variant="quiet" title={threeDimensionalTitle} onClick={onThreeDimensional} disabled={!threeDimensionalReady}><Box size={14} />{threeDimensionalLabel}</Button><Button className="viewer-zoom-control" size="icon" variant="ghost" title="适应窗口" onClick={() => onZoom(1)} disabled={presentationMode || !hasSource || video}><Focus size={16} /></Button><Button className="viewer-zoom-control" size="icon" variant="ghost" title="缩小" onClick={() => onZoom(Math.max(0.7, zoom - 0.1))} disabled={presentationMode || !hasSource || video}><ZoomOut size={16} /></Button><span className="viewer-zoom-control w-10 text-center text-xs text-muted">{video ? presentationMode ? "摘要" : "视频" : presentationMode ? "摘要" : `${Math.round(zoom * 100)}%`}</span><Button className="viewer-zoom-control" size="icon" variant="ghost" title="放大" onClick={() => onZoom(Math.min(1.8, zoom + 0.1))} disabled={presentationMode || !hasSource || video}><ZoomIn size={16} /></Button>{onOpenAnalysis ? <Button className="viewer-analysis-action" size="compact" variant="ghost" title="打开分析与复核面板" aria-label="打开分析与复核面板" onClick={onOpenAnalysis}><PanelRightOpen size={15} />复核</Button> : null}<Button size="icon" variant="ghost" title="全屏阅片（F）" onClick={onFullscreen}><Expand size={16} /></Button></div>
  </div>;
}

export function LesionOverlay({ visible, findings, focusedFindingId }: { visible: boolean; findings: WorkstationFinding[]; focusedFindingId?: string | null }) {
  if (!visible) return null;
  return <>{findings.filter((finding) => finding.box !== null).map((finding) => <div key={finding.id} className={`lesion-box ${finding.id === focusedFindingId ? "lesion-box-focused" : ""} ${finding.risk === "高优先" ? "lesion-box-critical" : finding.risk === "低优先" ? "lesion-box-secondary" : ""}`} style={{ left: finding.box?.left, top: finding.box?.top, width: finding.box?.width, height: finding.box?.height }}><span>{finding.title} · {finding.confidenceLabel || `${finding.confidence}%`}</span></div>)}</>;
}

export function MedicalViewer({ viewerRef, videoRef, overlay, presentationMode, zoom, offset, image, imageLabel, findings, focusedFindingId, sourceMode, hasSource = true, caseReady = false, currentExamId = "", localAnalysisState, isPdf = false, dragActive = false, onVideoReady, onVideoError, onVideoTime, onVideoPlay, onVideoPause, onRestoreHistoricalImage, historicalSourceLabel = "原图", onStartWorkflow, onPointerDown, onFit, onOverlay, onFullscreen }: { viewerRef: RefObject<HTMLDivElement>; videoRef?: Ref<HTMLVideoElement>; overlay: boolean; presentationMode: boolean; zoom: number; offset: { x: number; y: number }; image: string; imageLabel: string; findings: WorkstationFinding[]; focusedFindingId?: string | null; sourceMode: ViewerSourceMode; hasSource?: boolean; caseReady?: boolean; currentExamId?: string; localAnalysisState?: AnalysisState; isPdf?: boolean; dragActive?: boolean; onVideoReady?: () => void; onVideoError?: () => void; onVideoTime?: (milliseconds: number) => void; onVideoPlay?: () => void; onVideoPause?: () => void; onRestoreHistoricalImage?: () => void; historicalSourceLabel?: "原图" | "原视频" | "原报告"; onStartWorkflow?: () => void; onPointerDown: (event: PointerEvent<HTMLDivElement>) => void; onFit: () => void; onOverlay: () => void; onFullscreen: () => void }) {
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [imageAttempt, setImageAttempt] = useState(0);
  const [imageState, setImageState] = useState<"idle" | "loading" | "ready" | "failed">(image ? "loading" : "idle");
  const local = sourceMode !== "prototype";
  const report = sourceMode === "report" || (sourceMode === "history" && isPdf);
  const video = sourceMode === "video";
  const history = sourceMode === "history";
  const localDone = localAnalysisState === "completed";
  const localLabel = history ? "历史病例资料已载入" : video ? localDone ? "本地视频 AI 已完成" : localAnalysisState === "running" || localAnalysisState === "preparing" ? "本地视频 AI 识别中" : "本地视频与关键帧已就绪" : localDone ? report ? "已完成本机 OCR 识别" : "已完成本机 AI 分析" : localAnalysisState === "running" || localAnalysisState === "preparing" ? report ? "正在进行本机 OCR 识别" : "正在进行本机 AI 分析" : report ? "尚未进行 OCR 识别" : "尚未进行 AI 分析";

  useEffect(() => {
    setImageState(image ? "loading" : "idle");
    setImageAttempt(0);
  }, [image]);

  useEffect(() => {
    const closeMenu = (event: KeyboardEvent) => { if (event.key === "Escape") setMenu(null); };
    window.addEventListener("keydown", closeMenu);
    return () => window.removeEventListener("keydown", closeMenu);
  }, []);

  const staticImage = <div className="relative h-[72%] max-w-[92%] select-none transition-transform duration-workstation" style={{ transform: `translate(${offset.x}px, ${offset.y}px) scale(${zoom})` }}>
    <img key={`${image}-${imageAttempt}`} draggable={false} src={image} alt={`${imageLabel}${local ? `，${localLabel}` : "，仅用于工作站视觉原型"}`} onLoad={() => setImageState("ready")} onError={() => setImageState("failed")} className={`block h-full max-w-full rounded-workstation object-contain transition-opacity duration-workstation ${imageState === "ready" ? "opacity-100" : "opacity-0"}`} />
    {imageState === "loading" ? <div className="absolute inset-0 flex min-h-40 items-center justify-center rounded-workstation border border-line bg-panel/90"><div className="text-center"><LoaderCircle className="mx-auto animate-spin text-ai" size={22} /><p className="mt-3 text-sm font-medium text-ink">正在读取医学影像</p><p className="mt-1 text-xs text-muted">保持原始比例，不对影像进行拉伸。</p></div></div> : null}
    {imageState === "failed" ? <div className="absolute inset-0 flex min-h-40 items-center justify-center rounded-workstation border border-critical/40 bg-panel/95 p-6"><div className="text-center"><ImageOff className="mx-auto text-critical" size={24} /><p className="mt-3 text-sm font-medium text-ink">影像无法显示</p><p className="mt-1 max-w-sm text-xs leading-5 text-muted">文件可能已损坏、格式不受 WebView2 支持，或本地授权已失效。不会据此生成医学结论。</p><Button className="mt-4" size="compact" variant="quiet" onPointerDown={(event) => event.stopPropagation()} onClick={() => { setImageState("loading"); setImageAttempt((value) => value + 1); }}><RotateCcw size={14} />重新读取</Button></div></div> : null}
    <LesionOverlay visible={imageState === "ready" && overlay && (!local || (localDone && (!report || findings.some((finding) => finding.box !== null)) && !video))} findings={findings} focusedFindingId={focusedFindingId} />
  </div>;

  const highestConfidence = findings.reduce((maximum, finding) => Math.max(maximum, finding.confidence), 0);
  const presentationSummary = <div className="w-[min(680px,86%)] rounded-workstation border border-line-strong bg-panel p-8"><div className="flex items-start gap-4"><span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-workstation border border-ai/35 bg-ai/10 text-ai"><ShieldCheck size={22} /></span><div><p className="text-lg font-semibold text-ink">AI 辅助分析摘要</p><p className="mt-1 text-sm leading-6 text-muted">汇报视图已隐藏原始内镜画面，避免在非临床展示中直接呈现敏感影像。</p></div></div><div className="mt-7 grid grid-cols-3 gap-px overflow-hidden rounded-workstation border border-line bg-line"><div className="bg-panel-muted p-4"><p className="text-xs text-subtle">分析状态</p><p className="mt-2 text-base font-semibold text-ink">{localDone ? "分析完成" : "等待分析"}</p></div><div className="bg-panel-muted p-4"><p className="text-xs text-subtle">疑似区域</p><p className="mt-2 text-base font-semibold text-ink">{localDone ? `${findings.length} 处` : "—"}</p></div><div className="bg-panel-muted p-4"><p className="text-xs text-subtle">最高可信度</p><p className="mt-2 text-base font-semibold text-ink">{localDone && highestConfidence ? `${highestConfidence}%` : "—"}</p></div></div><p className="mt-6 border-t border-line pt-4 text-xs leading-5 text-review">AI结果仅供医生复核参考，不作为独立诊断结论。临床阅片时可点击顶部“显示原图”。</p></div>;
  const videoPlayer = <div className="relative inline-flex max-h-[82%] max-w-[94%] items-center justify-center bg-black"><video ref={videoRef} src={image} className="block max-h-full max-w-full object-contain" playsInline preload="metadata" onLoadedMetadata={onVideoReady} onError={onVideoError} onTimeUpdate={(event) => onVideoTime?.(event.currentTarget.currentTime * 1000)} onPlay={onVideoPlay} onPause={onVideoPause} /><div className="pointer-events-none absolute inset-0"><LesionOverlay visible={overlay && findings.length > 0} findings={findings} focusedFindingId={focusedFindingId} /></div></div>;
  const content = history && !image ? <div className="w-[min(620px,84%)] rounded-workstation border border-line-strong bg-panel p-8 text-center"><p className="text-base font-semibold">该病例资料已导入</p><p className="mt-2 text-sm leading-6 text-muted">病例的 AI、OCR、复核和报告记录已经载入。点击上方“显示{historicalSourceLabel}”或下方按钮，可直接从病例资料夹打开已归档{historicalSourceLabel}。</p>{onRestoreHistoricalImage ? <Button className="mt-5" variant="quiet" onClick={onRestoreHistoricalImage}><RotateCcw size={15} />打开已导入{historicalSourceLabel}</Button> : <p className="mt-4 text-xs leading-5 text-subtle">该病例保存了分析记录，但没有可打开的原始媒体；仍可在右侧查看已保存的 OCR、复核与报告。</p>}<p className="mt-3 text-[11px] leading-5 text-subtle">仅早期未归档病例会在首次打开时要求进行 SHA-256 一致性核对，核对成功后自动保存，不会重新分析。</p><p className="mt-3 font-mono text-xs text-subtle">{imageLabel}</p></div> : !hasSource ? <div className="w-[min(620px,84%)] rounded-workstation border border-line-strong bg-panel p-8 text-center"><span className="mx-auto flex h-11 w-11 items-center justify-center rounded-workstation border border-ai/35 bg-ai/10 text-ai"><FileInput size={21} /></span><p className="mt-4 text-lg font-semibold">{caseReady ? "病例已建立，等待导入资料" : "先建立病例，再导入资料"}</p><p className="mt-2 text-sm leading-6 text-muted">{caseReady ? `当前病例 ${currentExamId || "已建立"} 已准备好。可导入内镜图片、检查报告或视频；资料会持续保存到本病例。` : "请先创建一份本地病例，再导入内镜图片、检查报告或视频，避免资料归入错误病例。"}</p>{onStartWorkflow ? <Button className="mt-5 min-w-44" onClick={onStartWorkflow}><FileInput size={15} />{caseReady ? "导入检查资料" : "新建病例"}</Button> : null}<p className="mt-4 text-xs text-subtle">同一病例可连续保存多张图片 · 图片三模型分析 · 中文报告 OCR · 视频随播识别</p></div> : presentationMode && (sourceMode === "image" || sourceMode === "prototype" || sourceMode === "video" || sourceMode === "history") ? presentationSummary : video ? videoPlayer : report && isPdf && !findings.some((finding) => finding.box !== null) ? <div className="w-[min(620px,84%)] rounded-workstation border border-line-strong bg-panel p-8 text-center"><p className="text-base font-semibold">已选择 PDF 报告</p><p className="mt-2 text-sm leading-6 text-muted">本机 OCR 将读取报告文字并在右侧显示结构化内容。本阶段不伪造 PDF 阅览器。</p><p className="mt-4 font-mono text-xs text-subtle">{imageLabel}</p></div> : staticImage;

  return <div ref={viewerRef} data-workstation-viewer data-workstation-region="viewer" className="relative min-h-0 flex-1 overflow-hidden bg-viewer" onContextMenu={(event) => { event.preventDefault(); setMenu({ x: event.clientX - event.currentTarget.getBoundingClientRect().left, y: event.clientY - event.currentTarget.getBoundingClientRect().top }); }} onPointerDown={(event) => { setMenu(null); if (hasSource && !history && !video && !(report && isPdf)) onPointerDown(event); }}>
    <div className="absolute inset-0 medical-grid" /><div className="absolute inset-0 flex items-center justify-center overflow-hidden">{content}</div>
    {dragActive && <div className="absolute inset-4 z-20 flex items-center justify-center rounded-workstation border-2 border-dashed border-ai bg-canvas/90 text-center"><div><p className="text-sm font-semibold text-ink">松开以导入内镜图片</p><p className="mt-1 text-xs text-muted">支持 JPG、PNG、BMP、WEBP、TIFF</p></div></div>}
    <div className="absolute bottom-3 left-3 rounded-workstation border border-line bg-panel-float/95 px-3 py-2 text-xs text-muted">{history ? `${imageLabel} · 病例资料已导入` : hasSource ? `${imageLabel} · ${local ? localLabel : "仅用于视觉原型，不对应病例临床结论"}` : caseReady ? "病例已建立，等待导入检查资料" : "请先建立病例，再导入检查资料"}</div>
    {menu && <div className="viewer-menu" style={{ left: Math.min(menu.x, 260), top: Math.min(menu.y, 220) }} onPointerDown={(event) => event.stopPropagation()}><button disabled={video} onClick={() => { onFit(); setMenu(null); }}><Focus size={14} />适应窗口</button><button disabled={history || report || (local && !localDone && !video)} onClick={() => { onOverlay(); setMenu(null); }}><ScanLine size={14} />{overlay ? "隐藏" : "显示"}{local ? "AI 标注" : "模拟标注"}</button><button onClick={() => { onFullscreen(); setMenu(null); }}><Maximize2 size={14} />全屏阅片</button></div>}
  </div>;
}
