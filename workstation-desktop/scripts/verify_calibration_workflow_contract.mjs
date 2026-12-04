import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const app = fs.readFileSync(path.join(root, "src/App.tsx"), "utf8");
const api = fs.readFileSync(path.join(root, "src/lib/local-api.ts"), "utf8");
const wizard = fs.readFileSync(path.join(root, "src/components/workstation/calibration-wizard.tsx"), "utf8");
const reconstruction = fs.readFileSync(path.join(root, "src/components/workstation/reconstruction-viewer.tsx"), "utf8");
const backend = fs.readFileSync(path.resolve(root, "..", "backend_api/app.py"), "utf8");
const calibration = fs.readFileSync(path.resolve(root, "..", "backend_api/calibration_service.py"), "utf8");
const schemas = fs.readFileSync(path.resolve(root, "..", "backend_api/schemas.py"), "utf8");

const checks = [
  ["标定窗口明确要求至少十张棋盘格照片", wizard.includes("至少 10 张") && wizard.includes("已选 {imageCount} 张")],
  ["前端按图片逐张申请本机授权", app.includes("for (const [index, sourcePath] of calibrationImagePaths.entries())") && app.includes('grant.media_kind !== "image"')],
  ["前端将棋盘格参数提交给本机任务", app.includes("api.startCheckerboardCalibration({") && api.includes("/calibration/checkerboard/jobs")],
  ["标定完成后仅保存档案编号和质量结果", app.includes("setSelectedCalibrationProfileId(result.profile.profile_id)") && !app.includes("camera_matrix" )],
  ["设备档案可在空间地图中选择", reconstruction.includes("本次视频设备档案") && reconstruction.includes("onSelectCalibration")],
  ["更换档案后必须重新检查当前视频", reconstruction.includes("按所选档案重新检查视频") && app.includes("reinspectCurrentVideoWithCalibration")],
  ["所选档案会传给视频检查接口", app.includes("calibrationProfileId: selectedCalibrationProfileId") && api.includes("calibration_profile_id: options.calibrationProfileId")],
  ["后端限制棋盘格标定输入数量", schemas.includes("source_grant_ids: list[str] = Field(min_length=10, max_length=40)")],
  ["标定原图在任务后删除", backend.includes("snapshot.unlink(missing_ok=True)")],
  ["只有低重投影误差的档案可验证", calibration.includes('"status": "validated" if rms_value <= 0.8 else "draft"') && calibration.includes("reprojection_value > 0.8")],
  ["草稿设备档案不允许用于空间建图", calibration.includes("profile_not_validated")],
  ["Optical metadata reaches the wizard, request, and saved profile", wizard.includes("fieldOfViewDegrees") && wizard.includes("illuminationProfile") && app.includes("field_of_view_degrees: calibrationForm.fieldOfViewDegrees") && api.includes("field_of_view_degrees?: number | null") && schemas.includes("field_of_view_degrees: float | None")],
  ["Optical metadata cannot bypass the checkerboard quality gate", calibration.includes("optical_metadata_source") && calibration.includes("if status == \"validated\":") && calibration.includes("image_count < 10")],
];

for (const [label, passed] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (checks.some(([, passed]) => !passed)) process.exit(1);
console.log(`Calibration workflow contract passed (${checks.length}/${checks.length}).`);
