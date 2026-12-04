import { useEffect, useMemo, useRef, useState } from "react";
import { Box, ImageIcon, MapPin, RotateCcw, ScanLine, X } from "lucide-react";
import * as THREE from "three";

import { Button } from "../ui/button";
import { isTauriDesktop, localImageObjectUrl } from "../../lib/native-file-picker";
import type { WorkstationFinding } from "../../lib/analysis-presentation";
import {
  resolveImage3dDemoCase,
  type Image3dDemoCase,
  type Image3dScene,
} from "../../lib/image-3d-demo-cases";

type ImageCandidate = {
  id: string;
  title: string;
  confidence: number;
  risk: WorkstationFinding["risk"];
  x: number;
  y: number;
  horizontal: string;
  vertical: string;
};

type SurfaceSample = {
  width: number;
  height: number;
  pixels: Uint8ClampedArray;
};

const defaultScene: Image3dScene = {
  centerX: 0.5,
  centerY: 0.5,
  areaRatio: 0,
  aspectRatio: 1,
  circularity: 0,
  solidity: 0,
  lesionDepth: 0,
  wallCurvature: 0.38,
  bendX: 0,
  bendY: 0,
  warmth: 0.04,
  brightness: 0.5,
};

function percent(value: string | undefined): number {
  return Math.max(0, Math.min(100, Number.parseFloat(value || "") || 0));
}

function candidatesFrom(findings: WorkstationFinding[]): ImageCandidate[] {
  return findings.flatMap((finding) => {
    if (!finding.box || /残渣|泡沫|遮挡|清洁/i.test(finding.title)) return [];
    const left = percent(finding.box.left);
    const top = percent(finding.box.top);
    const width = percent(finding.box.width);
    const height = percent(finding.box.height);
    const x = Math.min(100, left + width / 2);
    const y = Math.min(100, top + height / 2);
    return [{
      id: finding.id,
      title: finding.title,
      confidence: finding.confidence,
      risk: finding.risk,
      x,
      y,
      horizontal: x < 35 ? "左侧" : x > 65 ? "右侧" : "中央",
      vertical: y < 35 ? "近端" : y > 65 ? "远端" : "中段",
    }];
  }).slice(0, 6);
}

function loadImage(source: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("图像纹理读取失败"));
    image.src = source;
  });
}

async function loadSurfaceSample(source: string): Promise<SurfaceSample> {
  const image = await loadImage(source);
  const sourceCanvas = document.createElement("canvas");
  sourceCanvas.width = 256;
  sourceCanvas.height = 256;
  const sourceContext = sourceCanvas.getContext("2d");
  if (!sourceContext) throw new Error("无法读取专家掩膜");
  sourceContext.drawImage(image, 0, 0, sourceCanvas.width, sourceCanvas.height);
  const canvas = document.createElement("canvas");
  canvas.width = 256;
  canvas.height = 256;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) throw new Error("无法读取专家掩膜");
  context.filter = "blur(5px)";
  context.drawImage(sourceCanvas, 0, 0);
  return {
    width: canvas.width,
    height: canvas.height,
    pixels: context.getImageData(0, 0, canvas.width, canvas.height).data,
  };
}

function maskValue(mask: SurfaceSample | null, u: number, v: number): number {
  if (!mask) return 0;
  const x = Math.max(0, Math.min(mask.width - 1, Math.round(u * (mask.width - 1))));
  const y = Math.max(0, Math.min(mask.height - 1, Math.round((1 - v) * (mask.height - 1))));
  const raw = mask.pixels[(y * mask.width + x) * 4] / 255;
  return raw * raw * (3 - 2 * raw);
}

function surfacePosition(
  u: number,
  v: number,
  aspect: number,
  scene: Image3dScene,
  mask: SurfaceSample | null,
) {
  const normalizedX = (u - 0.5) * 2;
  const normalizedY = (v - 0.5) * 2;
  const wallHeight = 3.55;
  const wallWidth = wallHeight * Math.max(1.15, Math.min(1.82, aspect));
  const radial = normalizedX * normalizedX * 0.58 + normalizedY * normalizedY * 0.78;
  const baseDepth = -3.25
    + radial * scene.wallCurvature
    + normalizedX * scene.bendX
    + normalizedY * scene.bendY;
  const lesion = Math.pow(maskValue(mask, u, v), 1.35) * scene.lesionDepth;
  return new THREE.Vector3(
    normalizedX * wallWidth * 0.5,
    normalizedY * wallHeight * 0.5,
    baseDepth + lesion,
  );
}

function createReliefGeometry(
  aspect: number,
  scene: Image3dScene,
  mask: SurfaceSample | null,
) {
  const widthSegments = 144;
  const heightSegments = 112;
  const positions: number[] = [];
  const uvs: number[] = [];
  const indices: number[] = [];
  for (let row = 0; row <= heightSegments; row += 1) {
    const v = row / heightSegments;
    for (let column = 0; column <= widthSegments; column += 1) {
      const u = column / widthSegments;
      const point = surfacePosition(u, v, aspect, scene, mask);
      positions.push(point.x, point.y, point.z);
      uvs.push(u, v);
    }
  }
  const stride = widthSegments + 1;
  for (let row = 0; row < heightSegments; row += 1) {
    for (let column = 0; column < widthSegments; column += 1) {
      const a = row * stride + column;
      const b = a + stride;
      indices.push(a, b, a + 1, b, b + 1, a + 1);
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  return geometry;
}

function SingleImageReliefScene({
  source,
  maskSource,
  sceneParameters,
  candidates,
}: {
  source: string;
  maskSource: string | null;
  sceneParameters: Image3dScene;
  candidates: ImageCandidate[];
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const pointerRef = useRef<{ x: number; y: number } | null>(null);
  const viewRef = useRef({ yaw: 0, pitch: 0, zoom: 1 });
  const renderRef = useRef<(() => void) | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const host = hostRef.current;
    if (!host || !source) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "high-performance" });
    } catch {
      setError("当前图形环境无法显示单图三维曲面，请切换到原图定位。");
      return;
    }
    let active = true;
    let reliefGeometry: THREE.BufferGeometry | null = null;
    let reliefMaterial: THREE.MeshStandardMaterial | null = null;
    let texture: THREE.Texture | null = null;
    const markerResources: Array<{ geometry: THREE.BufferGeometry; material: THREE.Material }> = [];
    setError("");
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x05070a);
    scene.fog = new THREE.FogExp2(0x07080a, 0.035);
    const camera = new THREE.PerspectiveCamera(50, 1, 0.03, 30);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.02;
    host.replaceChildren(renderer.domElement);
    const surfaceGroup = new THREE.Group();
    scene.add(surfaceGroup);
    scene.add(new THREE.HemisphereLight(0xffeee8, 0x170706, 1.3));
    const cameraLight = new THREE.PointLight(0xfff5ef, 4.3, 8.5, 1.8);
    camera.add(cameraLight);
    scene.add(camera);
    const reliefLight = new THREE.DirectionalLight(0xffc7b5, 1.35);
    reliefLight.position.set(-2.4, 2.1, 1.6);
    scene.add(reliefLight);

    void Promise.all([
      loadImage(source),
      maskSource ? loadSurfaceSample(maskSource) : Promise.resolve(null),
    ]).then(([image, mask]) => {
      if (!active) return;
      const aspect = image.naturalWidth / Math.max(1, image.naturalHeight);
      texture = new THREE.Texture(image);
      texture.colorSpace = THREE.SRGBColorSpace;
      texture.wrapS = THREE.ClampToEdgeWrapping;
      texture.wrapT = THREE.ClampToEdgeWrapping;
      texture.anisotropy = Math.min(8, renderer.capabilities.getMaxAnisotropy());
      texture.needsUpdate = true;
      reliefGeometry = createReliefGeometry(aspect, sceneParameters, mask);
      reliefMaterial = new THREE.MeshStandardMaterial({
        map: texture,
        side: THREE.DoubleSide,
        roughness: 0.7,
        metalness: 0,
      });
      surfaceGroup.add(new THREE.Mesh(reliefGeometry, reliefMaterial));
      candidates.forEach((candidate) => {
        const u = candidate.x / 100;
        const v = 1 - candidate.y / 100;
        const point = surfacePosition(u, v, aspect, sceneParameters, mask);
        const geometry = new THREE.TorusGeometry(0.11, 0.016, 10, 40);
        const material = new THREE.MeshBasicMaterial({
          color: candidate.risk === "高优先" ? 0xef4444 : 0xf59e0b,
          depthTest: false,
        });
        const marker = new THREE.Mesh(geometry, material);
        marker.position.copy(point);
        marker.position.z += 0.055;
        surfaceGroup.add(marker);
        markerResources.push({ geometry, material });
      });
      renderRef.current?.();
    }).catch(() => {
      if (active) setError("当前图像或对应专家掩膜读取失败，请切换到原图定位。");
    });

    const render = () => {
      const view = viewRef.current;
      surfaceGroup.rotation.y = view.yaw;
      surfaceGroup.rotation.x = view.pitch;
      camera.position.set(0, 0, 2.25 + (1 - view.zoom) * 1.8);
      camera.lookAt(0, 0, -2.8);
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
    const onDown = (event: PointerEvent) => {
      pointerRef.current = { x: event.clientX, y: event.clientY };
      renderer.domElement.setPointerCapture?.(event.pointerId);
    };
    const onMove = (event: PointerEvent) => {
      const previous = pointerRef.current;
      if (!previous) return;
      viewRef.current.yaw = Math.max(-0.62, Math.min(0.62, viewRef.current.yaw + (event.clientX - previous.x) * 0.006));
      viewRef.current.pitch = Math.max(-0.48, Math.min(0.48, viewRef.current.pitch + (event.clientY - previous.y) * 0.005));
      pointerRef.current = { x: event.clientX, y: event.clientY };
      render();
    };
    const onUp = () => { pointerRef.current = null; };
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      viewRef.current.zoom = Math.max(0.78, Math.min(1.3, viewRef.current.zoom - event.deltaY * 0.0008));
      render();
    };
    renderer.domElement.addEventListener("pointerdown", onDown);
    renderer.domElement.addEventListener("pointermove", onMove);
    renderer.domElement.addEventListener("pointerup", onUp);
    renderer.domElement.addEventListener("pointercancel", onUp);
    renderer.domElement.addEventListener("wheel", onWheel, { passive: false });
    resize();
    return () => {
      active = false;
      observer.disconnect();
      renderRef.current = null;
      renderer.domElement.removeEventListener("pointerdown", onDown);
      renderer.domElement.removeEventListener("pointermove", onMove);
      renderer.domElement.removeEventListener("pointerup", onUp);
      renderer.domElement.removeEventListener("pointercancel", onUp);
      renderer.domElement.removeEventListener("wheel", onWheel);
      texture?.dispose();
      reliefGeometry?.dispose();
      reliefMaterial?.dispose();
      markerResources.forEach(({ geometry, material }) => {
        geometry.dispose();
        material.dispose();
      });
      renderer.dispose();
      host.replaceChildren();
    };
  }, [candidates, maskSource, sceneParameters, source]);

  return (
    <div className="relative h-full min-h-[420px] overflow-hidden bg-[#05070A]">
      <div ref={hostRef} className="h-full min-h-[420px] w-full touch-none" />
      {error
        ? <div role="alert" className="absolute inset-0 flex items-center justify-center bg-panel/95 p-8 text-center text-sm leading-6 text-review">{error}</div>
        : <div className="pointer-events-none absolute left-4 top-4 rounded-workstation border border-ai/35 bg-panel-float/95 px-3 py-2 text-xs text-ai">拖动观察曲面起伏 · 滚轮缩放 · 原图仅投射一次</div>}
    </div>
  );
}

function DemoCaseDetails({ demoCase }: { demoCase: Image3dDemoCase }) {
  const scene = demoCase.scene;
  return (
    <section className="mt-3 rounded-workstation border border-ai/30 bg-ai/5 p-3 text-xs leading-5 text-muted">
      <div className="flex items-center justify-between gap-2">
        <p className="font-medium text-ink">{demoCase.title}</p>
        <span className="rounded-workstation border border-ai/30 px-2 py-0.5 text-[10px] text-ai">专家掩膜匹配</span>
      </div>
      <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2">
        <p><span className="text-subtle">病灶面积占比</span><strong className="block text-ink">{(scene.areaRatio * 100).toFixed(1)}%</strong></p>
        <p><span className="text-subtle">轮廓圆整度</span><strong className="block text-ink">{Math.round(scene.circularity * 100)}%</strong></p>
        <p><span className="text-subtle">相对位置</span><strong className="block text-ink">{scene.centerX < 0.4 ? "左侧" : scene.centerX > 0.6 ? "右侧" : "中央"} · {scene.centerY < 0.4 ? "上段" : scene.centerY > 0.6 ? "下段" : "中段"}</strong></p>
        <p><span className="text-subtle">场景曲率</span><strong className="block text-ink">{Math.round(scene.wallCurvature * 100)}</strong></p>
      </div>
      <p className="mt-3 border-t border-ai/20 pt-2 text-[11px] text-subtle">{demoCase.sourceDataset} · {demoCase.sourceLicense}</p>
    </section>
  );
}

export function ImageDepthPreviewDialog({
  open,
  image,
  sourcePath,
  imageLabel,
  findings = [],
  onClose,
}: {
  open: boolean;
  image: string;
  sourcePath?: string;
  imageLabel: string;
  findings?: WorkstationFinding[];
  onClose: () => void;
}) {
  const [renderSource, setRenderSource] = useState("");
  const [readError, setReadError] = useState("");
  const [view, setView] = useState<"relief" | "image">("relief");
  const [showMarkers, setShowMarkers] = useState(true);
  const candidates = useMemo(() => candidatesFrom(findings), [findings]);
  const demoCase = useMemo(
    () => resolveImage3dDemoCase(sourcePath, imageLabel),
    [imageLabel, sourcePath],
  );
  const sceneParameters = demoCase?.scene || defaultScene;

  useEffect(() => {
    setReadError("");
    if (!open) {
      setRenderSource("");
      return;
    }
    if (!sourcePath || !isTauriDesktop()) {
      setRenderSource(image);
      return;
    }
    let active = true;
    let objectUrl = "";
    setRenderSource("");
    void localImageObjectUrl(sourcePath).then((url) => {
      objectUrl = url;
      if (active) setRenderSource(url);
    }).catch(() => {
      if (active) setReadError("无法读取当前本地图片像素，请重新导入 JPG、PNG 或可预览的内镜影像。");
    });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [image, open, sourcePath]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, open]);

  if (!open) return null;
  return (
    <div className="dialog-backdrop fixed inset-0 z-40 flex items-center justify-center p-4">
      <section role="dialog" aria-modal="true" aria-label="单图 AI 内腔三维示意" className="result-reveal flex max-h-[calc(100vh-32px)] w-full max-w-[1320px] flex-col overflow-hidden rounded-workstation border border-line-strong bg-panel">
        <header className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
          <div className="min-w-0">
            <h2 className="flex items-center gap-2 text-base font-semibold text-ink"><Box size={17} className="text-ai" />单图 AI 腔壁曲面示意</h2>
            <p className="mt-1 truncate text-xs text-muted">{imageLabel} · 原图纹理、相对曲率与候选位置的可旋转展示</p>
          </div>
          <Button size="icon" variant="ghost" title="关闭单图内腔三维示意" aria-label="关闭单图内腔三维示意" onClick={onClose}><X size={17} /></Button>
        </header>
        <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_350px] max-lg:grid-cols-1">
          <div className="min-h-[420px] bg-viewer">
            {readError
              ? <div role="alert" className="flex h-full min-h-[420px] items-center justify-center px-8 text-center text-sm leading-6 text-review">{readError}</div>
              : !renderSource
                ? <div role="status" className="flex h-full min-h-[420px] items-center justify-center text-sm text-muted">正在读取本地影像…</div>
                : view === "relief"
                  ? <SingleImageReliefScene source={renderSource} maskSource={demoCase?.maskUrl || null} sceneParameters={sceneParameters} candidates={candidates} />
                  : <div className="relative flex h-full min-h-[420px] items-center justify-center overflow-hidden p-5">
                    <div className="relative inline-block max-h-[calc(100vh-220px)] max-w-full">
                      <img src={renderSource} alt="当前内镜原图" className="block max-h-[calc(100vh-220px)] max-w-full object-contain" draggable={false} />
                      {showMarkers
                        ? <div className="pointer-events-none absolute inset-0">{candidates.map((candidate, index) => <span key={candidate.id} className={`absolute -translate-x-1/2 -translate-y-1/2 rounded-full border-2 px-2 py-1 text-xs font-semibold ${candidate.risk === "高优先" ? "border-critical bg-critical text-white" : "border-review bg-review text-black"}`} style={{ left: `${candidate.x}%`, top: `${candidate.y}%` }}>P{index + 1}</span>)}</div>
                        : null}
                    </div>
                  </div>}
          </div>
          <aside className="min-h-0 overflow-y-auto border-l border-line bg-panel-muted p-4 max-lg:border-l-0 max-lg:border-t">
            <div className="grid grid-cols-2 gap-2">
              <Button size="compact" variant={view === "relief" ? "default" : "quiet"} disabled={!renderSource} onClick={() => setView("relief")}><ScanLine size={14} />内腔示意</Button>
              <Button size="compact" variant={view === "image" ? "default" : "quiet"} disabled={!renderSource} onClick={() => setView("image")}><ImageIcon size={14} />原图定位</Button>
            </div>
            {demoCase
              ? <DemoCaseDetails demoCase={demoCase} />
              : <section className="mt-3 rounded-workstation border border-review/30 bg-review/5 p-3 text-xs leading-5 text-muted">
                <p className="font-medium text-ink">通用单图曲面</p>
                <p className="mt-1">当前图片没有匹配到专家分割掩膜，仅显示原图纹理化弯曲腔壁与 AI 候选位置，不生成病灶隆起或假定深度。</p>
              </section>}
            <section className="mt-3 rounded-workstation border border-line bg-panel p-3">
              <p className="text-sm font-medium text-ink">AI 候选映射</p>
              {candidates.length
                ? <div className="mt-3 space-y-2">{candidates.map((candidate, index) => <div key={candidate.id} className="flex items-center justify-between gap-2 border-l-2 border-ai pl-2 text-xs"><div className="min-w-0"><p className="truncate text-ink">P{index + 1} · {candidate.title}</p><p className="mt-0.5 text-subtle">相对位置：{candidate.vertical}{candidate.horizontal}</p></div><span className="shrink-0 text-ai">{candidate.confidence}%</span></div>)}</div>
                : <p className="mt-2 text-xs leading-5 text-muted">当前没有可映射的 AI 疑似病灶框。</p>}
            </section>
            <Button className="mt-3 w-full" variant="quiet" disabled={!renderSource || view !== "image"} onClick={() => setShowMarkers((value) => !value)}><MapPin size={15} />{showMarkers ? "隐藏原图标记" : "显示原图标记"}</Button>
            <Button className="mt-2 w-full" variant="quiet" disabled={view !== "relief"} onClick={() => { setView("image"); window.setTimeout(() => setView("relief"), 0); }}><RotateCcw size={15} />恢复默认三维视角</Button>
            <p className="mt-4 border-t border-line pt-4 text-xs leading-5 text-review">单张图像缺少真实深度、镜头位姿和毫米标尺。本视图是纹理与专家掩膜驱动的相对曲面示意，不是患者真实三维重建，不用于尺寸测量、病灶深度或手术定位。连续视频通过质量检查与设备标定后，才可进入可追溯相对空间建图流程。AI结果仅供医生复核参考，不作为独立诊断结论。</p>
          </aside>
        </div>
      </section>
    </div>
  );
}
