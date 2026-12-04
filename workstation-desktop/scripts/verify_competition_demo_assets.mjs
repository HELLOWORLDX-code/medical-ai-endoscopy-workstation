import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const projectRoot = path.resolve(import.meta.dirname, "..", "..");
const assetRoot = path.join(projectRoot, "competition_demo_assets");
const manifestPath = path.join(assetRoot, "演示素材清单.json");
const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));

const expectedTemplates = new Set([
  "cecum",
  "pylorus",
  "retroflex_stomach",
  "z_line",
  "polyp_single",
  "polyp_double",
  "polyp_four",
]);

const checks = [];
checks.push(["Manifest contains seven demo scenes", manifest.items?.length === 7]);
checks.push(["Every scene uses a distinct template", new Set(manifest.items?.map((item) => item.template)).size === 7]);
checks.push(["All required templates are present", [...expectedTemplates].every((item) => manifest.items?.some((entry) => entry.template === item))]);
checks.push(["Polyp scenes carry official counts 1, 2, and 4", [1, 2, 4].every((count) => manifest.items?.some((item) => item.lesion_count === count))]);

for (const item of manifest.items || []) {
  const filePath = path.join(assetRoot, "videos", item.file_name);
  const exists = fs.existsSync(filePath);
  checks.push([`${item.uuid} video exists`, exists]);
  if (!exists) continue;
  const contents = fs.readFileSync(filePath);
  const aviHeader = contents.subarray(0, 4).toString("ascii") === "RIFF"
    && contents.subarray(8, 12).toString("ascii") === "AVI ";
  const digest = crypto.createHash("sha256").update(contents).digest("hex").toUpperCase();
  checks.push([`${item.uuid} is an AVI container`, aviHeader]);
  checks.push([`${item.uuid} SHA-256 matches the reviewed asset`, digest === item.sha256]);

  const webviewPath = path.join(assetRoot, "videos_webview", item.webview_file_name);
  const webviewExists = fs.existsSync(webviewPath);
  checks.push([`${item.uuid} WebView MP4 exists`, webviewExists]);
  if (!webviewExists) continue;
  const webviewContents = fs.readFileSync(webviewPath);
  const mp4Header = webviewContents.subarray(4, 8).toString("ascii") === "ftyp";
  const webviewDigest = crypto.createHash("sha256").update(webviewContents).digest("hex").toUpperCase();
  checks.push([`${item.uuid} is an MP4 container`, mp4Header]);
  checks.push([`${item.uuid} WebView SHA-256 matches`, webviewDigest === item.webview_sha256]);
}

for (const [label, passed] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (checks.some(([, passed]) => !passed)) process.exit(1);
console.log(`Competition demo asset contract passed (${checks.length}/${checks.length}).`);
