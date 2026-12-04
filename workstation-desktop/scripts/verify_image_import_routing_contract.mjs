import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const root = path.resolve(import.meta.dirname, "..");
const app = fs.readFileSync(path.join(root, "src", "App.tsx"), "utf8");
const cases = fs.readFileSync(path.join(root, "src", "components", "workstation", "cases.tsx"), "utf8");
const picker = fs.readFileSync(path.join(root, "src", "lib", "native-file-picker.ts"), "utf8");
const analysis = fs.readFileSync(path.join(root, "src", "components", "workstation", "analysis.tsx"), "utf8");
const viewer = fs.readFileSync(path.join(root, "src", "components", "workstation", "viewer.tsx"), "utf8");
const desktop = fs.readFileSync(path.join(root, "src-tauri", "src", "main.rs"), "utf8");
const service = fs.readFileSync(path.join(root, "..", "backend_api", "case_service.py"), "utf8");

const checks = [
  [app.includes("const importLocalImage = async (createNewExam = false)"), "image import keeps an explicit case-first decision"],
  [app.includes("if (createNewExam || !localCase)") && app.includes("const boundCase = localCase"), "image import requires and captures the current examination binding"],
  [app.includes('chooseLocalMediaBatch("endoscopy-image")') && app.includes("newlyImported"), "one case can import multiple deduplicated images"],
  [app.includes("onSingleImage={() => importLocalImage(false)}") && app.includes('imageActionLabel={localCase ? "导入图片到当前病例"'), "selected cases receive imported images without creating another examination"],
  [app.includes("onRestoreImage={sourceMode === \"history\" && localCase?.ai_analysis"), "historical source restoration must remain a separate explicit action"],
  [!app.includes("onSingleImage={() => void (sourceMode === \"history\" && localCase?.ai_analysis ? reauthorizeHistoricalImage()"), "new-image action must never be silently routed to historical SHA verification"],
  [cases.includes("恢复当前病例原始影像"), "import center must explain historical image restoration"],
  [cases.includes("新图片请使用上方入口"), "import center must explain how to choose a different image"],
  [service.includes("HISTORICAL_MEDIA_MISMATCH"), "backend mismatch protection must remain intact"],
  [app.includes("const restoreHistoricalSource = sourceMode === \"history\"") && app.includes("onRestoreHistoricalImage={restoreHistoricalSource}") && viewer.includes("显示{historicalSourceLabel}"), "historical image/video restoration is directly available from the history viewer"],
  [app.includes("hasSource={!desktopRuntime || Boolean(localPreview?.assetUrl)}"), "history viewer treats an empty placeholder as missing media and runs the restore action"],
  [viewer.includes("SHA-256 一致性核对") && viewer.includes("直接从病例资料夹打开已归档{historicalSourceLabel}"), "history viewer explains the archive-first and legacy SHA verification boundary"],
  [picker.includes("getArchivedCaseVideo") && desktop.includes("fn get_archived_case_video") && desktop.includes("get_archived_case_video,"), "desktop bridge can restore an archived case video"],
  [app.includes('archiveCaseMedia(created.exam_id, sourcePreview.sourcePath, "video")'), "new video cases archive the original video into the case folder"],
  [app.includes('archived || await archiveCaseMedia(targetExamId, sourcePath, "video")'), "legacy video reauthorization archives the verified source for future playback"],
  [app.includes("const hasBoundVideoEvidence = Boolean") && app.includes("await api.inspectVideo(grant.grant_id, 8)"), "an archived zero-review video can be reopened after restart"],
  [app.includes("const temporaryOnly = examIdOverride === null") && app.includes("onStartTemporary={() => void startLocalAnalysis(null)}"), "a duplicate image can run as an explicit temporary analysis"],
  [analysis.includes('analysis.errorCode === "SOURCE_ALREADY_BOUND"') && analysis.includes("该图片已绑定到另一份本地检查") && analysis.includes("这不表示当前病例已经完成或归档") && analysis.includes("仅查看本次分析（不写入病例）"), "duplicate-image conflict clearly distinguishes source binding from case completion and provides a temporary-view recovery action"],
  [app.includes("setTemporaryImageSourcePath(temporaryResult ? source.sourcePath : null)") && app.includes("!isTemporaryImageAnalysis && Boolean"), "temporary results are isolated from case report and review workflows"],
  [app.includes("临时分析未写入病例") && app.includes("临时分析不生成病例报告"), "temporary analysis warns that no case record or formal report is created"],
  [picker.includes('import { open as openDialog } from "@tauri-apps/plugin-dialog"') && !picker.includes('await import("@tauri-apps/plugin-dialog")'), "native picker bridge must be preloaded before the user opens the import center"],
  [picker.includes('invoke<unknown>("pick_local_media"') && desktop.includes("async fn pick_local_media(") && desktop.includes("pick_local_media,"), "desktop-owned picker must grant selected media access and remain registered"],
  [picker.includes("buildPickerErrorMessage(nativeError, pluginError)"), "picker failures must preserve an actionable local error instead of collapsing to a generic toast"],
  [picker.includes("Object.assign(new Error(message), { code, retryable })"), "media authorization failures preserve their machine-readable recovery code"],
  [app.includes('errorCode === "INVALID_LOCAL_FILE"') && app.includes("onReselect={() => void importLocalImage(false)}"), "expired image access routes back through the current-case image picker"],
  [analysis.includes("data-local-file-recovery") && analysis.includes("重新选择并继续当前病例"), "expired image access presents a clear current-case recovery action"],
  [cases.includes("<MoreHorizontal") && cases.includes("打开 ${item.patient} 病例操作"), "each case row exposes discoverable archive and restore actions in addition to right-click"],
  [cases.includes("await run();") && cases.indexOf("await run();") < cases.indexOf("onClose();", cases.indexOf("const choose = async")), "import center must keep the user gesture alive until the native picker operation settles"],
  [app.includes("onVideo={() => sourceMode === \"history\"") && app.includes("onReport={importLocalReport}"), "video and report import callbacks must return their picker promises"],
];

const failed = checks.filter(([ok]) => !ok);
for (const [ok, message] of checks) console.log(`${ok ? "PASS" : "FAIL"} ${message}`);
if (failed.length) process.exit(1);
console.log(`Image import routing contract passed (${checks.length}/${checks.length}).`);
