import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const viewer = fs.readFileSync(path.join(root, "src/components/workstation/viewer.tsx"), "utf8");
const app = fs.readFileSync(path.join(root, "src/App.tsx"), "utf8");
const reconstruction = fs.readFileSync(path.join(root, "src/components/workstation/reconstruction-viewer.tsx"), "utf8");
const lumenPreview = fs.readFileSync(path.join(root, "src/components/workstation/video-lumen-preview.tsx"), "utf8");
const imagePreview = fs.readFileSync(path.join(root, "src/components/workstation/image-depth-preview.tsx"), "utf8");
const imageDemoCases = JSON.parse(fs.readFileSync(path.join(root, "src/data/image-3d-demo-cases.json"), "utf8"));
const anatomyTemplate = fs.readFileSync(path.join(root, "src/components/workstation/anatomy-template.ts"), "utf8");
const quality = fs.readFileSync(path.resolve(root, "..", "backend_api/reconstruction_quality.py"), "utf8");
const calibration = fs.readFileSync(path.resolve(root, "..", "backend_api/calibration_service.py"), "utf8");
const reconstructionService = fs.readFileSync(path.resolve(root, "..", "backend_api/reconstruction_service.py"), "utf8");

const checks = [
  ["Toolbar allows image lumen visualization without relabelling it as a spatial map", viewer.includes("singleImageLumenReady") && viewer.includes('"内腔示意"')],
  ["Image toolbar action opens the dedicated image dialog", app.includes('sourceMode === "prototype" || sourceMode === "image" || sourceMode === "history"') && app.includes("visualImage) setImageSpatialOpen(true)")],
  ["Video toolbar action still opens the relative spatial map", app.includes('if (sourceMode === "video") setReconstructionOpen(true)')],
  ["Report describes the single image view as a non-metric illustration", app.includes("它不是真实患者三维结构") && app.includes("不提供毫米测量、体积或手术定位")],
  ["Reports and OCR only open 3D through traceable paired media", app.includes("三维来自配套影像而不是报告文字推测") && app.includes("报告、OCR 和历史文字资料可提供解剖部位文字定位，但不能单独生成三维结构")],
  ["Video entry still states its non-metric boundary", app.includes("不提供毫米测量、病灶体积或诊断结论")],
  ["Frontend receives and displays video quality state", reconstruction.includes("quality: ReconstructionQuality | null") && reconstruction.includes("质量")],
  ["Low or unknown quality video is blocked before reconstruction", reconstruction.includes('quality?.state === "relative_map_candidate" || quality?.state === "relative_map_only"') && app.includes('reconstruction_quality.state === "not_reconstructable"')],
  ["Backend quality gate rejects low clarity, reflection, and unstable matching", quality.includes("清晰") && quality.includes("反光") && quality.includes("连续")],
  ["Uncalibrated video is not presented as a mesh", quality.includes('state = "relative_map_only"')],
  ["Calibration profile matches video resolution", calibration.includes("profile.width != width or profile.height != height")],
  ["Calibrated video uses undistortion and camera parameters", reconstructionService.includes("cv2.undistort") && reconstructionService.includes("camera_calibration")],
  ["Even calibrated video keeps metric scale disabled", reconstructionService.includes('"metric_scale_available": False')],
  ["Relative point cloud retains source frames and pixels", reconstructionService.includes('"source_frame_index": left_index') && reconstructionService.includes('"source_pixel_x"')],
  ["Relative trajectory can return to its source frame", reconstruction.includes("onSeekSourceFrame") && reconstruction.includes("source_timestamp_ms")],
  ["Export forbids metric, mesh, and surgical localization use", reconstruction.includes("not_for_mm_measurement_lesion_volume_or_surgical_localization") && reconstruction.includes("prohibited_uses")],
  ["Video keyframes can drive a visible estimated lumen preview", reconstruction.includes("<VideoLumenPreview video={video}") && lumenPreview.includes("createVideoSurfaceTextures") && lumenPreview.includes("createLumenGeometry")],
  ["Video mucosa uses polar-unwrapped keyframe pixels instead of mirrored strips", lumenPreview.includes("cosine[x] * radius") && lumenPreview.includes("sine[x] * radius") && !lumenPreview.includes("scale(-1, 1)")],
  ["A corresponding real keyframe is retained as the distal lumen view", lumenPreview.includes("createPortalTexture") && lumenPreview.includes("portalImageIndex") && lumenPreview.includes("CircleGeometry")],
  ["Endoscope lighting and color management are explicitly configured", lumenPreview.includes("ACESFilmicToneMapping") && lumenPreview.includes("PointLight") && lumenPreview.includes("SRGBColorSpace")],
  ["Estimated lumen remains available when traceable reconstruction is blocked", reconstruction.includes('workspaceView === "lumen" && videoReady && video') && reconstruction.includes("disabled={!canExport}")],
  ["Estimated lumen defaults to an internal navigable camera", lumenPreview.includes('type ViewMode = "inside" | "outside"') && lumenPreview.includes('const [mode, setMode] = useState<ViewMode>("inside")') && lumenPreview.includes("滚轮前进/后退")],
  ["Estimated lumen is never presented as verified patient geometry", lumenPreview.includes("非患者真实重建") && reconstruction.includes("不代表患者真实解剖尺寸、病灶深度或手术定位")],
  ["Video filename selects a deterministic anatomy illustration template", anatomyTemplate.includes("resolveAnatomyTemplate") && anatomyTemplate.includes('"结肠"') && anatomyTemplate.includes('"直肠"') && anatomyTemplate.includes('"胃镜"') && anatomyTemplate.includes('"食管"')],
  ["Unknown filenames fall back to a generic digestive lumen", anatomyTemplate.includes('id: "generic"') && anatomyTemplate.includes("文件名未包含明确解剖关键词")],
  ["Users can correct the automatically selected template", lumenPreview.includes('value="auto"') && lumenPreview.includes("anatomyTemplateOptions.map") && lumenPreview.includes("已手动选择")],
  ["Anatomy template is clearly separated from patient reconstruction", lumenPreview.includes("视频纹理驱动示意 · 非患者真实重建") && reconstruction.includes("系统按视频文件名匹配")],
  ["Seven reviewed demo videos map by immutable UUID", [
    "44c8c58b-e226-4f10-adf4-b8f91b71c476",
    "b3ae21d4-fcf2-4006-9506-b3d56205947a",
    "16963978-a8e4-4769-a5de-b7585c7323a5",
    "7940116d-cb1c-4f77-8ebc-248f5995d236",
    "d6d48664-0d4f-48a1-a88f-c58e167f5212",
    "d711a386-407f-4200-a355-f14fd3f0af83",
    "ced5f4a7-a68a-4133-be88-2f1f6dd1ea1b",
  ].every((uuid) => anatomyTemplate.includes(uuid))],
  ["Demo templates include one, two, and four polyp illustrations", anatomyTemplate.includes('id: "polyp_single"') && anatomyTemplate.includes('id: "polyp_double"') && anatomyTemplate.includes('id: "polyp_four"') && lumenPreview.includes("createPolypGroup")],
  ["Villous demo uses a lobulated lesion surface instead of a generic sphere", lumenPreview.includes("const villous = template === \"polyp_single\"") && lumenPreview.includes("const lobes = [")],
  ["Polyp illustration positions are not represented as patient coordinates", lumenPreview.includes("位置为展示示意") && lumenPreview.includes("不是患者空间定位")],
  ["At least twenty-nine reviewed single-image scenes are available", imageDemoCases.length >= 29 && new Set(imageDemoCases.map((item) => item.matchToken)).size === imageDemoCases.length],
  ["Every expert-mask image scene has its own image, mask, and positive geometry parameters", imageDemoCases.filter((item) => !item.id.startsWith("video-demo-")).every((item) => {
    const imagePath = path.join(root, "public", item.imageUrl.replace(/^\//, ""));
    const maskPath = path.join(root, "public", item.maskUrl.replace(/^\//, ""));
    return fs.existsSync(imagePath) && fs.existsSync(maskPath) && item.scene.areaRatio > 0 && item.scene.lesionDepth > 0;
  })],
  ["Every reviewed video scene has a representative frame but no invented frame-level lesion mask or depth", imageDemoCases.filter((item) => item.id.startsWith("video-demo-")).length === 7 && imageDemoCases.filter((item) => item.id.startsWith("video-demo-")).every((item) => {
    const imagePath = path.join(root, "public", item.imageUrl.replace(/^\//, ""));
    return fs.existsSync(imagePath) && item.maskUrl === "" && item.scene.lesionDepth === 0 && item.scene.areaRatio === 0;
  })],
  ["Single-image demo geometry is not duplicated across cases", new Set(imageDemoCases.map((item) => JSON.stringify(item.scene))).size === imageDemoCases.length],
  ["Single-image rendering uses one image projection and a smoothed expert-mask relief", imagePreview.includes("createReliefGeometry") && imagePreview.includes('context.filter = "blur(5px)"') && imagePreview.includes("maskSource={demoCase?.maskUrl || null}") && !imagePreview.includes("CylinderGeometry")],
  ["Unmatched images do not invent lesion depth", imagePreview.includes("当前图片没有匹配到专家分割掩膜") && imagePreview.includes("不生成病灶隆起或假定深度")],
  ["Single-image relief keeps the non-metric medical boundary", imagePreview.includes("不用于尺寸测量、病灶深度或手术定位")],
];

for (const [label, passed] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (checks.some(([, passed]) => !passed)) process.exit(1);
console.log(`Three-dimensional entry contract passed (${checks.length}/${checks.length}).`);
