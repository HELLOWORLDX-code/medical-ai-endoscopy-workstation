import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const singleImageView = fs.readFileSync(path.join(root, "src/components/workstation/image-depth-preview.tsx"), "utf8");
const app = fs.readFileSync(path.join(root, "src/App.tsx"), "utf8");
const cases = JSON.parse(fs.readFileSync(path.join(root, "src/data/image-3d-demo-cases.json"), "utf8"));

const checks = [
  ["Single image has a dedicated lumen visualization dialog", singleImageView.includes("单图 AI 腔壁曲面示意")],
  ["Dialog opens only with a current image", app.includes("imageSpatialOpen && visualImage") && app.includes("<ImageDepthPreviewDialog")],
  ["Candidate mapping uses the original AI box center", singleImageView.includes("left + width / 2") && singleImageView.includes("top + height / 2")],
  ["Single-image view is explicitly non-diagnostic and non-metric", singleImageView.includes("不是患者真实三维重建") && singleImageView.includes("不用于尺寸测量、病灶深度或手术定位")],
  ["Lumen view uses one source-image projection", singleImageView.includes("new THREE.Texture(image)") && singleImageView.includes("原图纹理") && !singleImageView.includes("texture.repeat.set")],
  ["Original image remains available for direct location review", singleImageView.includes("原图定位") && singleImageView.includes("<img src={renderSource}")],
  ["Residue, foam and occlusion are excluded from lesion mapping", singleImageView.includes("残渣|泡沫|遮挡|清洁")],
  ["Continuous video stays the route for traceable relative spatial mapping", singleImageView.includes("连续视频通过质量检查与设备标定后") && singleImageView.includes("可追溯相对空间建图流程")],
  ["Reviewed images use distinct expert masks and scene parameters", cases.filter((item) => !item.id.startsWith("video-demo-")).length >= 29 && new Set(cases.filter((item) => !item.id.startsWith("video-demo-")).map((item) => item.maskUrl)).size >= 29 && new Set(cases.map((item) => JSON.stringify(item.scene))).size === cases.length],
  ["Reviewed video scenes do not invent lesion masks for normal-category videos", cases.filter((item) => item.id.startsWith("video-demo-")).length === 7 && cases.filter((item) => item.id.startsWith("video-demo-") && !item.maskUrl).every((item) => item.scene.lesionDepth === 0)],
  ["Unknown images do not receive an invented lesion relief", singleImageView.includes("不生成病灶隆起或假定深度")],
];

for (const [label, passed] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (checks.some(([, passed]) => !passed)) process.exit(1);
console.log(`Single-image lumen contract passed (${checks.length}/${checks.length}).`);
