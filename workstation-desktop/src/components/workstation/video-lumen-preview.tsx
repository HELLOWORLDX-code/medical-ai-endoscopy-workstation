import { useEffect, useMemo, useRef, useState } from "react";
import { Eye, Orbit, RotateCcw } from "lucide-react";
import * as THREE from "three";

import type { VideoInspection } from "../../lib/local-api";
import { Button } from "../ui/button";
import {
  anatomyTemplateLabel,
  anatomyTemplateLesionCount,
  anatomyTemplateOptions,
  resolveAnatomyTemplate,
  type AnatomyTemplateId,
} from "./anatomy-template";

type ViewMode = "inside" | "outside";
type ViewState = {
  yaw: number;
  pitch: number;
  progress: number;
  orbitYaw: number;
  orbitPitch: number;
  orbitRadius: number;
};

const initialView: ViewState = {
  yaw: 0,
  pitch: 0,
  progress: 0.04,
  orbitYaw: 0.62,
  orbitPitch: -0.18,
  orbitRadius: 7.8,
};

function keyframeSource(base64: string) {
  return `data:image/jpeg;base64,${base64}`;
}

function loadImage(source: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("关键帧纹理读取失败"));
    image.src = source;
  });
}

type VideoSurfaceTextures = {
  atlas: THREE.CanvasTexture;
  portal: THREE.CanvasTexture;
};

function imagePixels(image: HTMLImageElement) {
  const canvas = document.createElement("canvas");
  canvas.width = image.naturalWidth || image.width;
  canvas.height = image.naturalHeight || image.height;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) return null;
  context.drawImage(image, 0, 0);
  return {
    width: canvas.width,
    height: canvas.height,
    pixels: context.getImageData(0, 0, canvas.width, canvas.height).data,
  };
}

function portalImageIndex(template: AnatomyTemplateId, imageCount: number) {
  const preferred: Partial<Record<AnatomyTemplateId, number>> = {
    cecum: 1,
    pylorus: 0,
    retroflex_stomach: 1,
    z_line: 1,
    polyp_single: imageCount - 1,
    polyp_double: Math.floor(imageCount * 0.55),
    polyp_four: 0,
  };
  return Math.max(0, Math.min(imageCount - 1, preferred[template] ?? Math.floor(imageCount / 2)));
}

function createPortalTexture(image: HTMLImageElement) {
  const canvas = document.createElement("canvas");
  canvas.width = 1024;
  canvas.height = 1024;
  const context = canvas.getContext("2d");
  if (!context) return null;
  const sourceSize = Math.min(image.width, image.height) * 0.92;
  const sourceX = Math.max(0, (image.width - sourceSize) / 2);
  const sourceY = Math.max(0, (image.height - sourceSize) / 2);
  context.save();
  context.beginPath();
  context.arc(512, 512, 506, 0, Math.PI * 2);
  context.clip();
  context.drawImage(image, sourceX, sourceY, sourceSize, sourceSize, 0, 0, 1024, 1024);
  const vignette = context.createRadialGradient(512, 512, 300, 512, 512, 512);
  vignette.addColorStop(0, "rgba(0,0,0,0)");
  vignette.addColorStop(0.84, "rgba(0,0,0,0.03)");
  vignette.addColorStop(1, "rgba(0,0,0,0.55)");
  context.fillStyle = vignette;
  context.fillRect(0, 0, 1024, 1024);
  context.restore();
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.wrapS = THREE.ClampToEdgeWrapping;
  texture.wrapT = THREE.ClampToEdgeWrapping;
  texture.needsUpdate = true;
  return texture;
}

async function createVideoSurfaceTextures(video: VideoInspection, template: AnatomyTemplateId): Promise<VideoSurfaceTextures | null> {
  const candidates = [
    ...video.keyframes.filter((frame) => frame.quality.state === "usable"),
    ...video.keyframes.filter((frame) => frame.quality.state !== "usable"),
  ].slice(0, 6);
  if (!candidates.length) return null;
  const images = await Promise.all(candidates.map((frame) => loadImage(keyframeSource(frame.thumbnail_jpeg_base64))));
  const sources = images.map(imagePixels).filter((source): source is NonNullable<ReturnType<typeof imagePixels>> => Boolean(source));
  if (!sources.length) return null;
  const canvas = document.createElement("canvas");
  canvas.width = 768;
  canvas.height = 1536;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) return null;
  const output = context.createImageData(canvas.width, canvas.height);
  const cosine = new Float32Array(canvas.width);
  const sine = new Float32Array(canvas.width);
  for (let x = 0; x < canvas.width; x += 1) {
    const angle = (x / canvas.width) * Math.PI * 2 - Math.PI / 2;
    cosine[x] = Math.cos(angle);
    sine[x] = Math.sin(angle);
  }
  for (let y = 0; y < canvas.height; y += 1) {
    const sequence = (y / canvas.height) * sources.length;
    const source = sources[Math.min(sources.length - 1, Math.floor(sequence))];
    const localProgress = sequence - Math.floor(sequence);
    const radius = Math.min(source.width, source.height) * (0.17 + localProgress * 0.27);
    const centerX = source.width * 0.5;
    const centerY = source.height * 0.5;
    for (let x = 0; x < canvas.width; x += 1) {
      const sourceX = Math.max(0, Math.min(source.width - 1, Math.round(centerX + cosine[x] * radius)));
      const sourceY = Math.max(0, Math.min(source.height - 1, Math.round(centerY + sine[x] * radius)));
      const sourceOffset = (sourceY * source.width + sourceX) * 4;
      const outputOffset = (y * canvas.width + x) * 4;
      output.data[outputOffset] = source.pixels[sourceOffset];
      output.data[outputOffset + 1] = source.pixels[sourceOffset + 1];
      output.data[outputOffset + 2] = source.pixels[sourceOffset + 2];
      output.data[outputOffset + 3] = 255;
    }
  }
  context.putImageData(output, 0, 0);
  const atlas = new THREE.CanvasTexture(canvas);
  atlas.colorSpace = THREE.SRGBColorSpace;
  atlas.wrapS = THREE.RepeatWrapping;
  atlas.wrapT = THREE.ClampToEdgeWrapping;
  atlas.repeat.set(1, 1);
  atlas.anisotropy = 4;
  atlas.needsUpdate = true;
  const portal = createPortalTexture(images[portalImageIndex(template, images.length)]);
  if (!portal) {
    atlas.dispose();
    return null;
  }
  return { atlas, portal };
}

function centerAt(t: number, template: AnatomyTemplateId) {
  const clamped = Math.max(0, Math.min(1, t));
  if (template === "esophagus" || template === "z_line") {
    return new THREE.Vector3(
      Math.sin(clamped * Math.PI * 1.6) * 0.12,
      Math.sin(clamped * Math.PI * 1.1) * 0.08,
      4.5 - clamped * 10.8,
    );
  }
  if (template === "stomach" || template === "pylorus" || template === "retroflex_stomach") {
    return new THREE.Vector3(
      Math.sin(clamped * Math.PI) * 1.05 - clamped * 0.42,
      Math.sin(clamped * Math.PI * 1.25 + 0.2) * 0.42,
      4.3 - clamped * 9.2,
    );
  }
  if (template === "rectum") {
    return new THREE.Vector3(
      Math.sin(clamped * Math.PI * 1.2) * 0.18,
      Math.sin(clamped * Math.PI * 1.8) * 0.11,
      4.3 - clamped * 10.2,
    );
  }
  if (template === "cecum") {
    return new THREE.Vector3(
      Math.sin(clamped * Math.PI * 1.25) * 0.48,
      Math.sin(clamped * Math.PI * 1.7 + 0.3) * 0.28,
      4.1 - clamped * 9.6,
    );
  }
  if (template === "colon" || template.startsWith("polyp_")) {
    return new THREE.Vector3(
      Math.sin(clamped * Math.PI * 2.15) * 0.58 + Math.sin(clamped * Math.PI * 4.1) * 0.12,
      Math.sin(clamped * Math.PI * 1.4 + 0.25) * 0.34,
      4.2 - clamped * 10.4,
    );
  }
  return new THREE.Vector3(
    Math.sin(clamped * Math.PI * 1.4) * 0.34 + Math.sin(clamped * Math.PI * 3.1) * 0.08,
    Math.sin(clamped * Math.PI * 1.1 + 0.35) * 0.23,
    4.2 - clamped * 10.4,
  );
}

function radiusAt(t: number, angle: number, template: AnatomyTemplateId) {
  if (template === "esophagus" || template === "z_line") {
    const longitudinalFold = 0.045 * Math.cos(angle * 6);
    const distalOpening = template === "z_line" ? 0.22 * Math.exp(-((t - 0.72) ** 2) / 0.018) : 0;
    return { x: 0.82 + longitudinalFold + distalOpening, y: 0.72 + longitudinalFold * 0.6 + distalOpening * 0.7 };
  }
  if (template === "stomach" || template === "retroflex_stomach") {
    const chamber = 0.92 + 0.85 * Math.sin(Math.PI * Math.min(1, t * 1.12));
    const rugae = 0.07 * Math.sin(t * Math.PI * 18) * (0.35 + Math.sin(angle) ** 2);
    return { x: chamber + rugae, y: chamber * (0.78 + 0.12 * Math.sin(t * Math.PI)) + rugae };
  }
  if (template === "pylorus") {
    const chamber = 1.22 + 0.42 * Math.sin(t * Math.PI);
    const outlet = 1 - 0.42 * Math.exp(-((t - 0.74) ** 2) / 0.012);
    const rugae = 0.055 * Math.sin(t * Math.PI * 16);
    return { x: chamber * outlet + rugae, y: chamber * 0.82 * outlet + rugae };
  }
  if (template === "cecum") {
    const pouch = 1.25 + 0.36 * Math.exp(-((t - 0.2) ** 2) / 0.04);
    const fold = 0.07 * Math.cos(angle * 3 + t * Math.PI * 5);
    return { x: pouch + fold, y: pouch * 0.9 + fold };
  }
  if (template === "rectum") {
    const distalWidening = 0.96 + 0.3 * Math.sin(t * Math.PI);
    return { x: distalWidening, y: distalWidening * 0.88 };
  }
  if (template === "colon" || template.startsWith("polyp_")) {
    const haustra = 0.1 * Math.sin(t * Math.PI * 13);
    const triangularFold = 0.055 * Math.cos(angle * 3 + t * Math.PI * 4);
    return { x: 1.2 + haustra + triangularFold, y: 1.08 + haustra * 0.8 + triangularFold };
  }
  const fold = 0.055 * Math.sin(t * Math.PI * 14) + 0.025 * Math.sin(t * Math.PI * 31);
  return {
    x: (1.22 - t * 0.12 + fold) * (1 + 0.045 * Math.sin(angle * 2 + t * Math.PI * 3)),
    y: (1.22 - t * 0.12 + fold) * (0.94 + 0.035 * Math.cos(t * Math.PI * 5)),
  };
}

function createPolypGeometry(size: number, villous = false) {
  const geometry = new THREE.SphereGeometry(size, 32, 24);
  const positions = geometry.getAttribute("position") as THREE.BufferAttribute;
  for (let index = 0; index < positions.count; index += 1) {
    const x = positions.getX(index);
    const y = positions.getY(index);
    const z = positions.getZ(index);
    const modulation = 1 + (villous ? 0.16 : 0.055) * Math.sin(x * 23 + y * 17) * Math.cos(z * 19);
    positions.setXYZ(index, x * modulation, y * modulation, z * modulation);
  }
  positions.needsUpdate = true;
  geometry.computeVertexNormals();
  return geometry;
}

function createPolypGroup(template: AnatomyTemplateId) {
  const count = anatomyTemplateLesionCount(template);
  const group = new THREE.Group();
  const placements = [
    { t: 0.2, angle: 0.12, size: 0.28, scale: new THREE.Vector3(1.0, 0.82, 1.15) },
    { t: 0.38, angle: 2.15, size: 0.22, scale: new THREE.Vector3(0.9, 1.12, 0.92) },
    { t: 0.55, angle: 4.3, size: 0.19, scale: new THREE.Vector3(1.16, 0.88, 0.86) },
    { t: 0.7, angle: 5.45, size: 0.24, scale: new THREE.Vector3(0.92, 1.08, 1.0) },
  ];
  for (const [placementIndex, placement] of placements.slice(0, count).entries()) {
    const center = centerAt(placement.t, template);
    const radius = radiusAt(placement.t, placement.angle, template);
    const surfaceRadius = Math.min(radius.x, radius.y) * 0.84;
    const villous = template === "polyp_single";
    const geometry = createPolypGeometry(placement.size, villous);
    const material = new THREE.MeshStandardMaterial({
      color: villous ? 0xd58a7c : 0xc87368,
      roughness: villous ? 0.82 : 0.7,
      metalness: 0,
    });
    const mesh = new THREE.Mesh(geometry, material);
    mesh.position.set(
      center.x + Math.cos(placement.angle) * surfaceRadius,
      center.y + Math.sin(placement.angle) * surfaceRadius,
      center.z,
    );
    mesh.scale.copy(placement.scale);
    group.add(mesh);
    if (villous && placementIndex === 0) {
      const radial = new THREE.Vector3(Math.cos(placement.angle), Math.sin(placement.angle), 0);
      const tangent = new THREE.Vector3(-Math.sin(placement.angle), Math.cos(placement.angle), 0);
      const inward = radial.clone().multiplyScalar(-1);
      const lobes = [
        [-0.15, -0.02, 0.11], [0.14, 0.01, 0.1], [-0.04, 0.13, 0.12],
        [0.05, -0.13, 0.1], [-0.11, 0.09, 0.085], [0.12, 0.12, 0.085],
      ];
      for (const [tangentOffset, zOffset, lobeSize] of lobes) {
        const lobe = new THREE.Mesh(createPolypGeometry(lobeSize, true), material.clone());
        lobe.position.copy(mesh.position)
          .add(tangent.clone().multiplyScalar(tangentOffset))
          .add(inward.clone().multiplyScalar(placement.size * 0.48))
          .add(new THREE.Vector3(0, 0, zOffset));
        lobe.scale.set(1, 0.82, 1.08);
        group.add(lobe);
      }
    }
  }
  return group;
}

function createLumenGeometry(template: AnatomyTemplateId) {
  const radialSegments = 96;
  const lengthSegments = 132;
  const positions: number[] = [];
  const normals: number[] = [];
  const uvs: number[] = [];
  const indices: number[] = [];
  for (let ring = 0; ring <= lengthSegments; ring += 1) {
    const t = ring / lengthSegments;
    const center = centerAt(t, template);
    for (let segment = 0; segment <= radialSegments; segment += 1) {
      const u = segment / radialSegments;
      const angle = u * Math.PI * 2;
      const radius = radiusAt(t, angle, template);
      positions.push(
        center.x + Math.cos(angle) * radius.x,
        center.y + Math.sin(angle) * radius.y,
        center.z,
      );
      normals.push(Math.cos(angle), Math.sin(angle), 0);
      uvs.push(u, t);
    }
  }
  const stride = radialSegments + 1;
  for (let ring = 0; ring < lengthSegments; ring += 1) {
    for (let segment = 0; segment < radialSegments; segment += 1) {
      const a = ring * stride + segment;
      const b = a + stride;
      indices.push(a, b, a + 1, b, b + 1, a + 1);
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute("normal", new THREE.Float32BufferAttribute(normals, 3));
  geometry.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
  geometry.setIndex(indices);
  return geometry;
}

export function VideoLumenPreview({ video }: { video: VideoInspection }) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const pointerRef = useRef<{ x: number; y: number } | null>(null);
  const viewRef = useRef<ViewState>({ ...initialView });
  const renderRef = useRef<(() => void) | null>(null);
  const [mode, setMode] = useState<ViewMode>("inside");
  const [error, setError] = useState("");
  const automaticTemplate = useMemo(() => resolveAnatomyTemplate(video.file_name), [video.file_name]);
  const [templateOverride, setTemplateOverride] = useState<AnatomyTemplateId | "auto">("auto");
  const activeTemplate = templateOverride === "auto" ? automaticTemplate.id : templateOverride;
  const activeTemplateLabel = anatomyTemplateLabel(activeTemplate);
  const activeLesionCount = anatomyTemplateLesionCount(activeTemplate);

  useEffect(() => setTemplateOverride("auto"), [video.video_session_id]);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "high-performance" });
    } catch {
      setError("当前图形环境无法显示视频内腔空间预览。");
      return;
    }
    let active = true;
    let surfaceTextures: VideoSurfaceTextures | null = null;
    let portalGeometry: THREE.CircleGeometry | null = null;
    let portalMaterial: THREE.MeshBasicMaterial | null = null;
    setError("");
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x06080b);
    scene.fog = new THREE.FogExp2(0x090809, 0.045);
    const camera = new THREE.PerspectiveCamera(mode === "inside" ? 72 : 48, 1, 0.025, 60);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x06080b, 1);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    host.replaceChildren(renderer.domElement);

    const geometry = createLumenGeometry(activeTemplate);
    const material = new THREE.MeshStandardMaterial({
      color: 0xa85b4b,
      side: THREE.DoubleSide,
      roughness: 0.7,
      metalness: 0,
    });
    const lumen = new THREE.Mesh(geometry, material);
    scene.add(lumen);
    const polyps = createPolypGroup(activeTemplate);
    scene.add(polyps);
    scene.add(new THREE.HemisphereLight(0xffe8e2, 0x1f0806, mode === "inside" ? 1.05 : 1.2));
    const cameraLight = new THREE.PointLight(0xfff1e8, 4.6, 7.5, 1.7);
    camera.add(cameraLight);
    scene.add(camera);
    void createVideoSurfaceTextures(video, activeTemplate).then((textures) => {
      if (!active || !textures) {
        textures?.atlas.dispose();
        textures?.portal.dispose();
        return;
      }
      surfaceTextures = textures;
      material.map = textures.atlas;
      material.color.setHex(0xffffff);
      material.needsUpdate = true;
      const portalT = 0.94;
      const portalCenter = centerAt(portalT, activeTemplate);
      const portalRadius = radiusAt(portalT, 0, activeTemplate);
      portalGeometry = new THREE.CircleGeometry(1, 96);
      portalMaterial = new THREE.MeshBasicMaterial({
        map: textures.portal,
        side: THREE.DoubleSide,
        toneMapped: false,
      });
      const portal = new THREE.Mesh(portalGeometry, portalMaterial);
      portal.position.copy(portalCenter);
      portal.scale.set(portalRadius.x * 0.94, portalRadius.y * 0.94, 1);
      scene.add(portal);
      renderRef.current?.();
    }).catch(() => {
      if (active) setError("关键帧纹理未能载入，当前显示基础内腔轮廓。");
    });

    const render = () => {
      const view = viewRef.current;
      if (mode === "inside") {
        const position = centerAt(view.progress, activeTemplate);
        const forward = centerAt(Math.min(0.98, view.progress + 0.12), activeTemplate).sub(position).normalize();
        const right = new THREE.Vector3(1, 0, 0);
        const up = new THREE.Vector3(0, 1, 0);
        camera.position.copy(position);
        camera.lookAt(position.clone()
          .add(forward.multiplyScalar(2.2))
          .add(right.multiplyScalar(Math.sin(view.yaw) * 1.15))
          .add(up.multiplyScalar(Math.sin(view.pitch) * 0.8)));
      } else {
        const target = centerAt(0.48, activeTemplate);
        const horizontal = Math.cos(view.orbitPitch) * view.orbitRadius;
        camera.position.set(
          target.x + Math.cos(view.orbitYaw) * horizontal,
          target.y + Math.sin(view.orbitPitch) * view.orbitRadius,
          target.z + Math.sin(view.orbitYaw) * horizontal,
        );
        camera.lookAt(target);
      }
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
      const dx = event.clientX - previous.x;
      const dy = event.clientY - previous.y;
      if (mode === "inside") {
        viewRef.current.yaw = Math.max(-1.1, Math.min(1.1, viewRef.current.yaw - dx * 0.009));
        viewRef.current.pitch = Math.max(-0.7, Math.min(0.7, viewRef.current.pitch + dy * 0.008));
      } else {
        viewRef.current.orbitYaw += dx * 0.01;
        viewRef.current.orbitPitch = Math.max(-1.15, Math.min(1.15, viewRef.current.orbitPitch + dy * 0.008));
      }
      pointerRef.current = { x: event.clientX, y: event.clientY };
      render();
    };
    const onUp = () => { pointerRef.current = null; };
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      if (mode === "inside") {
        viewRef.current.progress = Math.max(0.02, Math.min(0.78, viewRef.current.progress + (event.deltaY > 0 ? 0.035 : -0.035)));
      } else {
        viewRef.current.orbitRadius = Math.max(4.5, Math.min(13, viewRef.current.orbitRadius * (event.deltaY > 0 ? 1.08 : 0.92)));
      }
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
      surfaceTextures?.atlas.dispose();
      surfaceTextures?.portal.dispose();
      portalGeometry?.dispose();
      portalMaterial?.dispose();
      geometry.dispose();
      material.dispose();
      polyps.traverse((object) => {
        if (!(object instanceof THREE.Mesh)) return;
        object.geometry.dispose();
        const objectMaterial = object.material;
        if (Array.isArray(objectMaterial)) objectMaterial.forEach((item) => item.dispose());
        else objectMaterial.dispose();
      });
      renderer.dispose();
      host.replaceChildren();
    };
  }, [activeTemplate, mode, video]);

  const reset = () => {
    viewRef.current = { ...initialView };
    renderRef.current?.();
  };

  return <div className="relative h-full min-h-[420px] overflow-hidden bg-[#06080B]">
    <div ref={hostRef} className="h-full min-h-[420px] w-full touch-none" />
    <div className="absolute left-4 top-4 flex max-w-[calc(100%-170px)] flex-wrap gap-2">
      <div className="rounded-workstation border border-review/40 bg-panel-float/95 px-3 py-2 text-xs text-review">视频纹理驱动示意 · 非患者真实重建</div>
      <div className="rounded-workstation border border-ai/35 bg-panel-float/95 px-3 py-2 text-xs text-ai">{activeTemplateLabel}</div>
      {activeLesionCount ? <div className="rounded-workstation border border-review/40 bg-panel-float/95 px-3 py-2 text-xs text-review">病灶示意：{activeLesionCount} 处</div> : null}
      <div className="rounded-workstation border border-line bg-panel-float/95 px-3 py-2 text-xs text-muted">{mode === "inside" ? "拖动环视 · 滚轮前进/后退" : "拖动旋转 · 滚轮缩放"}</div>
    </div>
    <div className="absolute right-4 top-16 w-56 rounded-workstation border border-line bg-panel-float/95 p-2.5">
      <label className="block text-[11px] font-medium text-muted">解剖示意模板
        <select
          aria-label="解剖示意模板"
          className="mt-1.5 h-8 w-full rounded-workstation border border-line bg-panel px-2 text-xs text-ink outline-none focus:border-ai"
          value={templateOverride}
          onChange={(event) => setTemplateOverride(event.target.value as AnatomyTemplateId | "auto")}
        >
          <option value="auto">自动匹配（{automaticTemplate.label}）</option>
          {anatomyTemplateOptions.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
        </select>
      </label>
      <p className="mt-2 text-[10px] leading-4 text-subtle">
        {templateOverride === "auto" ? `${automaticTemplate.explanation} 内壁纹理由当前视频关键帧极坐标展开生成。` : `已手动选择${activeTemplateLabel}示意模板；内壁仍使用当前视频纹理。`}
      </p>
      {automaticTemplate.verifiedDemo && templateOverride === "auto" ? <p className="mt-1.5 text-[10px] leading-4 text-ai">官方标签：{automaticTemplate.officialFinding}</p> : null}
      {activeLesionCount ? <p className="mt-1.5 text-[10px] leading-4 text-review">息肉数量和场景来自视频标签；形态参考对应关键帧，位置为展示示意，不是患者空间定位。</p> : null}
    </div>
    <div className="absolute bottom-4 left-4 flex gap-2 rounded-workstation border border-line bg-panel-float/95 p-1.5">
      <Button size="compact" variant={mode === "inside" ? "default" : "quiet"} onClick={() => setMode("inside")}><Eye size={14} />腔内视角</Button>
      <Button size="compact" variant={mode === "outside" ? "default" : "quiet"} onClick={() => setMode("outside")}><Orbit size={14} />外部轮廓</Button>
      <Button size="compact" variant="ghost" title="恢复默认视角" onClick={reset}><RotateCcw size={14} /></Button>
    </div>
    {error ? <div role="alert" className="absolute bottom-4 right-4 max-w-sm rounded-workstation border border-review/40 bg-panel-float/95 px-3 py-2 text-xs leading-5 text-review">{error}</div> : null}
  </div>;
}
