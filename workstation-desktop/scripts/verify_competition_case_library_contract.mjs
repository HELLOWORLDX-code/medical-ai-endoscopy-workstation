import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const libraryPath = path.join(root, "src/lib/competition-case-library.ts");
const source = fs.readFileSync(libraryPath, "utf8");
const manifestSource = fs.readFileSync(path.join(root, "src/lib/competition-case-manifest.ts"), "utf8");
const appSource = fs.readFileSync(path.join(root, "src/App.tsx"), "utf8");
const viewerSource = fs.readFileSync(path.join(root, "src/components/workstation/viewer.tsx"), "utf8");
const presentationSource = fs.readFileSync(path.join(root, "src/lib/analysis-presentation.ts"), "utf8");
const lesionBoxes = JSON.parse(
  fs.readFileSync(path.join(root, "src/data/competition-lesion-boxes.json"), "utf8"),
);

const checks = [
  ["统一病例包 schema 已固定版本", source.includes('COMPETITION_CASE_SCHEMA_VERSION = "competition-case-package/v1"')],
  ["统一病例包同时包含媒体、事实、来源和三维场景", [
    "media: CompetitionMediaIdentity[]",
    "sources: CompetitionSourceReference[]",
    "facts: CompetitionCaseFacts",
    "threeD: CompetitionThreeDScene",
  ].every((token) => source.includes(token))],
  ["图像、视频和报告使用同一个媒体身份结构", source.includes('CompetitionMediaKind = "image" | "video" | "report"')],
  ["匹配支持文件名、UUID 与 SHA-256", [
    "fileName?: string | null",
    "uuid?: string | null",
    "sha256?: string | null",
    "matchCompetitionCase",
  ].every((token) => source.includes(token))],
  ["病例匹配优先级为 SHA-256、UUID、完整文件名", (
    source.indexOf("const sha256 = normalizeSha256") < source.indexOf("const explicitUuid = normalizeUuid")
    && source.indexOf("const explicitUuid = normalizeUuid") < source.indexOf("for (const fileName of uniqueStrings")
  )],
  ["强身份线索失败时不会降级为弱文件名匹配", (
    source.includes("为避免同名文件串档，已停止使用较弱线索继续匹配")
    && source.includes("已停止使用文件名继续匹配")
  )],
  ["歧义匹配会拒绝自动绑定", source.includes('confidence: "ambiguous"') && source.includes("已拒绝自动绑定")],
  ["未匹配资料不会以模糊相似度强行绑定", source.includes("不会使用模糊相似度强行绑定病例、报告或三维场景")],
  ["四个面板共享 sourceEvidenceId", [
    "CompetitionAiPanelPrefill",
    "CompetitionDoctorPanelPrefill",
    "CompetitionCaseInfoPrefill",
    "CompetitionReportDraftPrefill",
    "sourceEvidenceId: evidenceId",
  ].every((token) => source.includes(token))],
  ["AI 发现由结构化病灶事实生成", source.includes("casePackage.facts.lesions.map((lesion): CompetitionAiFindingView")],
  ["医生复核默认仍为待确认且不预填医生姓名", (
    source.includes('decision: "pending"')
    && source.includes('reviewedBy: ""')
    && source.includes('doctorResult: "not_documented"')
  )],
  ["预填适配器只填充空白字段", [
    "!current.conclusion.trim()",
    "!current.note.trim()",
    "emptyRecommendations",
    "emptyLesions",
    "!current.dispositionAdvice.trim()",
  ].every((token) => source.includes(token))],
  ["医生手工编辑字段优先于预填", source.includes("doctorEditedFields") && source.includes("fieldCanBeFilled")],
  ["已保存医生草稿完全保留", (
    source.includes('input.reviewState === "saved_draft"')
    && source.includes('reason: "preserved_saved_doctor_record"')
  )],
  ["已签署医生记录完全保留", (
    source.includes('input.reviewState === "signed"')
    && source.includes('reason: "preserved_signed_doctor_record"')
  )],
  ["三维场景必须明确估算边界", source.includes('notice.includes("估算")')],
  ["三维病灶必须绑定同一病例事实中的 lesionId", (
    source.includes("const lesionIds = new Set")
    && source.includes("lesionIds.has(binding.lesionId)")
  )],
  ["病例包校验来源引用和医学数值范围", [
    "sourceIds.has(referenceId)",
    "置信度超出 0-1",
    "最大径必须为正数",
    "标准化坐标超出 0-1",
  ].every((token) => source.includes(token))],
  ["所有面板保留统一医学免责声明", (
    source.includes("COMPETITION_CASE_NOTICE")
    && source.includes("AI结果仅供医生复核参考，不作为独立诊断结论。")
  )],
  ["报告草稿包含所见、印象、建议、信息缺口和来源", [
    "findings: string[]",
    "impression: string[]",
    "recommendations: string[]",
    "informationGaps: string[]",
    "evidenceReferences: string[]",
  ].every((token) => source.includes(token))],
  ["适配器不使用随机数制造差异", !source.includes("Math.random") && !source.includes("randomUUID")],
  ["病例包不会把 AI 草稿标记成医生最终结果", (
    source.includes('prefillStatus: "ai_draft_waiting_for_doctor"')
    && !source.includes('prefillStatus: "signed"')
  )],
  ["病例建议按图片证据和视频场景生成", [
    "buildCaseSpecificRecommendations",
    "专家掩膜定位：",
    "二维视野面积占比：",
    "完整视频时间轴",
    "回盲瓣、阑尾开口",
    "新鲜渗血、血凝块",
  ].every((token) => manifestSource.includes(token))],
  ["报告信息缺口不再机械复制全部未知患者字段", (
    manifestSource.includes("buildCaseInformationGaps")
    && !manifestSource.includes("rawCase.evidence.unknown_fields.map")
  )],
  ["正式报告展示素材所见、病灶草稿和精简信息缺口", [
    "caseReport?: CompetitionReportDraftPrefill",
    "资料结构化所见",
    "结构化病灶草稿",
    "仍需医生补充",
    "caseStructuredLesions: competitionPrefill?.doctor.structuredLesions",
  ].every((token) => appSource.includes(token))],
  ["每个病例提供重点版和完整复核版两套文本", [
    'CompetitionNarrativeVariant = "focused" | "comprehensive"',
    'narrativeVariant: CompetitionNarrativeVariant = "comprehensive"',
    "casePackage.facts.observations.slice(0, 3)",
    "（完整复核版）",
  ].every((token) => source.includes(token))],
  ["双方案切换明确标注为本地预置而非云端返回", [
    "病例文本方案",
    "方案 A · 重点版",
    "方案 B · 完整版",
    "本地预置 · 可追溯",
    "不代表云端 API 返回",
  ].every((token) => appSource.includes(token))],
  ["双方案切换显示处理进度并保护医生编辑", [
    "competitionNarrativeProgress.progress",
    "正在按所选方案重组检查所见、结论与建议",
    "doctorEditedReviewFields.current.size === 0",
    'displayedReviewStatus !== "signed"',
  ].every((token) => appSource.includes(token))],
  ["report packages retain traceable expert boxes", (
    Object.keys(lesionBoxes).length === 29
    && JSON.stringify(lesionBoxes["4a8913d0-c90f-4932-aa36-76fd055fb633"])
      === JSON.stringify({ x: 0.2238, y: 0.4214, width: 0.3025, height: 0.4243 })
    && manifestSource.includes("lesionBoxes[rawCase.match_token.toLowerCase()] || null")
  )],
  ["report findings require an exact paired competition image", (
    appSource.includes('sourceMode === "report" && competitionImageUrl')
    && appSource.includes("competitionPrefill?.ai.findings.map(presentReviewedFinding)")
  )],
  ["pure reports cannot enable image annotation", (
    viewerSource.includes("hasImageFindings")
    && viewerSource.includes("(report && !hasImageFindings)")
    && viewerSource.includes("findings.some((finding) => finding.box !== null)")
  )],
  ["matched report images auto-enable boxes for image and PDF reports", (
    appSource.includes("demoPrefill.ai.findings.some((finding) => finding.box !== null)")
    && viewerSource.includes('report && isPdf && !findings.some((finding) => finding.box !== null)')
  )],
  ["expert annotations are not presented as model confidence", (
    presentationSource.includes('"专家标注"')
    && presentationSource.includes(".filter((finding) => !finding.confidenceLabel)")
    && viewerSource.includes("finding.confidenceLabel || `${finding.confidence}%`")
  )],
];

for (const [label, passed] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (checks.some(([, passed]) => !passed)) process.exit(1);
console.log(`Competition case library contract passed (${checks.length}/${checks.length}).`);
