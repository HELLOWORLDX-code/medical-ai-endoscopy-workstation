import { useEffect, useRef, useState } from "react";
import { Box, Cloud, Download, LoaderCircle, RotateCcw, X } from "lucide-react";
import * as THREE from "three";

import type { CalibrationMatch, CalibrationProfileSummary, ReconstructionQuality, ReconstructionResult, VideoInspection } from "../../lib/local-api";
import { Button } from "../ui/button";
import { VideoLumenPreview } from "./video-lumen-preview";

type OrbitState = { yaw: number; pitch: number; radius: number };
type SelectedSourcePoint = {
  pointIndex: number;
  frameIndex: number;
  timestampMs: number;
  pixelX: number;
  pixelY: number;
};

function downloadText(fileName: string, content: string, mimeType: string) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = fileName;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

function buildPly(result: ReconstructionResult) {
  const header = [
    "ply",
    "format ascii 1.0",
    "comment Endoscopy AI relative sparse point cloud",
    "comment metric_scale_available false",
    "comment mesh_generated false",
    `comment clinical_scope ${result.clinical_scope || "relative_sparse_map_only_no_mesh_or_measurement"}`,
    "comment not_for_mm_measurement_lesion_volume_or_surgical_localization",
    `comment quality_state ${result.reconstruction_quality?.state || "not_recorded"}`,
    `comment source_window_ms ${result.source_window_start_ms}-${result.source_window_end_ms}`,
    `comment video_source_sha256 ${result.persistence?.video_source_hash || "not_case_archived"}`,
    `element vertex ${result.points.length}`,
    "property float x",
    "property float y",
    "property float z",
    "property uchar red",
    "property uchar green",
    "property uchar blue",
    "end_header",
  ];
  return `${header.join("\n")}\n${result.points.map((point) => `${point.x} ${point.y} ${point.z} ${point.r} ${point.g} ${point.b}`).join("\n")}\n`;
}

function buildExportJson(result: ReconstructionResult) {
  return JSON.stringify({
    export_type: "endoscopy_relative_sparse_point_cloud_record",
    geometry_scope: {
      metric_scale_available: false,
      mesh_generated: false,
      clinical_scope: result.clinical_scope || "relative_sparse_map_only_no_mesh_or_measurement",
      allowed_use: "local_relative_spatial_review",
      prohibited_uses: ["millimeter_measurement", "lesion_volume", "surgical_localization", "diagnostic_conclusion"],
    },
    result,
  }, null, 2);
}

export function ReconstructionDialog({
  open,
  videoReady,
  capabilityMessage,
  quality,
  video,
  calibration,
  calibrationProfiles,
  selectedCalibrationProfileId,
  result,
  running,
  cancelRequested,
  progress,
  message,
  onStart,
  onCancel,
  onOpenCalibration,
  onSelectCalibration,
  onReinspectVideo,
  onSeekSourceFrame,
  onClose,
}: {
  open: boolean;
  videoReady: boolean;
  capabilityMessage: string;
  quality: ReconstructionQuality | null;
  video: VideoInspection | null;
  calibration: CalibrationMatch | null;
  calibrationProfiles: CalibrationProfileSummary[];
  selectedCalibrationProfileId: string;
  result: ReconstructionResult | null;
  running: boolean;
  cancelRequested: boolean;
  progress: number;
  message: string;
  onStart: () => void;
  onCancel: () => void;
  onOpenCalibration: () => void;
  onSelectCalibration: (profileId: string) => void;
  onReinspectVideo: () => void;
  onSeekSourceFrame: (milliseconds: number) => void;
  onClose: () => void;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const orbitRef = useRef<OrbitState>({ yaw: 0.72, pitch: -0.22, radius: 2.8 });
  const pointerRef = useRef<{ x: number; y: number } | null>(null);
  const renderRef = useRef<(() => void) | null>(null);
  const [webglError, setWebglError] = useState("");
  const [selectedTrajectoryTimestamp, setSelectedTrajectoryTimestamp] = useState<number | null>(null);
  const [selectedSourcePoint, setSelectedSourcePoint] = useState<SelectedSourcePoint | null>(null);
  const [workspaceView, setWorkspaceView] = useState<"lumen" | "map">("lumen");

  useEffect(() => setWebglError(""), [result]);
  useEffect(() => setSelectedTrajectoryTimestamp(result?.camera_trajectory[0]?.source_timestamp_ms ?? null), [result]);
  useEffect(() => setSelectedSourcePoint(null), [result]);
  useEffect(() => {
    if (open) setWorkspaceView(result?.points.length ? "map" : "lumen");
  }, [open, result]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !running) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, open, running]);

  useEffect(() => {
    const host = hostRef.current;
    if (!open || !host || !result?.points.length) return;

    let renderer: any;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "high-performance" });
    } catch {
      setWebglError("本机图形环境无法显示三维点云；仍可导出 PLY 或 JSON 供复核。 ");
      return;
    }
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.01, 100);
    renderer.setClearColor(0x07090c, 1);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    host.replaceChildren(renderer.domElement);
    const onContextLost = (event: Event) => {
      event.preventDefault();
      setWebglError("三维画布已停止响应；仍可导出当前 PLY 或 JSON 结果。 ");
    };
    renderer.domElement.addEventListener("webglcontextlost", onContextLost, false);

    const bounds = result.points.reduce((value, point) => ({
      minX: Math.min(value.minX, point.x), maxX: Math.max(value.maxX, point.x),
      minY: Math.min(value.minY, point.y), maxY: Math.max(value.maxY, point.y),
      minZ: Math.min(value.minZ, point.z), maxZ: Math.max(value.maxZ, point.z),
    }), { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity, minZ: Infinity, maxZ: -Infinity });
    const center = new THREE.Vector3((bounds.minX + bounds.maxX) / 2, (bounds.minY + bounds.maxY) / 2, (bounds.minZ + bounds.maxZ) / 2);
    const scale = Math.max(bounds.maxX - bounds.minX, bounds.maxY - bounds.minY, bounds.maxZ - bounds.minZ, 0.001);
    const positions = new Float32Array(result.points.length * 3);
    const colors = new Float32Array(result.points.length * 3);
    result.points.forEach((point, index) => {
      positions[index * 3] = (point.x - center.x) / scale;
      positions[index * 3 + 1] = -(point.y - center.y) / scale;
      positions[index * 3 + 2] = (point.z - center.z) / scale;
      colors[index * 3] = point.r / 255;
      colors[index * 3 + 1] = point.g / 255;
      colors[index * 3 + 2] = point.b / 255;
    });
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geometry.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    const material = new THREE.PointsMaterial({ size: 0.017, sizeAttenuation: true, vertexColors: true, transparent: true, opacity: 0.94 });
    const pointCloud = new THREE.Points(geometry, material);
    scene.add(pointCloud);
    const trajectoryGeometry = new THREE.BufferGeometry();
    const trajectoryPositions = new Float32Array(result.camera_trajectory.length * 3);
    result.camera_trajectory.forEach((point, index) => {
      trajectoryPositions[index * 3] = (point.x - center.x) / scale;
      trajectoryPositions[index * 3 + 1] = -(point.y - center.y) / scale;
      trajectoryPositions[index * 3 + 2] = (point.z - center.z) / scale;
    });
    trajectoryGeometry.setAttribute("position", new THREE.BufferAttribute(trajectoryPositions, 3));
    const trajectoryMaterial = new THREE.LineBasicMaterial({ color: 0x22b8cf, transparent: true, opacity: 0.88 });
    scene.add(new THREE.Line(trajectoryGeometry, trajectoryMaterial));
    scene.add(new THREE.AmbientLight(0xffffff, 0.4));

    const render = () => {
      const orbit = orbitRef.current;
      const horizontal = Math.cos(orbit.pitch) * orbit.radius;
      camera.position.set(Math.cos(orbit.yaw) * horizontal, Math.sin(orbit.pitch) * orbit.radius, Math.sin(orbit.yaw) * horizontal);
      camera.lookAt(0, 0, 0);
      renderer.render(scene, camera);
    };
    renderRef.current = render;
    const resize = () => {
      const width = Math.max(1, host.clientWidth);
      const height = Math.max(1, host.clientHeight);
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      render();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(host);
    const raycaster = new THREE.Raycaster();
    raycaster.params.Points = { threshold: 0.035 };
    const pointer = new THREE.Vector2();
    let clickStart: { x: number; y: number } | null = null;
    const rememberClickStart = (event: PointerEvent) => {
      clickStart = { x: event.clientX, y: event.clientY };
    };
    const selectSourcePoint = (event: PointerEvent) => {
      if (!clickStart || Math.hypot(event.clientX - clickStart.x, event.clientY - clickStart.y) > 5) {
        clickStart = null;
        return;
      }
      clickStart = null;
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const match = raycaster.intersectObject(pointCloud, false)[0];
      const pointIndex = match?.index;
      if (pointIndex === undefined) return;
      const source = result.points[pointIndex];
      if (!source) return;
      setSelectedSourcePoint({
        pointIndex,
        frameIndex: source.source_frame_index,
        timestampMs: source.source_timestamp_ms,
        pixelX: source.source_pixel_x,
        pixelY: source.source_pixel_y,
      });
    };
    // Listen on the capture-owning host. React captures the pointer there for
    // orbit dragging, so canvas-level pointerup is not guaranteed to fire.
    host.addEventListener("pointerdown", rememberClickStart);
    host.addEventListener("pointerup", selectSourcePoint);
    resize();
    return () => {
      observer.disconnect();
      renderRef.current = null;
      renderer.domElement.removeEventListener("webglcontextlost", onContextLost);
      host.removeEventListener("pointerdown", rememberClickStart);
      host.removeEventListener("pointerup", selectSourcePoint);
      geometry.dispose();
      material.dispose();
      trajectoryGeometry.dispose();
      trajectoryMaterial.dispose();
      renderer.dispose();
      host.replaceChildren();
    };
  }, [open, result]);

  if (!open) return null;
  const canExport = Boolean(result?.points.length);
  const traceablePointCount = result?.points.filter((point) => Number.isInteger(point.source_frame_index) && Number.isFinite(point.source_pixel_x) && Number.isFinite(point.source_pixel_y)).length || 0;
  const canStart = videoReady && (quality?.state === "relative_map_candidate" || quality?.state === "relative_map_only");
  const qualityStateLabel = quality?.state === "relative_map_candidate" ? "可生成相对空间地图" : quality?.state === "relative_map_only" ? "仅可生成相对空间地图" : "不建议重建";
  const busyLabel = progress > 0 ? `${Math.min(99, progress)}% · ${message || "正在计算"}` : "正在准备本地相对空间地图";
  return <div className="dialog-backdrop fixed inset-0 z-40 flex items-center justify-center p-4">
    <section role="dialog" aria-modal="true" aria-label="视频相对空间地图" className="result-reveal flex max-h-[calc(100vh-32px)] w-full max-w-6xl flex-col overflow-y-auto rounded-workstation border border-line-strong bg-panel">
      <header className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
        <div className="min-w-0"><h2 className="text-base font-semibold text-ink">视频相对空间地图</h2><p className="mt-1 text-xs leading-5 text-muted">{capabilityMessage}</p></div>
        <Button size="icon" variant="ghost" title="关闭空间地图" aria-label="关闭空间地图" disabled={running} onClick={onClose}><X size={17} /></Button>
      </header>
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_260px] max-lg:grid-cols-1">
        <div className="relative min-h-[300px] bg-viewer sm:min-h-[420px]">
          {videoReady && video ? <div className="absolute right-4 top-4 z-10 flex gap-1 rounded-workstation border border-line bg-panel-float/95 p-1"><Button size="compact" variant={workspaceView === "lumen" ? "default" : "quiet"} onClick={() => setWorkspaceView("lumen")}><Box size={14} />内腔预览</Button><Button size="compact" variant={workspaceView === "map" ? "default" : "quiet"} disabled={!canExport} onClick={() => setWorkspaceView("map")}><Cloud size={14} />相对点云</Button></div> : null}
          {workspaceView === "lumen" && videoReady && video
            ? <VideoLumenPreview video={video} />
            : canExport && !webglError
              ? <div ref={hostRef} className="absolute inset-0 touch-none" onPointerDown={(event) => { pointerRef.current = { x: event.clientX, y: event.clientY }; event.currentTarget.setPointerCapture(event.pointerId); }} onPointerMove={(event) => { const previous = pointerRef.current; if (!previous) return; const orbit = orbitRef.current; orbit.yaw += (event.clientX - previous.x) * 0.012; orbit.pitch = Math.max(-1.28, Math.min(1.28, orbit.pitch + (event.clientY - previous.y) * 0.01)); pointerRef.current = { x: event.clientX, y: event.clientY }; renderRef.current?.(); }} onPointerUp={() => { pointerRef.current = null; }} onPointerCancel={() => { pointerRef.current = null; }} onLostPointerCapture={() => { pointerRef.current = null; }} onWheel={(event) => { event.preventDefault(); orbitRef.current.radius = Math.max(1.2, Math.min(7, orbitRef.current.radius * (event.deltaY > 0 ? 1.08 : 0.92))); renderRef.current?.(); }} />
              : <div className="flex h-full min-h-[300px] flex-col items-center justify-center px-8 text-center"><p className="text-sm font-medium text-ink">{webglError || (videoReady ? "等待生成视频相对空间地图" : "请先导入一段连续内镜检查视频")}</p><p className="mt-2 max-w-md text-xs leading-5 text-muted">{webglError ? "点云未丢失；可通过右侧按钮导出本地结果。" : videoReady ? "系统会先验证清晰度、反光、连续帧视差和特征质量；不达标时仍可查看研究用途的内腔估算预览，但不会生成可追溯空间点云。" : "单张图片、报告单和关键帧缩略图不能用于可追溯空间重建。"}</p></div>}
          {workspaceView === "map" && canExport ? <div className="absolute bottom-3 left-3 rounded-workstation border border-line bg-panel-float/95 px-3 py-2 text-xs text-muted">拖动旋转 · 滚轮缩放 · 点击空间点查看来源帧</div> : null}
        </div>
        <aside className="border-l border-line bg-panel-muted p-4 max-lg:border-l-0 max-lg:border-t">
          <div className="flex items-center justify-between gap-2"><p className="text-xs font-medium text-subtle">本地空间状态</p><span className="rounded-workstation border border-review/30 px-2 py-1 text-[10px] text-review">内腔预览：研究估算</span></div>
        {videoReady && video ? <div className="mt-3 rounded-workstation border border-ai/30 bg-ai/5 p-3 text-xs leading-5 text-muted"><p className="font-medium text-ink">视频纹理驱动的解剖示意已就绪</p><p className="mt-1">系统按视频文件名匹配结肠、直肠、胃或食管示意模板，并将最多 {Math.min(6, video.keyframes.length)} 张关键帧进行环形展开，生成与本段视频颜色和黏膜纹理一致的内壁。远端视野保留对应真实关键帧；它仍不代表患者真实解剖尺寸、病灶深度或手术定位。</p></div> : null}
          {!quality && videoReady ? <div role="status" className="mt-3 rounded-workstation border border-ai/25 bg-ai/5 p-3 text-xs leading-5 text-ai">正在检查视频质量，完成前暂不能建图。</div> : null}
          {quality ? <div className={`mt-3 rounded-workstation border p-3 text-xs leading-5 ${quality.state === "not_reconstructable" ? "border-critical/35 bg-critical/5 text-critical" : quality.state === "relative_map_only" ? "border-review/35 bg-review/5 text-review" : "border-success/35 bg-success/5 text-success"}`}><p className="font-medium">{qualityStateLabel}</p><p className="mt-1 text-muted">质量分 {quality.score} · 有效视野 {Math.round(quality.valid_view_ratio * 100)}% · 连续匹配 {Math.round(quality.stable_pair_ratio * 100)}% · 几何一致性 {Math.round(quality.geometric_inlier_ratio * 100)}% · 疑似形变/遮挡 {Math.round(quality.nonrigid_or_occluded_pair_ratio * 100)}% · 反光 {Math.round(quality.specular_ratio * 100)}%</p><p className="mt-2 text-muted">{quality.message}</p></div> : null}
          <label className="mt-3 block text-xs font-medium text-ink">本次视频设备档案<select value={selectedCalibrationProfileId} disabled={running} onChange={(event) => onSelectCalibration(event.target.value)} className="mt-2 h-9 w-full rounded-workstation border border-line bg-panel px-2 text-xs text-ink outline-none focus:border-ai disabled:cursor-not-allowed disabled:opacity-60"><option value="">不使用设备档案（仅相对坐标）</option>{calibrationProfiles.map((profile) => <option key={profile.profile_id} value={profile.profile_id}>{profile.device_label} · {profile.width}×{profile.height} · {profile.status === "validated" ? "已验证" : "草稿"}</option>)}</select></label>
          <Button className="mt-2 w-full" size="compact" variant="quiet" disabled={running || !videoReady} onClick={onReinspectVideo}>按所选档案重新检查视频</Button>
          {calibration ? <CalibrationStatus calibration={calibration} /> : null}
          {running ? <div className="mt-3 flex items-start gap-2 rounded-workstation border border-ai/30 bg-ai/5 p-3 text-xs leading-5 text-ink"><LoaderCircle className="mt-0.5 shrink-0 animate-spin text-ai" size={16} /><span>{busyLabel}</span></div> : null}
          {!running && !result && message ? <div role="alert" className="mt-3 rounded-workstation border border-review/35 bg-review/5 p-3 text-xs leading-5 text-review">{message}</div> : null}
          {result ? <div className="mt-3 space-y-3"><div className="grid grid-cols-3 gap-2"><Metric label="点云" value={String(result.point_count)} /><Metric label="有效帧对" value={String(result.accepted_pairs)} /><Metric label="轨迹点" value={String(result.camera_trajectory.length)} /></div>{result.persistence ? <p className="rounded-workstation border border-success/30 bg-success/5 px-2 py-2 text-xs leading-5 text-success">已归档至病例 {result.persistence.exam_id} · 空间记录 {result.persistence.reconstruction_id}</p> : <p className="rounded-workstation border border-review/30 bg-review/5 px-2 py-2 text-xs leading-5 text-review">当前为未绑定病例的临时结果；不会进入正式报告或病例归档。</p>}<p className="text-xs leading-5 text-muted">可追溯点 {traceablePointCount}/{result.point_count}：每个点都保留来源帧、时间戳和原图像素坐标，可在导出的 JSON 中复核。</p><p className="text-xs leading-5 text-muted">青色线为相对镜头轨迹，不代表患者解剖路径或毫米尺度。来源片段：{formatMilliseconds(result.source_window_start_ms)} - {formatMilliseconds(result.source_window_end_ms)}。</p>{selectedSourcePoint ? <div className="rounded-workstation border border-ai/30 bg-ai/5 p-2.5 text-xs leading-5"><p className="font-medium text-ai">已选空间点 #{selectedSourcePoint.pointIndex + 1}</p><p className="mt-1 text-muted">来源帧 {selectedSourcePoint.frameIndex} · {formatMilliseconds(selectedSourcePoint.timestampMs)} · 原图像素 ({Math.round(selectedSourcePoint.pixelX)}, {Math.round(selectedSourcePoint.pixelY)})</p><Button className="mt-2 w-full" size="compact" variant="quiet" onClick={() => onSeekSourceFrame(selectedSourcePoint.timestampMs)}>回到该点的原始视频帧</Button></div> : null}{result.feature_preprocessing ? <p className="rounded-workstation border border-line bg-panel px-2 py-2 text-xs leading-5 text-muted">几何特征预处理：输入 {result.feature_preprocessing.input_frame_count} 帧；平均强反光 {Math.round((result.feature_preprocessing.mean_specular_pixel_ratio || 0) * 100)}%，匹配屏蔽 {Math.round((result.feature_preprocessing.mean_masked_feature_pixel_ratio || 0) * 100)}%。{result.feature_preprocessing.notice}</p> : null}{result.camera_trajectory.length ? <div className="rounded-workstation border border-line bg-panel p-2.5"><label className="block text-xs font-medium text-ink">复核轨迹来源帧<select className="mt-2 h-9 w-full rounded-workstation border border-line bg-panel-muted px-2 text-xs text-ink outline-none focus:border-ai" value={selectedTrajectoryTimestamp ?? ""} onChange={(event) => setSelectedTrajectoryTimestamp(Number(event.target.value))}>{result.camera_trajectory.map((point, index) => <option key={`${point.source_timestamp_ms}-${index}`} value={point.source_timestamp_ms}>轨迹点 {index + 1} · {formatMilliseconds(point.source_timestamp_ms)}</option>)}</select></label><Button className="mt-2 w-full" size="compact" variant="quiet" disabled={selectedTrajectoryTimestamp === null} onClick={() => { if (selectedTrajectoryTimestamp !== null) onSeekSourceFrame(selectedTrajectoryTimestamp); }}>回到原始视频帧</Button></div> : null}{result.semantic_geometry_screen ? <p className="rounded-workstation border border-ai/25 bg-ai/5 px-2 py-2 text-xs leading-5 text-muted">遮挡筛查：{result.semantic_geometry_screen.state === "completed" ? `已筛查 ${result.semantic_geometry_screen.screened_frame_count} 帧，保留 ${result.semantic_geometry_screen.retained_frame_count} 帧用于匹配。` : "本次未启用语义筛查。"} 息肉候选仅作为复核证据，不会生成三维表面。</p> : null}<p className="text-xs leading-5 text-muted">{result.quality_message}</p><div className="flex flex-wrap gap-2"><Button size="compact" variant="quiet" title="恢复默认视角" onClick={() => { orbitRef.current = { yaw: 0.72, pitch: -0.22, radius: 2.8 }; renderRef.current?.(); }}><RotateCcw size={14} />恢复视角</Button><Button size="compact" variant="quiet" title="导出 PLY 点云" onClick={() => downloadText("内镜相对点云.ply", buildPly(result), "application/octet-stream")}><Download size={14} />导出 PLY</Button><Button size="compact" variant="quiet" title="导出 JSON 结果" onClick={() => downloadText("内镜相对空间地图结果.json", buildExportJson(result), "application/json")}><Download size={14} />导出 JSON</Button></div></div> : null}
          <div className="mt-4 border-t border-line pt-4"><p className="text-xs leading-5 text-muted">{result?.notice || "AI结果仅供医生复核参考，不作为独立诊断结论。"}</p></div>
          <div className="mt-4 flex flex-wrap gap-2">{running ? <Button className="flex-1" variant="ghost" disabled={cancelRequested} onClick={onCancel}>{cancelRequested ? "正在取消" : "取消任务"}</Button> : <Button className="flex-1" variant="default" disabled={!canStart} onClick={onStart}>{result ? "重新生成相对地图" : "生成相对空间地图"}</Button>}<Button variant="quiet" onClick={onOpenCalibration} disabled={running}>设备标定</Button><Button variant="quiet" onClick={onClose} disabled={running}>关闭</Button></div>
        </aside>
      </div>
    </section>
  </div>;
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div className="rounded-workstation border border-line bg-panel px-2 py-2"><p className="text-[11px] text-subtle">{label}</p><p className="mt-1 text-sm font-semibold text-ink">{value}</p></div>;
}

function CalibrationStatus({ calibration }: { calibration: CalibrationMatch }) {
  const label = calibration.state === "matched_validated"
    ? "已匹配验证设备档案"
    : calibration.state === "resolution_mismatch"
      ? "标定分辨率不匹配"
      : calibration.state === "profile_not_validated"
        ? "设备档案待验证"
        : "未选择设备标定档案";
  const tone = calibration.state === "matched_validated"
    ? "border-success/35 bg-success/5 text-success"
    : calibration.state === "uncalibrated"
      ? "border-line bg-panel text-muted"
      : "border-review/35 bg-review/5 text-review";
  return <div className={`mt-3 rounded-workstation border p-3 text-xs leading-5 ${tone}`}>
    <p className="font-medium">设备标定：{label}</p>
    {calibration.profile ? <p className="mt-1 text-muted">{calibration.profile.device_label} · {calibration.profile.width}×{calibration.profile.height} · {calibration.profile.status === "validated" ? "已验证" : "草稿"}</p> : null}
    <p className="mt-2 text-muted">{calibration.message}</p>
  </div>;
}

function formatMilliseconds(value: number) {
  const totalSeconds = Math.max(0, Math.floor(value / 1000));
  return `${Math.floor(totalSeconds / 60)}:${String(totalSeconds % 60).padStart(2, "0")}`;
}
