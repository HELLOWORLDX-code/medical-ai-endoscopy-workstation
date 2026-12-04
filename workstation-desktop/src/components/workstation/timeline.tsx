import { ChevronLeft, ChevronRight, Pause, Play } from "lucide-react";

import type { VideoAnalysis, VideoInspection } from "../../lib/local-api";
import { Button } from "../ui/button";
import type { ViewerSourceMode } from "./viewer";

type VideoState = "idle" | "loading" | "ready" | "failed";

function PrototypeKeyframes({ frame, image, onFrame, presentationMode }: { frame: number; image: string; onFrame: (frame: number) => void; presentationMode: boolean }) {
  return <div className="mt-2 flex gap-2 overflow-hidden">
    {[24, 42, 68, 86, 104].map((keyframe) => <button key={keyframe} onClick={() => onFrame(keyframe)} className={`keyframe ${frame === keyframe ? "keyframe-active" : ""}`}>
      {presentationMode
        ? <span className="flex h-full min-h-10 items-center justify-center bg-panel-float text-[10px] text-muted">关键帧</span>
        : <img src={image} alt={`模拟关键帧 ${keyframe}`} />}
      <span>{String(keyframe).padStart(2, "0")}s</span>
    </button>)}
  </div>;
}

function VideoKeyframes({ video, positionMs, presentationMode, selectedKeyframeId, onSeek, onSelect }: { video: VideoInspection; positionMs: number; presentationMode: boolean; selectedKeyframeId?: string | null; onSeek: (milliseconds: number) => void; onSelect?: (keyframeId: string) => void }) {
  return <div className="timeline-keyframes mt-2 flex gap-2 overflow-x-auto pb-1">
    {video.keyframes.map((keyframe) => {
      const active = selectedKeyframeId === keyframe.keyframe_id || (!selectedKeyframeId && Math.abs(positionMs - keyframe.timestamp_ms) <= Math.max(500, 1000 / video.fps));
      const qualityLabel = keyframe.quality.state === "usable" ? "适合复核" : keyframe.quality.state === "limited" ? "有限可用" : "不建议用于空间建图";
      return <button key={keyframe.keyframe_id} aria-pressed={selectedKeyframeId === keyframe.keyframe_id} onClick={() => { onSelect?.(keyframe.keyframe_id); onSeek(keyframe.timestamp_ms); }} className={`keyframe shrink-0 ${active ? "keyframe-active" : ""} ${keyframe.quality.state === "not_usable" ? "opacity-65" : ""}`} title={`选择第 ${keyframe.frame_index} 帧进行医生复核；${qualityLabel}，质量分 ${keyframe.quality.score}`}>
        {presentationMode
          ? <span className="flex h-full min-h-10 items-center justify-center bg-panel-float text-[10px] text-muted">关键帧</span>
          : <img src={`data:image/jpeg;base64,${keyframe.thumbnail_jpeg_base64}`} alt={`${formatTimestamp(keyframe.timestamp_ms)} 关键帧`} />}
        <span>{formatTimestamp(keyframe.timestamp_ms)} · {Math.round(keyframe.quality.score)}</span>
      </button>;
    })}
  </div>;
}

export function VideoTimeline({ frame, image, playing, onFrame, onPlaying, sourceMode, hasSource = true, presentationMode = false, video, videoState = "idle", videoMessage = "", videoAnalysis, videoAnalysisState = "idle", videoAnalysisProgress = 0, positionMs = 0, playbackRate = 1, selectedKeyframeId, onVideoSeek, onVideoPlaybackRate, onVideoKeyframeSelect, onVideoSegmentSelect }: { frame: number; image: string; playing: boolean; onFrame: (frame: number) => void; onPlaying: () => void; sourceMode: ViewerSourceMode; hasSource?: boolean; presentationMode?: boolean; video?: VideoInspection | null; videoState?: VideoState; videoMessage?: string; videoAnalysis?: VideoAnalysis | null; videoAnalysisState?: "idle" | "preparing" | "running" | "completed" | "failed" | "cancelled"; videoAnalysisProgress?: number; positionMs?: number; playbackRate?: number; selectedKeyframeId?: string | null; onVideoSeek?: (milliseconds: number) => void; onVideoPlaybackRate?: (rate: number) => void; onVideoKeyframeSelect?: (keyframeId: string) => void; onVideoSegmentSelect?: (segmentId: string) => void }) {
  if (!hasSource) {
    return <footer className="workstation-timeline flex h-[72px] items-center justify-between overflow-hidden border-t border-line bg-panel px-4"><div><p className="text-sm font-medium text-ink">等待导入资料</p><p className="mt-1 text-xs text-subtle">导入视频后，这里会显示真实时长、播放控制、关键帧和质量状态。</p></div><span className="rounded-workstation border border-line px-2 py-1 text-xs text-muted">尚无资料</span></footer>;
  }
  if (sourceMode === "video") {
    if (videoState !== "ready" || !video || !onVideoSeek) {
      return <footer className="workstation-timeline flex h-[88px] items-center justify-between overflow-hidden border-t border-line bg-panel px-4"><div><p className="text-sm font-medium text-ink">检查视频时间轴</p><p className="mt-1 text-xs text-subtle">{videoState === "loading" ? "正在读取真实时长、帧率并提取关键帧。" : videoMessage || "尚未读取到可用视频元数据。"}</p></div><span className={`rounded-workstation border px-2 py-1 text-xs ${videoState === "failed" ? "border-critical/30 text-critical" : "border-line text-muted"}`}>{videoState === "loading" ? "读取中" : "不可用"}</span></footer>;
    }
    const frameStep = 1000 / video.fps;
    const usableKeyframes = video.keyframes.filter((item) => item.quality.state === "usable").length;
    return <footer className="workstation-timeline h-[144px] overflow-hidden border-t border-line bg-panel px-3 py-2">
      <div className="flex h-8 items-center justify-between gap-3"><div className="flex min-w-0 items-center gap-1"><Button size="icon" variant="ghost" title="前一帧" onClick={() => onVideoSeek(Math.max(0, positionMs - frameStep))}><ChevronLeft size={17} /></Button><Button size="icon" variant="quiet" title={playing ? "暂停（空格）" : "播放（空格）"} onClick={onPlaying}>{playing ? <Pause size={16} /> : <Play size={16} />}</Button><Button size="icon" variant="ghost" title="后一帧" onClick={() => onVideoSeek(Math.min(video.duration_ms, positionMs + frameStep))}><ChevronRight size={17} /></Button><span className="ml-2 truncate font-mono text-xs text-muted">{formatTimestamp(positionMs)} / {formatTimestamp(video.duration_ms)}</span><label className="timeline-speed ml-2 flex shrink-0 items-center gap-1 text-xs text-muted">倍速<select aria-label="视频播放速度" value={playbackRate} onChange={(event) => onVideoPlaybackRate?.(Number(event.target.value))} className="h-7 rounded-workstation border border-line bg-panel-float px-2 text-xs text-ink outline-none focus:border-ai"><option value={0.5}>0.5×</option><option value={1}>1×</option><option value={1.5}>1.5×</option><option value={2}>2×</option></select></label></div><div className="timeline-metadata flex min-w-0 items-center gap-2 text-xs text-subtle"><span>{video.width}×{video.height}</span><span>{video.fps.toFixed(2)} FPS</span><span className="hidden 2xl:inline">{video.frame_count} 帧{video.codec ? ` · ${video.codec}` : ""}</span><span className={`rounded-workstation border px-2 py-1 ${usableKeyframes ? "border-success/30 text-success" : "border-review/30 text-review"}`}>关键帧 {usableKeyframes}/{video.keyframes.length}</span><span className={`rounded-workstation border px-2 py-1 ${videoAnalysisState === "completed" ? "border-success/30 text-success" : videoAnalysisState === "failed" ? "border-critical/30 text-critical" : "border-ai/30 text-ai"}`}>{videoAnalysisState === "completed" ? `AI 时间片 ${videoAnalysis?.segments.length || 0}` : videoAnalysisState === "running" || videoAnalysisState === "preparing" ? `AI ${videoAnalysisProgress}%` : videoAnalysisState === "cancelled" ? "AI 已停止" : "AI 待启动"}</span></div></div>
      <div className="timeline-seek relative mt-2 h-7 rounded-workstation border border-line bg-canvas"><input aria-label="视频时间定位" className="timeline-range" type="range" min="0" max={video.duration_ms} step={Math.max(1, Math.round(frameStep))} value={Math.min(video.duration_ms, positionMs)} onChange={(event) => onVideoSeek(Number(event.target.value))} />{video.keyframes.map((keyframe) => <span key={keyframe.keyframe_id} className="pointer-events-none absolute top-1 h-5 w-px bg-ai/60" style={{ left: `${keyframe.timestamp_ms / video.duration_ms * 100}%` }} title={`关键帧 ${formatTimestamp(keyframe.timestamp_ms)}`} />)}{videoAnalysis?.segments.map((segment) => <button key={segment.segment_id} type="button" aria-label={`${segment.label}，${formatTimestamp(segment.representative_timestamp_ms)}`} className={`absolute top-0.5 z-10 h-6 min-w-1 rounded-sm ${segment.risk_level === "high" ? "bg-critical" : segment.risk_level === "review" ? "bg-review" : "bg-ai"}`} style={{ left: `${segment.start_ms / video.duration_ms * 100}%`, width: `${Math.max(0.35, (Math.max(segment.end_ms, segment.start_ms + 250) - segment.start_ms) / video.duration_ms * 100)}%` }} title={`${segment.label} · ${Math.round(segment.confidence * 100)}% · ${formatTimestamp(segment.representative_timestamp_ms)}`} onClick={() => { onVideoSegmentSelect?.(segment.segment_id); onVideoSeek(segment.representative_timestamp_ms); }} />)}</div>
      <VideoKeyframes video={video} positionMs={positionMs} presentationMode={presentationMode} selectedKeyframeId={selectedKeyframeId} onSeek={onVideoSeek} onSelect={onVideoKeyframeSelect} />
    </footer>;
  }
  if (sourceMode !== "prototype") {
    const modeLabel = sourceMode === "report" ? "报告资料模式" : sourceMode === "history" ? "历史病例模式" : "单张内镜图模式";
    return <footer className="workstation-timeline flex h-[72px] items-center justify-between overflow-hidden border-t border-line bg-panel px-4"><div><p className="text-sm font-medium text-ink">{modeLabel}</p><p className="mt-1 text-xs text-subtle">当前资料不是视频，不显示虚假的帧号和关键帧。</p></div><span className="rounded-workstation border border-line px-2 py-1 text-xs text-muted">静态资料</span></footer>;
  }
  return <footer className="workstation-timeline h-[132px] overflow-hidden border-t border-line bg-panel px-3 py-2"><div className="flex h-8 items-center justify-between"><div className="flex items-center gap-1"><Button size="icon" variant="ghost" title="前一帧" onClick={() => onFrame(Math.max(0, frame - 1))}><ChevronLeft size={17} /></Button><Button size="icon" variant="quiet" title={playing ? "暂停（空格）" : "播放（空格）"} onClick={onPlaying}>{playing ? <Pause size={16} /> : <Play size={16} />}</Button><Button size="icon" variant="ghost" title="后一帧" onClick={() => onFrame(Math.min(119, frame + 1))}><ChevronRight size={17} /></Button><span className="ml-2 font-mono text-xs text-muted">00:01:{String(frame).padStart(2, "0")} / 00:02:00</span></div><span className="timeline-metadata text-xs text-subtle">{presentationMode ? "汇报模式 · 医学缩略图已隐藏" : "时间轴视觉原型 · 未接入真实视频"}</span></div><div className="timeline-seek relative mt-2 h-7 rounded-workstation border border-line bg-canvas"><input aria-label="模拟视频帧定位" className="timeline-range" type="range" min="0" max="119" value={frame} onChange={(event) => onFrame(Number(event.target.value))} /></div><PrototypeKeyframes frame={frame} image={image} onFrame={onFrame} presentationMode={presentationMode} /></footer>;
}

function formatTimestamp(milliseconds: number): string {
  const totalSeconds = Math.max(0, Math.floor(milliseconds / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor(totalSeconds % 3600 / 60);
  const seconds = totalSeconds % 60;
  return hours > 0
    ? `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
    : `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}
