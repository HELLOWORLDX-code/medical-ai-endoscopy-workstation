import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const read = (relativePath) => fs.readFileSync(path.join(root, relativePath), "utf8");
const app = read("src/App.tsx");
const analysis = read("src/components/workstation/analysis.tsx");
const viewer = read("src/components/workstation/viewer.tsx");
const reconstruction = read("src/components/workstation/reconstruction-viewer.tsx");
const singleImageSpatial = read("src/components/workstation/image-depth-preview.tsx");
const picker = read("src/lib/native-file-picker.ts");
const desktop = read("src-tauri/src/main.rs");
const tauriConfig = JSON.parse(read("src-tauri/tauri.conf.json"));
const mainWindow = tauriConfig.app?.windows?.[0] || {};
const count = (source, token) => source.split(token).length - 1;

const checks = [
  ["Report review decision is required", analysis.includes("复核判断") && analysis.includes("text-critical")],
  ["Review decision writes to the active draft", app.includes('onDecision={(decision) => markReviewDirty("decision", decision as ReviewDecision)}')],
  ["Doctor can explicitly adopt an audited AI draft", app.includes("applyCloudAiDraftToReview") && app.includes("recordExternalAiAdoption")],
  ["AI draft remains separate from doctor confirmation", app.includes("externalAiDraft") && app.includes("localReviewForm")],
  ["Single-image lumen view is a dedicated Three.js dialog", viewer.includes("singleImageLumenReady") && app.includes("<ImageDepthPreviewDialog") && singleImageSpatial.includes('import * as THREE from "three"')],
  ["Single-image view preserves non-metric safety wording", singleImageSpatial.includes("不是患者真实三维重建") && singleImageSpatial.includes("不用于尺寸测量、病灶深度或手术定位")],
  ["Single-image candidate position comes from AI boxes", singleImageSpatial.includes("finding.box") && singleImageSpatial.includes("candidates")],
  ["Local images use the scoped byte channel", picker.includes("read_scoped_image_bytes") && desktop.includes("fn read_scoped_image_bytes")],
  ["Video spatial map supports orbit interaction", reconstruction.includes("onPointerMove") && reconstruction.includes("orbit.yaw")],
  ["Video reconstruction remains non-metric", reconstruction.includes("not_for_mm_measurement_lesion_volume_or_surgical_localization")],
  ["Desktop setup maximizes before showing", desktop.includes('get_webview_window("main")') && desktop.indexOf("window.maximize()") < desktop.indexOf("window.show()")],
  ["Desktop startup does not repeatedly resize", !desktop.includes("force_workstation_window_on_screen") && !desktop.includes("window.set_size")],
  ["Desktop startup shows and focuses once", count(desktop, "window.maximize()") === 1 && count(desktop, "window.show()") === 1 && count(desktop, "window.set_focus()") === 1],
  ["Main window is centered, maximized and visible", mainWindow.center === true && mainWindow.maximized === true && mainWindow.visible === true],
];

for (const [label, passed] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (checks.some(([, passed]) => !passed)) process.exit(1);
console.log(`AI, 3D and local-confirmation source contract passed (${checks.length}/${checks.length}).`);
