import { readFileSync } from "node:fs";

const rust = readFileSync(new URL("../src-tauri/src/main.rs", import.meta.url), "utf8");
const app = readFileSync(new URL("../src/App.tsx", import.meta.url), "utf8");
const picker = readFileSync(new URL("../src/lib/native-file-picker.ts", import.meta.url), "utf8");
const reportFile = readFileSync(new URL("../src/lib/report-file.ts", import.meta.url), "utf8");
const viewer = readFileSync(new URL("../src/components/workstation/viewer.tsx", import.meta.url), "utf8");

const checks = [
  [rust.includes("fn archive_case_media("), "Tauri archive command exists"],
  [rust.includes("fn get_archived_case_image("), "Tauri image restore command exists"],
  [rust.includes("fn list_archived_case_images("), "Tauri multi-image listing command exists"],
  [rust.includes("fn get_archived_case_video("), "Tauri video restore command exists"],
  [rust.includes("fn get_archived_case_report("), "Tauri report restore command exists"],
  [rust.includes("fn open_case_media_directory("), "Tauri case-folder command exists"],
  [rust.includes('join("case-media")'), "archive uses app-managed case-media storage"],
  [rust.includes("sha256_file(&temporary)"), "archive verifies copied bytes before publishing"],
  [
    rust.includes("selected_canonical.parent() == Some(directory_canonical.as_path())"),
    "re-archiving a file already inside the case folder is idempotent",
  ],
  [rust.includes("fn archive_generated_case_report("), "generated report archive helper exists"],
  [
    rust.includes(".map(|value| archive_generated_case_report(&app, value, &safe_name, &content))"),
    "saved report is bound to its case archive",
  ],
  [
    rust.includes("persist_and_open_report(app, Some(exam_id), file_name.to_owned(), content)"),
    "review draft always supplies its case identifier",
  ],
  [rust.includes("fn save_case_result_snapshot("), "case result snapshot command exists"],
  [picker.includes("export async function archiveCaseMedia"), "frontend archive bridge exists"],
  [picker.includes("export async function getArchivedCaseImage"), "frontend image restore bridge exists"],
  [picker.includes("export async function listArchivedCaseImages"), "frontend multi-image listing bridge exists"],
  [picker.includes("export async function getArchivedCaseVideo"), "frontend video restore bridge exists"],
  [picker.includes("export async function getArchivedCaseReport"), "frontend report restore bridge exists"],
  [picker.includes("export async function saveCaseResultSnapshot"), "frontend result snapshot bridge exists"],
  [picker.includes("export async function openCaseMediaDirectory"), "frontend case-folder bridge exists"],
  [
    reportFile.includes('invoke<SavedReportFile>("save_and_open_report_draft"') &&
      reportFile.includes("examId,"),
    "frontend report save forwards the current case identifier",
  ],
  [
    app.includes('archiveCaseMedia(targetExamId, source.sourcePath, "image")'),
    "image analysis archives its source before inference",
  ],
  [
    app.includes('archiveCaseMedia(effectiveBoundCase.exam_id, sourcePath, "image")'),
    "image import bound to an existing case archives immediately",
  ],
  [
    app.includes("void loadLocalImage(sourcePath, undefined, localCase)"),
    "dragged images use the same current-case archival path",
  ],
  [
    app.includes('archiveCaseMedia(targetExamId, source.sourcePath, "report")'),
    "report OCR archives its source before inference",
  ],
  [
    app.includes('archiveCaseMedia(created.exam_id, sourcePreview.sourcePath, "video")'),
    "new video case archives its source",
  ],
  [
    app.includes('archiveCaseMedia(created.exam_id, sourcePreview.sourcePath, "image")'),
    "new image case archives its source before automatic analysis",
  ],
  [
    app.includes('archiveCaseMedia(targetExamId, sourcePath, "video")'),
    "legacy video restore archives the verified source",
  ],
  [app.includes("已归档到当前病例"), "current viewer switches to the archived local copy"],
  [
    app.includes('saveCaseResultSnapshot(persistedExamId, "ai-analysis"'),
    "image AI result is saved to the case folder",
  ],
  [
    app.includes('saveCaseResultSnapshot(targetExamId, "ocr-analysis"'),
    "OCR result is saved to the case folder",
  ],
  [
    app.includes("getArchivedCaseImage(localCase.exam_id)"),
    "history restores an archived image before the legacy picker",
  ],
  [
    app.includes("getArchivedCaseVideo(targetExamId)"),
    "history restores an archived video before the legacy picker",
  ],
  [
    app.includes("getArchivedCaseReport(localCase.exam_id)"),
    "history restores an archived source report",
  ],
  [
    rust.includes('media_kind == "report"') && rust.includes('value.starts_with("report_")'),
    "source report restore excludes generated reports",
  ],
  [
    viewer.includes("从本地病例资料夹恢复已归档${historicalSourceLabel}"),
    "top viewer control explains direct image or video restore",
  ],
  [
    viewer.includes("history && !image"),
    "history renders an archived image or video when available",
  ],
  [
    viewer.includes("const content = history && !image ?") &&
      viewer.indexOf("const content = history && !image ?") < viewer.indexOf(": !hasSource ?", viewer.indexOf("const content = history && !image ?")),
    "history imported-state UI takes precedence over the new-import empty state",
  ],
  [
    viewer.includes("该病例资料已导入") && viewer.includes("打开已导入{historicalSourceLabel}"),
    "selected history clearly presents imported media and a direct open action",
  ],
  [
    app.includes('setLocalPreview({ kind: "history", sourcePath: archived.sourcePath, assetUrl, label: `${archived.fileName} · 本地病例原图`, isPdf: false });\n        setPresentationMode(false);'),
    "opening an archived image exits presentation mode so the source becomes visible",
  ],
  [
    app.includes("record.source_hash?.toLowerCase() === archived.sourceHash.toLowerCase()") &&
      app.includes('setOverlay(false);') &&
      app.includes("未找到与该文件哈希一致的 AI 运行记录"),
    "archived image fallback never reuses another image's AI overlay",
  ],
  [
    app.includes("doctorEditedReviewFields.current.clear();") &&
      app.includes("setReviewFormBinding(null);") &&
      app.includes(": emptyReviewForm());"),
    "importing a new image starts an independent doctor review draft",
  ],
  [
    app.includes("setPresentationMode(true);\n    resetViewer();"),
    "switching cases hides archived media until the clinician requests it",
  ],
  [
    app.includes('setLocalPreview(null);\n        setAnalysis({ ...initialAnalysis, message: "病例已建立，请从左下角导入本次检查图片、报告或视频。" })'),
    "a newly created blank case remains an explicit empty workspace",
  ],
  [
    app.includes('title="病例已建立，等待导入资料"'),
    "blank case guidance is distinct from imported history",
  ],
  [
    !app.includes("localCase && !localCase.ocr_analysis\n          ? () => void reauthorizeHistoricalVideo()"),
    "image-only and blank cases no longer fall through to video recovery",
  ],
  [
    app.includes("openCaseMediaDirectory(localCase.exam_id)"),
    "case information opens its matching local folder",
  ],
  [
    app.includes("归档到当前病例资料夹"),
    "desktop report save feedback confirms case archival",
  ],
];

const failures = checks.filter(([passed]) => !passed).map(([, label]) => label);
for (const [passed, label] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (failures.length) process.exitCode = 1;
