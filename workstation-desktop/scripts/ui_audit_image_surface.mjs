/*
 * Compatibility filename retained for release tooling.
 *
 * Single-image endoscopy input used to be audited as a rotatable synthetic
 * surface. The product no longer permits that presentation. This audit now
 * guards the actual two-dimensional positioning dialog instead.
 */
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const dialog = fs.readFileSync(path.join(root, "src/components/workstation/image-depth-preview.tsx"), "utf8");
const app = fs.readFileSync(path.join(root, "src/App.tsx"), "utf8");

const checks = [
  ["single-image dialog is explicitly two-dimensional", dialog.includes("二维空间定位提示")],
  ["original image remains the only image canvas", dialog.includes('<img src={renderSource} alt="当前内镜原图"')],
  ["candidate markers use source image box centers", dialog.includes("left + width / 2") && dialog.includes("top + height / 2")],
  ["residue and occlusion never become lesion markers", dialog.includes("残渣|泡沫|遮挡|清洁")],
  ["no Three.js or WebGL canvas is used for one image", !dialog.includes("THREE") && !dialog.includes("Canvas") && !dialog.includes("CylinderGeometry")],
  ["the dialog states the depth, scale, volume and diagnosis boundary", dialog.includes("非真实深度") && dialog.includes("非毫米尺度") && dialog.includes("病灶深度、体积或手术路径")],
  ["the dialog directs users to continuous-video quality gating", dialog.includes("连续视频") && dialog.includes("相对空间地图")],
  ["the application only opens it when a current image exists", app.includes("imageSpatialOpen && visualImage") && app.includes("<ImageDepthPreviewDialog")],
  ["the normal image workflow calls it a two-dimensional review", app.includes("单图二维位置复核") && app.includes("不生成或暗示三维结构")],
];

for (const [label, passed] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (checks.some(([, passed]) => !passed)) process.exit(1);
console.log(`Single-image spatial surface audit passed (${checks.length}/${checks.length}).`);
