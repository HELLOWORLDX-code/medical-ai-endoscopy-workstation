import { Box, PanelRightClose, Sparkles } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent } from "react";

import {
  AnalysisPanel,
  AiFindings,
  CaseInfo,
  DoctorReviewPanel,
  OcrFindings,
  type InspectorTab,
  type LocalAnalysisView,
  type LocalOcrView,
  type ServiceState,
  ReportEditor,
  ReportPreview,
  TrainingCandidatePanel,
  VideoKeyframeReviewPanel,
  VideoKeyframeReviewHistory,
} from "./components/workstation/analysis";
import { CaseSidebar, ImportCenterDialog, type CaseListLoadState, type CaseListRecord } from "./components/workstation/cases";
import { BatchAnalysisDialog, type BatchAnalysisItem } from "./components/workstation/batch-analysis";
import { ResizablePanel, TopContextBar, WorkstationShell } from "./components/workstation/chrome";
import { MedicalAssistantChatDialog, type AssistantLocalDocument, type AssistantReportAddition } from "./components/workstation/medical-assistant-chat";
import { ProductGuideDialog, SettingsDialog, type ApiConnectionState } from "./components/workstation/settings";
import { ConfirmDialog, EmptyState, ErrorState, FinishCaseDialog, LoadingState, Toast } from "./components/workstation/states";
import { VideoTimeline } from "./components/workstation/timeline";
import { MedicalViewer, ViewerToolbar } from "./components/workstation/viewer";
import { CalibrationWizard, type CalibrationForm } from "./components/workstation/calibration-wizard";
import { ReportWorkspace } from "./components/workstation/report-workspace";
import { Button } from "./components/ui/button";
import { presentFinding, presentReviewedFinding, type WorkstationFinding } from "./lib/analysis-presentation";
import {
  buildCompetitionCasePanelPrefill,
  matchCompetitionCase,
  type CompetitionCasePanelPrefill,
  type CompetitionNarrativeVariant,
  type CompetitionReportDraftPrefill,
} from "./lib/competition-case-library";
import { competitionCaseLibrary } from "./lib/competition-case-manifest";
import { assessOcrClinicalConfidence } from "./lib/ocr-confidence";
import { assistReportWithCloudAi, cancelMedicalAssistantChat, chatWithMedicalAssistant, cloudAiProviderOptions, deleteCloudAiCredential, getCloudAiCredentialStatus, restoreCloudAiDraft, saveCloudAiCredential, testCloudAiConnection, type CloudAiEvidenceSource, type CloudAiProgressEvent, type CloudAiProvider, type CloudAiResult, type MedicalAssistantChatMessage, type MedicalAssistantChatResult } from "./lib/cloud-ai-api";
import { buildDeidentifiedCloudAiEvidence, buildDeidentifiedMedicalAssistantContext } from "./lib/cloud-ai-context";
import { isTauriDesktop, isVideoAnalysisProgressDelta, isWorkstationRuntime, LocalApiClient, mergeVideoAnalysisProgress, type CalibrationProfileSummary, type CheckerboardCalibrationResult, type DoctorResult, type DoctorReview, type DoctorStructuredLesion, type FusionConfirmation, type GeneratedReport, type HistoricalReportSummary, type ImageAnalysis, type LocalCaseDetail, type LocalCaseSummary, type OcrAnalysis, type OcrAnalysisMode, type ReconstructionResult, type ReportFormat, type ReviewDecision, type VideoAnalysis, type VideoInspection, type VideoKeyframeDecision, type VideoKeyframeLabel } from "./lib/local-api";
import { archiveCaseMedia, chooseLocalMedia, chooseLocalMediaBatch, getArchivedCaseImage, getArchivedCaseReport, getArchivedCaseVideo, grantSelectedMedia, hashSelectedMedia, listArchivedCaseImages, localMediaAssetUrl, openCaseMediaDirectory, saveCaseResultSnapshot, subscribeToLocalMediaDrop, type ArchivedCaseMedia } from "./lib/native-file-picker";
import { downloadReportInBrowser, saveAndOpenReport, saveAndOpenReviewDraft } from "./lib/report-file";
import { cases, type CaseStatus } from "./mock/cases";

const MIN_LEFT_WIDTH = 250;
const MAX_LEFT_WIDTH = 400;
const MIN_RIGHT_WIDTH = 340;
const MAX_RIGHT_WIDTH = 460;
const ReconstructionDialog = lazy(async () => ({ default: (await import("./components/workstation/reconstruction-viewer")).ReconstructionDialog }));
const ImageDepthPreviewDialog = lazy(async () => ({ default: (await import("./components/workstation/image-depth-preview")).ImageDepthPreviewDialog }));

function patientListKey(item: CaseListRecord): string {
  // The UI receives a masked patient label, which is not a stable identity:
  // different patients and repeat examinations can legitimately share it.
  return `exam:${item.id}`;
}

function deduplicatePatientRecords(records: CaseListRecord[]): CaseListRecord[] {
  const seen = new Set<string>();
  return records.filter((item) => {
    const key = patientListKey(item);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

type PrototypeReview = {
  decision: ReviewDecision;
  note: string;
  reviewedBy: string;
  conclusion: string;
  doctorResult: DoctorResult;
  recommendations: string[];
  dispositionAdvice: string;
  structuredLesions: DoctorStructuredLesion[];
  stashed: boolean;
};
type EditableReviewField = Exclude<keyof PrototypeReview, "stashed">;
type ReviewFormBinding = { reviewId: string; revision: number; signStatus: "draft" | "signed"; aiRunId: string | null; ocrDocumentId: string | null };
type LocalPreview = { kind: "image" | "video" | "report" | "history"; sourcePath: string; assetUrl: string; label: string; isPdf: boolean };
type CaseImageItem = ArchivedCaseMedia & { assetUrl: string };
type VideoReviewForm = { label: VideoKeyframeLabel; decision: VideoKeyframeDecision; note: string; reviewedBy: string; trainingCandidate: boolean };
type PendingCaseAction = "image" | "ocr" | "ocr-reanalyze" | null;
type PendingWorkspaceAction = { kind: "case"; caseId: string } | { kind: "import" } | { kind: "new-case" } | null;
type ServiceCheckResult = "ready" | "unavailable" | "stale";
type CloudAiDraft = CloudAiResult & {
  generatedAt: string;
  contextId: string;
  auditDraftId: string;
  outputSha256: string;
  contextChanged?: boolean;
};
type CloudAiAssistProgress = Pick<CloudAiProgressEvent, "stage" | "progress" | "message">;
type PendingCloudAiDispatch = { text: string; autoFill: boolean };
type OperationError = { scope: "review" | "report" | "fusion" | "video"; message: string };
type CompetitionNarrativeProgress = { progress: number; message: string };
type VideoAnalysisView = {
  state: "idle" | "preparing" | "running" | "completed" | "failed" | "cancelled";
  progress: number;
  message: string;
  result: VideoAnalysis | null;
  error: string | null;
};

const initialAnalysis: LocalAnalysisView = {
  state: "idle",
  progress: 0,
  message: "请选择图片后开始本机分析。",
  result: null,
  error: null,
};

const initialOcrAnalysis: LocalOcrView = {
  state: "idle",
  progress: 0,
  message: "请选择报告图片或 PDF 后开始本机 OCR 识别。",
  result: null,
  error: null,
};

const initialVideoAnalysis: VideoAnalysisView = {
  state: "idle",
  progress: 0,
  message: "导入视频后将自动启动本地三模型随播识别。",
  result: null,
  error: null,
};

const waitForUiCommit = (milliseconds = 80): Promise<void> => new Promise((resolve) => {
  window.setTimeout(resolve, milliseconds);
});

const emptyReviewForm = (): PrototypeReview => ({
  decision: "pending",
  note: "",
  reviewedBy: "",
  conclusion: "",
  doctorResult: "not_documented",
  recommendations: [],
  dispositionAdvice: "",
  structuredLesions: [],
  stashed: false,
});

const reviewToForm = (review?: DoctorReview | null): PrototypeReview => review ? {
  decision: review.decision,
  note: reportVisibleReviewText(review.evidence || review.note),
  reviewedBy: review.reviewed_by || "",
  conclusion: reportVisibleReviewText(review.conclusion),
  doctorResult: review.doctor_result || "not_documented",
  recommendations: [...(review.recommendations || [])],
  dispositionAdvice: review.disposition_advice || "",
  structuredLesions: (review.structured_lesions || []).map((lesion) => ({ ...lesion })),
  stashed: true,
} : emptyReviewForm();

const reviewToBinding = (review?: DoctorReview | null): ReviewFormBinding | null => review ? {
  reviewId: review.review_id,
  revision: review.revision,
  signStatus: review.sign_status,
  aiRunId: review.ai_run_id || null,
  ocrDocumentId: review.ocr_document_id || null,
} : null;

const competitionPrefillReviewToForm = (prefill: CompetitionCasePanelPrefill): PrototypeReview => ({
  decision: prefill.doctor.decision,
  note: prefill.doctor.note,
  reviewedBy: prefill.doctor.reviewedBy,
  conclusion: prefill.doctor.conclusion,
  doctorResult: prefill.doctor.doctorResult,
  recommendations: [...prefill.doctor.recommendations],
  dispositionAdvice: prefill.doctor.dispositionAdvice,
  structuredLesions: prefill.doctor.structuredLesions.map((lesion) => ({ ...lesion })),
  stashed: false,
});

const competitionPrefillForPath = (sourcePath: string, sha256: string): CompetitionCasePanelPrefill | null => {
  const fileName = sourcePath.split(/[\\/]/).pop() || sourcePath;
  const match = matchCompetitionCase(competitionCaseLibrary, { fileName, path: sourcePath, sha256 });
  return match.confidence === "exact_sha256"
    && match.casePackage?.examination.examType.includes("结肠镜")
    ? buildCompetitionCasePanelPrefill(match.casePackage)
    : null;
};

const competitionPrefillForExamId = (examId: string): CompetitionCasePanelPrefill | null => {
  const casePackage = competitionCaseLibrary.cases.find((item) => item.examination.examId === examId);
  return casePackage?.examination.examType.includes("结肠镜")
    ? buildCompetitionCasePanelPrefill(casePackage)
    : null;
};

const isStructuredReviewComplete = (review: PrototypeReview): boolean => {
  if (review.doctorResult === "not_documented") return false;
  if (!review.recommendations.some((item) => item.trim()) && !review.dispositionAdvice.trim()) return false;
  if (review.doctorResult === "false_positive" || review.doctorResult === "no_abnormality") return true;
  return review.structuredLesions.length > 0 && review.structuredLesions.every((lesion) => (
    lesion.doctor_assessment.trim()
    && (lesion.count === null || (
      Number.isInteger(lesion.count)
      && Number(lesion.count) >= 1
      && Number(lesion.count) <= 100
    ))
  ));
};

const uniqueNonEmpty = (items: Array<string | null | undefined>, limit = 3): string[] => Array.from(new Set(
  items.map((item) => item?.trim()).filter((item): item is string => Boolean(item)),
)).slice(0, limit);

const AI_PREFILL_MARKER = "【AI 初步复核草稿，待医生确认】";
const AI_EVIDENCE_MARKER = "【AI 复核证据摘要，待医生核对】";
const LEGACY_AI_PREFILL_MARKER = "【AI 自动预填草稿，待医生确认】";
const LEGACY_AI_EVIDENCE_MARKER = "【AI 自动预填依据，待医生核对】";
const CLOUD_AI_REVIEW_MARKER = "【云端 AI 复核草稿，待医生确认】";
const CLOUD_AI_EVIDENCE_MARKER = "【云端 AI 复核依据，待医生核对】";

const isAiPrefilledText = (value: string): boolean => [AI_PREFILL_MARKER, AI_EVIDENCE_MARKER, LEGACY_AI_PREFILL_MARKER, LEGACY_AI_EVIDENCE_MARKER, CLOUD_AI_REVIEW_MARKER, CLOUD_AI_EVIDENCE_MARKER].some((marker) => value.startsWith(marker));
const cloudAiDraftLine = (content: string, label: string): string => {
  const prefix = `- [${label}] `;
  return content.split(/\r?\n/).find((line) => line.startsWith(prefix))?.slice(prefix.length).trim() || "";
};
const cloudAiDraftItems = (content: string, label: string): string[] => {
  const prefix = `- [${label}] `;
  return uniqueNonEmpty(
    content.split(/\r?\n/).filter((line) => line.startsWith(prefix)).map((line) => line.slice(prefix.length)),
    12,
  );
};

const externalAiAuditBlock = /(?:\r?\n)*【外部AI建议稿：[^】\r\n]+】[\s\S]*$/;
const reviewDraftHeading = /^\s*【(?:AI 初步复核草稿，待医生确认|AI 复核证据摘要，待医生核对|AI 自动预填草稿，待医生确认|AI 自动预填依据，待医生核对|云端 AI 复核草稿，待医生确认|云端 AI 复核依据，待医生核对)】\s*/;

const reportVisibleReviewText = (value: string): string => value
  .replace(externalAiAuditBlock, "")
  .replace(reviewDraftHeading, "")
  .trim();

const cloudAiDraftForPresentation = (content: string): string => {
  const sections = [
    ["AI 初步结论", cloudAiDraftItems(content, "AI结论草稿")],
    ["复核依据", cloudAiDraftItems(content, "AI复核依据")],
    ["建议医生复核事项", cloudAiDraftItems(content, "AI建议")],
    ["仍需补充的信息", cloudAiDraftItems(content, "信息缺口")],
    ["随访与后续复核提示", cloudAiDraftItems(content, "AI随访提示")],
  ].filter(([, items]) => items.length) as Array<[string, string[]]>;
  if (sections.length) {
    return sections.map(([heading, items]) => `${heading}\n${items.map((item) => `• ${item}`).join("\n")}`).join("\n\n");
  }
  const fallback = content.split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => line
      && !line.includes("external_ai_draft_")
      && !line.includes("事实引用")
      && !line.includes("字段校验")
      && !line.includes("字段未采用")
      && !/^F-(?:DOC|IMG|OCR)-/i.test(line));
  return fallback || "智能服务已完成分析，但没有形成可直接展示的病例专属文字。";
};

const escapeReportHtml = (value: string): string => value.replace(/[&<>"']/g, (character) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
}[character] || character));

type DraftReviewGuidance = {
  summary: string;
  verification: string[];
  documentation: string[];
  nextSteps: string[];
  informationGaps: string[];
};

const buildDraftReviewGuidance = (
  imageAnalysis: ImageAnalysis | null | undefined,
  review: PrototypeReview,
  hasOcrAnalysis: boolean,
  hasVideoReview: boolean,
): DraftReviewGuidance => {
  const findings = imageAnalysis?.status === "quality_insufficient" ? [] : imageAnalysis?.findings || [];
  const hasPolypCandidate = findings.some((finding) => finding.label === "疑似息肉区域")
    || /息肉/.test(reportVisibleReviewText(review.conclusion));
  const hasObstruction = findings.some((finding) => finding.label === "残渣、泡沫或遮挡区域");
  const informationGaps = hasOcrAnalysis ? [] : ["内镜操作医生的检查所见或初步印象"];
  if (!review.structuredLesions.length && hasPolypCandidate) {
    informationGaps.push(
      "病灶准确部位、数量、可靠尺寸参照和形态描述",
      "邻近帧或完整退镜视频，以及白光/NBI等补充影像",
      "肠道准备质量、进镜范围和退镜观察完整性",
      "病理结果、既往息肉史及影响处置的用药或合并症",
    );
  }
  if (imageAnalysis?.status === "quality_insufficient") {
    return {
      summary: "当前影像质量不足以支持稳定的病灶判断，应先完成资料质量复核，不能根据该画面强行形成病灶结论。",
      verification: [
        "核对原图清晰度、曝光、反光、遮挡和运动模糊，确认是否存在可供复核的有效黏膜区域。",
        "如有连续视频，回看质量较好的邻近帧；如仅有单图，优先补充同一部位的清晰影像。",
      ],
      documentation: [
        "记录质量受限的具体原因、受影响部位和资料是否足以评价检查完整性。",
        "无法从当前资料可靠获得的部位、大小、形态和性质字段保持“未提供”。",
      ],
      nextSteps: ["补充可核对的原始影像或检查报告后重新分析，再由医生形成复核结论。"],
      informationGaps: uniqueNonEmpty(informationGaps, 8),
    };
  }
  if (hasPolypCandidate) {
    return {
      summary: "本地模型在本次影像中标出了息肉候选区域；该结果用于确定复核优先顺序，不等同于恶性风险分级或病理诊断。",
      verification: [
        "在原图与 AI 标注图之间切换，逐一确认候选框是否覆盖真实黏膜隆起，并排除皱襞切线、残渣、泡沫、镜面反光和运动模糊造成的伪影。",
        hasVideoReview
          ? "结合邻近帧核对候选区域是否在不同视角持续存在；仅在单帧出现或随冲洗、视角改变消失的区域优先考虑干扰。"
          : "如能补充连续视频或邻近帧，应核对候选区域是否在不同视角持续存在，避免仅凭单帧确认。",
        "结合白光观察；具备 NBI、染色或放大图像时，再核对边界、表面结构、血管模式及是否存在凹陷、溃疡或接触性出血等重点表现。",
      ],
      documentation: [
        "记录病灶所在肠段、距解剖标志的位置、数量和观察到的形态；可评估时按本单位规范记录 Paris 形态分类。",
        "尺寸只能在有可靠标尺、器械参照或医生现场估测时填写，AI 候选框的像素范围不能直接换算为毫米。",
        "记录肠道准备质量、视野遮挡、冲洗吸引情况、进镜范围和退镜观察完整性，以便评价漏检风险。",
      ],
      nextSteps: [
        "医生确认息肉样病变后，应综合部位、可靠尺寸、形态、表面/血管特征、患者合并症及抗栓用药情况，评估后续内镜处置或专科评估路径。",
        "存在边界不规则、明显凹陷或溃疡、异常血管、质地僵硬等可疑表现时，由内镜专科医生进一步分层评估；软件不自动决定手术方式。",
        "如已取材或切除，最终性质与复查间隔应以病理结果、切除完整性、病灶数量和检查质量为依据。",
        "若医生排除候选区域，记录排除依据（皱襞、残渣、反光、正常结构或其他原因），供后续模型质控使用。",
      ],
      informationGaps: uniqueNonEmpty(informationGaps, 8),
    };
  }
  if (hasObstruction) {
    return {
      summary: "本地模型主要提示残渣、泡沫或遮挡相关区域；该结果用于检查质量复核，不代表已经发现病灶。",
      verification: [
        "核对遮挡是否覆盖关键黏膜区域，并区分残渣、泡沫、液体反光与真实隆起。",
        "回看冲洗吸引前后的画面，确认遮挡去除后黏膜是否得到再次完整观察。",
      ],
      documentation: [
        "按本单位采用的肠道准备评分记录各肠段清洁度，并注明无法充分观察的肠段。",
        "记录冲洗吸引后的视野改善情况、进镜范围和退镜观察完整性。",
      ],
      nextSteps: ["若清洁度影响病灶排查，由医生结合检查目的和实际观察范围决定是否需要补充观察或重新安排检查。"],
      informationGaps: uniqueNonEmpty([...informationGaps, "分肠段清洁度评分与冲洗吸引后的复查画面"], 8),
    };
  }
  return {
    summary: imageAnalysis?.status === "no_clear_finding"
      ? "本地模型在已分析画面中未记录明确候选区域，但不能排除视野外、遮挡处、快速扫过区域或模型能力范围之外的病变。"
      : "当前本地证据尚不足以形成明确病灶类型提示，应先完成资料质量、来源和检查范围核对。",
    verification: [
      "确认检查覆盖范围、退镜观察完整性和图像质量，重点回看盲区、转弯处及清洁度不足区域。",
      "结合完整视频、报告所见和医生现场观察，核对模型未覆盖的平坦病变、炎症、出血或其他黏膜异常。",
    ],
    documentation: [
      "记录肠道准备质量、进镜范围、退镜观察情况及任何限制本次判断的因素。",
      "报告结论应记录医生实际观察结果，不能直接以“AI 未检出”替代“未见异常”。",
    ],
    nextSteps: [
      "后续安排根据检查指征、症状、既往史、家族史和本次检查质量由医生综合决定。",
      "临床风险与影像结果不一致时，优先补充资料或进行针对性复核，而非仅依赖模型阴性结果。",
    ],
    informationGaps: uniqueNonEmpty([...informationGaps, "完整检查范围与质量记录", "检查指征、症状、既往史和家族史"], 8),
  };
};

const buildReviewDraftHtml = (input: {
  patient: string;
  examId: string;
  examType: string;
  examDate: string;
  review: PrototypeReview;
  hasImageAnalysis: boolean;
  hasOcrAnalysis: boolean;
  hasVideoReview: boolean;
  imageAnalysis?: ImageAnalysis | null;
  ocrAnalysis?: OcrAnalysis | null;
  caseReport?: CompetitionReportDraftPrefill | null;
  caseStructuredLesions?: DoctorStructuredLesion[];
  externalAi?: { content: string; source: string; adopted: boolean } | null;
}): string => {
  const safe = escapeReportHtml;
  const resultLabels: Record<DoctorResult, string> = {
    not_documented: "待医生确认",
    true_polyp: "疑似息肉，待医生确认",
    false_positive: "未见明确息肉证据，待医生确认",
    no_abnormality: "未见明确异常，待医生确认",
    uncertain: "结果不确定，建议补充资料",
  };
  const guidance = buildDraftReviewGuidance(
    input.imageAnalysis,
    input.review,
    input.hasOcrAnalysis,
    input.hasVideoReview,
  );
  const ocrAdvice = input.ocrAnalysis?.advice_sections;
  const recommendationItems = uniqueNonEmpty([
    ...input.review.recommendations,
    ...(input.caseReport?.recommendations || []),
    ...(input.ocrAnalysis?.suggestions || []),
    ...(ocrAdvice?.attention || []),
    ...(ocrAdvice?.procedure || []),
    ...(ocrAdvice?.followup || []),
    ...guidance.nextSteps,
  ], 14);
  const sourceLabel = [
    input.hasImageAnalysis ? "本地图像 AI" : "",
    input.hasOcrAnalysis ? "报告 OCR 与规则" : "",
    input.hasVideoReview ? "视频关键帧与资料标签" : "",
  ].filter(Boolean).join(" + ") || "待补充分析资料";
  const aiGeneratedConclusion = isAiPrefilledText(input.review.conclusion) || Boolean(input.externalAi?.adopted);
  const conclusionTitle = aiGeneratedConclusion ? "AI 初步分析结论（待医生确认）" : "医生复核结论草稿";
  const conclusionStatus = input.review.doctorResult === "not_documented" && aiGeneratedConclusion
    ? "AI 初步倾向，待医生确认"
    : resultLabels[input.review.doctorResult];
  const conclusion = reportVisibleReviewText(input.review.conclusion) || "AI 尚未形成可用结论，请医生结合原始资料复核。";
  const evidence = reportVisibleReviewText(input.review.note) || "暂无充分复核依据。";
  const disposition = uniqueNonEmpty([
    input.review.dispositionAdvice,
    input.caseReport?.dispositionAdvice,
    ...guidance.nextSteps.slice(0, 2),
  ], 2).join("\n") || "请结合临床表现、既往史及必要检查，由消化专科医生确定后续安排。";
  const riskLabels: Record<"low" | "review" | "high", string> = { low: "低优先", review: "待复核", high: "高优先" };
  const analysisStatusLabels: Record<ImageAnalysis["status"], string> = {
    completed: "已完成候选区域分析",
    no_clear_finding: "未记录明确候选区域",
    quality_insufficient: "影像质量不足",
  };
  const imageFindings = input.imageAnalysis?.status === "quality_insufficient" ? [] : input.imageAnalysis?.findings || [];
  const modelNames = uniqueNonEmpty([
    ...imageFindings.flatMap((finding) => finding.source_models || []),
    ...(input.imageAnalysis?.model_versions || []).map((model) => model.name),
  ], 8);
  const maxConfidence = imageFindings.length
    ? Math.max(...imageFindings.map((finding) => finding.confidence))
    : null;
  const sourceCoverageSection = `<section class="section"><h2>本次资料与证据覆盖</h2><table class="evidence-table"><thead><tr><th>证据类型</th><th>状态</th><th>本报告中的用途</th></tr></thead><tbody><tr><td>本地图像 AI</td><td>${input.hasImageAnalysis ? "已完成" : "未提供"}</td><td>${input.hasImageAnalysis ? "定位候选区域并排序复核重点" : "不作图像病灶提示"}</td></tr><tr><td>报告 OCR / 规则</td><td>${input.hasOcrAnalysis ? "已完成" : "未提供"}</td><td>${input.hasOcrAnalysis ? "提取原报告所见、诊断和原始建议" : "不推测报告文字"}</td></tr><tr><td>连续视频 / 关键帧</td><td>${input.hasVideoReview ? "已关联" : "未关联"}</td><td>${input.hasVideoReview ? "辅助核对候选区域的持续性" : "当前结论限于现有静态资料"}</td></tr><tr><td>医生复核</td><td>${input.review.doctorResult === "not_documented" ? "待完成" : "已有草稿"}</td><td>确认或排除 AI 候选并形成最终医学记录</td></tr></tbody></table></section>`;
  const imageEvidenceSection = input.imageAnalysis ? `<section class="section"><h2>图像 AI 量化证据</h2><div class="metric-grid"><div><span>分析状态</span><strong>${safe(analysisStatusLabels[input.imageAnalysis.status])}</strong></div><div><span>候选区域</span><strong>${imageFindings.length} 个</strong></div><div><span>最高参考可信度</span><strong>${maxConfidence == null ? "不适用" : `${(maxConfidence * 100).toFixed(1)}%`}</strong></div><div><span>参与证据模型</span><strong>${modelNames.length} 个</strong></div></div>${imageFindings.length ? `<table class="evidence-table finding-table"><thead><tr><th>序号</th><th>候选类别</th><th>可信度</th><th>复核优先级</th><th>证据模型</th></tr></thead><tbody>${imageFindings.map((finding, index) => `<tr><td>${index + 1}</td><td>${safe(finding.label)}</td><td>${(finding.confidence * 100).toFixed(1)}%</td><td>${safe(riskLabels[finding.risk_level])}</td><td>${safe((finding.source_models || []).join("、") || "未记录")}</td></tr>`).join("")}</tbody></table>` : `<div class="box">${input.imageAnalysis.status === "quality_insufficient" ? "当前画面未执行稳定病灶判断，应先补充质量合格的原始影像。" : "已分析画面中未记录明确候选区域；这不等同于排除模型覆盖范围外或未充分观察区域的病变。"}</div>`}<p class="quality-note">可信度表示模型对候选区域的参考分数，不代表病理性质、恶性概率或治疗指征。</p></section>` : "";
  const ocrStructured = input.ocrAnalysis?.structured;
  const ocrRows = uniqueNonEmpty([
    ocrStructured?.exam_type ? `检查项目：${ocrStructured.exam_type}` : "",
    ocrStructured?.findings_text ? `检查所见：${ocrStructured.findings_text}` : "",
    ocrStructured?.diagnosis_text ? `诊断意见：${ocrStructured.diagnosis_text}` : "",
    ocrStructured?.pathology_result ? `病理结果：${ocrStructured.pathology_result}` : "",
    ocrStructured?.hp_result ? `幽门螺杆菌：${ocrStructured.hp_result}` : "",
    ocrStructured?.original_recommendation ? `原始建议：${ocrStructured.original_recommendation}` : "",
  ], 8);
  const ocrEvidenceSection = input.ocrAnalysis ? `<section class="section"><h2>原报告 OCR 结构化摘要</h2>${ocrRows.length ? `<div class="source-record">${ocrRows.map((item) => `<p>${safe(item)}</p>`).join("")}</div>` : '<div class="box">OCR 已运行，但未提取到可可靠展示的临床字段；请核对原报告文字区或人工修订 OCR 原文。</div>'}<p class="quality-note">以上内容来自原报告 OCR/人工修订字段，系统不将其改写为新的确诊结论。</p></section>` : "";
  const caseFindings = uniqueNonEmpty(input.caseReport?.findings || [], 8);
  const caseImpression = uniqueNonEmpty([
    ...(input.caseReport?.impression || []),
    ...(input.caseReport?.differentialConsiderations || []),
  ], 5);
  const caseInformationGaps = uniqueNonEmpty(input.caseReport?.informationGaps || [], 4);
  const caseLesions = input.caseStructuredLesions || [];
  const caseEvidenceSection = input.caseReport ? `<section class="section"><h2>资料结构化所见</h2>${caseFindings.length ? `<ul class="list">${caseFindings.map((item) => `<li>${safe(item)}</li>`).join("")}</ul>` : '<div class="box">当前资料未形成可展示的结构化所见。</div>'}${caseImpression.length ? `<h3>初步印象与鉴别要点</h3><ul class="list">${caseImpression.map((item) => `<li>${safe(item)}</li>`).join("")}</ul>` : ""}</section>` : "";
  const lesionSection = caseLesions.length ? `<section class="section"><h2>结构化病灶草稿</h2><div class="lesion-grid">${caseLesions.map((lesion, index) => {
    const facts = uniqueNonEmpty([
      lesion.location ? `部位：${lesion.location}` : "",
      lesion.count ? `数量：${lesion.count}` : "",
      lesion.max_diameter ? `最大径：${lesion.max_diameter}` : "",
      lesion.morphology_description ? `形态：${lesion.morphology_description}` : "",
      lesion.handling ? `复核方向：${lesion.handling}` : "",
    ], 6);
    return `<article class="lesion"><strong>病灶 ${index + 1}</strong>${facts.length ? `<ul>${facts.map((item) => `<li>${safe(item)}</li>`).join("")}</ul>` : "<p>仅建立候选记录，暂无可可靠预填的结构化字段。</p>"}</article>`;
  }).join("")}</div></section>` : "";
  const detailedInformationGaps = uniqueNonEmpty([...caseInformationGaps, ...guidance.informationGaps], 10);
  const informationGapSection = detailedInformationGaps.length ? `<section class="section"><h2>仍需医生补充</h2><ul class="list gap-list">${detailedInformationGaps.map((item) => `<li>${safe(item)}</li>`).join("")}</ul></section>` : "";
  const guidanceSection = `<section class="section guidance"><h2>病例专属医生复核清单</h2><div class="box guidance-summary">${safe(guidance.summary)}</div><h3>影像真实性与病灶核对</h3><ul class="list">${guidance.verification.map((item) => `<li>${safe(item)}</li>`).join("")}</ul><h3>建议补全的检查记录</h3><ul class="list">${guidance.documentation.map((item) => `<li>${safe(item)}</li>`).join("")}</ul><h3>后续处置讨论路径</h3><ul class="list">${guidance.nextSteps.map((item) => `<li>${safe(item)}</li>`).join("")}</ul></section>`;
  const externalAiSection = input.externalAi?.content.trim() ? `<section class="section"><h2>智能辅助整合意见</h2><div class="ai-meta">病例专属智能整理已完成 · ${input.externalAi.adopted ? "已引用到待确认草稿" : "只读参考，尚未采用"}</div><div class="box ai-box">${safe(cloudAiDraftForPresentation(input.externalAi.content))}</div></section>` : `<section class="section"><h2>智能辅助整合意见</h2><div class="box ai-box"><strong>${safe(guidance.summary)}</strong>\n\n${guidance.nextSteps.slice(0, 3).map((item, index) => `${index + 1}. ${item}`).join("\n")}</div><p class="quality-note">本段由本地模型结果、OCR/视频状态和结构化规则自动整理；若调用已配置的智能服务，病例专属文字会在医生确认后纳入草稿。</p></section>`;
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
    *{box-sizing:border-box}body{margin:0;background:#eef2f5;color:#17202a;font-family:"Microsoft YaHei","PingFang SC",sans-serif}.page{width:min(940px,100%);min-height:100vh;margin:0 auto;background:#fff;padding:44px 52px}.top{display:flex;justify-content:space-between;gap:24px;border-bottom:3px solid #167a8b;padding-bottom:20px}.brand{font-size:22px;font-weight:700}.sub{margin-top:7px;color:#64748b;font-size:13px}.badge{align-self:flex-start;border:1px solid #d97706;background:#fff7ed;color:#b45309;padding:7px 12px;border-radius:6px;font-size:12px;font-weight:700}.meta{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0;border:1px solid #d7dee5;margin-top:24px}.meta div{padding:11px 14px;border-bottom:1px solid #e5e9ee}.meta div:nth-child(odd){border-right:1px solid #e5e9ee}.meta div:nth-last-child(-n+2){border-bottom:0}.k{color:#64748b;font-size:12px}.v{margin-top:4px;font-size:14px;font-weight:600}.section{margin-top:25px}.section h2{margin:0 0 10px;font-size:16px;color:#0f5967}.section h3{margin:17px 0 8px;font-size:14px;color:#334155}.box{border-left:3px solid #22b8cf;background:#f5fbfc;padding:13px 15px;white-space:pre-wrap;font-size:14px;line-height:1.75}.guidance{border:1px solid #c8dde3;background:#f9fcfd;padding:0 18px 18px}.guidance-summary{font-weight:700}.ai-box{border-left-color:#168ea0}.ai-meta,.quality-note{margin:8px 0;color:#64748b;font-size:11px;line-height:1.65}.list{margin:0;padding-left:21px;line-height:1.8;font-size:14px}.lesion-grid,.metric-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.lesion,.metric-grid>div{border:1px solid #d7dee5;background:#fafcfd;padding:12px 14px}.metric-grid span{display:block;color:#64748b;font-size:11px}.metric-grid strong{display:block;margin-top:5px;font-size:14px;color:#17202a}.evidence-table{width:100%;border-collapse:collapse;font-size:13px}.evidence-table th{background:#edf6f8;color:#0f5967;text-align:left;font-weight:700}.evidence-table th,.evidence-table td{border:1px solid #d7dee5;padding:9px 10px;vertical-align:top}.source-record{border:1px solid #d7dee5;background:#fafcfd;padding:6px 14px}.source-record p{margin:8px 0;line-height:1.7}.lesion strong{color:#0f5967}.lesion ul{margin:7px 0 0;padding-left:18px;font-size:13px;line-height:1.7}.lesion p{margin:7px 0 0;color:#64748b;font-size:13px}.gap-list{color:#64748b}.notice{margin-top:30px;border:1px solid #f0b44d;background:#fffbeb;padding:13px 15px;color:#854d0e;font-size:12px;line-height:1.7}.footer{margin-top:32px;padding-top:16px;border-top:1px solid #d7dee5;color:#64748b;font-size:11px;display:flex;justify-content:space-between;gap:20px}@media(max-width:680px){.page{padding:26px 22px}.lesion-grid,.metric-grid{grid-template-columns:1fr}.finding-table th:nth-child(5),.finding-table td:nth-child(5){display:none}}
  </style></head><body><main class="page"><header class="top"><div><div class="brand">消化内镜 AI 辅助分析报告</div><div class="sub">医学 AI 肠道工作站 · 医生复核工作底稿</div></div><div class="badge">${aiGeneratedConclusion ? "AI 已初判 · 待医生确认" : "待医生复核 · 非正式报告"}</div></header><section class="meta"><div><div class="k">患者</div><div class="v">${safe(input.patient)}</div></div><div><div class="k">检查编号</div><div class="v">${safe(input.examId)}</div></div><div><div class="k">检查项目</div><div class="v">${safe(input.examType)}</div></div><div><div class="k">检查日期</div><div class="v">${safe(input.examDate)}</div></div></section><section class="section"><h2>${safe(conclusionTitle)}</h2><div class="box"><strong>${safe(conclusionStatus)}</strong>\n${safe(conclusion)}</div></section>${sourceCoverageSection}${imageEvidenceSection}${ocrEvidenceSection}<section class="section"><h2>本地证据综合说明</h2><div class="box">资料来源：${safe(sourceLabel)}\n${safe(evidence)}</div></section>${caseEvidenceSection}${lesionSection}${externalAiSection}${guidanceSection}<section class="section"><h2>建议医生复核事项</h2><ul class="list">${recommendationItems.map((item) => `<li>${safe(item)}</li>`).join("")}</ul></section><section class="section"><h2>后续安排建议</h2><div class="box">${safe(disposition)}</div></section>${informationGapSection}<div class="notice">AI结果仅供医生复核参考，不作为独立诊断结论。本页为自动生成的待复核工作底稿，不能替代医生签署的正式医学文书，也不用于患者自行用药或手术决策。</div><footer class="footer"><span>生成时间：${safe(new Date().toLocaleString("zh-CN"))}</span><span>医生确认：________________</span></footer></main></body></html>`;
};

const buildAiReviewPrefill = (
  previous: PrototypeReview,
  currentImage: ImageAnalysis | null,
  currentOcr: OcrAnalysis | null,
  replaceExistingAiDraft = false,
  doctorEditedFields: ReadonlySet<EditableReviewField> = new Set(),
): PrototypeReview => {
  const readableImageFindings = currentImage?.status === "quality_insufficient" ? [] : currentImage?.findings || [];
  const polypFindings = readableImageFindings.filter((finding) => finding.label === "疑似息肉区域");
  // Detection boxes are not diagnoses. Keep low-confidence candidates in the
  // evidence trail, but do not turn them into editable lesions by default.
  const structuralPolypFindings = polypFindings.filter((finding) => finding.confidence >= 0.45 || finding.risk_level === "high");
  const lowConfidencePolypFindings = polypFindings.filter((finding) => !structuralPolypFindings.includes(finding));
  const obstructionFindings = readableImageFindings.filter((finding) => finding.label === "残渣、泡沫或遮挡区域");
  const ocrConfidence = currentOcr ? assessOcrClinicalConfidence(currentOcr) : { clinicalUsable: true, adviceUsable: true, reasons: [] };
  const narrativeLowConfidence = !ocrConfidence.clinicalUsable;
  const adviceLowConfidence = !ocrConfidence.adviceUsable;
  const positivePolypFacts = narrativeLowConfidence ? [] : (currentOcr?.clinical_facts || []).filter((fact) => fact.polarity === "positive" && fact.entity.includes("息肉"));
  const reliableOcrDiagnosis = narrativeLowConfidence ? "" : currentOcr?.structured.diagnosis_text?.trim() || "";
  const imageSummary = currentImage ? [
    structuralPolypFindings.length ? `图像模型在当前适用范围内提示 ${structuralPolypFindings.length} 个达到结构化预填阈值的息肉候选区域，最高置信度 ${Math.round(Math.max(...structuralPolypFindings.map((finding) => finding.confidence)) * 100)}%，需由医生逐一核对原图。` : "",
    lowConfidencePolypFindings.length ? `${lowConfidencePolypFindings.length} 个低可信候选仅保留在 AI 复核列表，不自动作为结构化病灶；应优先排除反光、皱襞、残渣或局部遮挡。` : "",
    obstructionFindings.length ? `图像模型同时提示 ${obstructionFindings.length} 处残渣、泡沫或遮挡相关区域，需先核对清洁度和可视性。` : "",
    !polypFindings.length && !obstructionFindings.length && currentImage.status === "no_clear_finding" ? "当前图片未达到息肉或残渣模型提示阈值；这只表示模型适用范围内未见明确目标，不能排除其他病变。" : "",
    currentImage.status === "quality_insufficient" ? "当前图片质量不足，AI 不形成病变初判，建议补充清晰、完整且无遮挡的原图。" : "",
  ].filter(Boolean).join("\n") : "";
  const ocrSummary = uniqueNonEmpty([
    narrativeLowConfidence ? "OCR 的检查所见或诊断意见低于质量门槛，未写入疾病初判；请医生核对原文。" : "",
    !narrativeLowConfidence && currentOcr?.structured.findings_text ? `报告所见：${currentOcr.structured.findings_text}` : "",
    !narrativeLowConfidence && currentOcr?.structured.diagnosis_text ? `报告诊断意见：${currentOcr.structured.diagnosis_text}` : "",
  ], 2).join("\n");
  const suspectedCondition = reliableOcrDiagnosis
    || (structuralPolypFindings.length ? "息肉候选倾向，待医生复核" : "")
    || (lowConfidencePolypFindings.length ? "仅见低可信息肉候选，暂不形成结构化病灶" : "")
    || (obstructionFindings.length ? "残渣、泡沫或遮挡影响观察" : "")
    || (currentImage?.status === "quality_insufficient" ? "图像质量不足，暂不判读" : "")
    || (currentImage?.status === "no_clear_finding" ? "模型适用范围内未见明确目标" : "")
    || "资料不足，待医生核对";
  const highestPolypConfidence = structuralPolypFindings.length ? Math.max(...structuralPolypFindings.map((finding) => finding.confidence)) : 0;
  const polypPriority = structuralPolypFindings.some((finding) => finding.risk_level === "high") ? "高" : structuralPolypFindings.some((finding) => finding.risk_level === "review") ? "中" : "低";
  const modelSources = uniqueNonEmpty(structuralPolypFindings.flatMap((finding) => finding.source_models), 4).join("、") || "本地图像模型";
  const clinicalConclusion = [
    reliableOcrDiagnosis ? `报告文字提取的诊断意见为“${reliableOcrDiagnosis}”，需由医生核对原报告原文。` : "",
    structuralPolypFindings.length ? `AI 初步倾向：本次图像存在 ${structuralPolypFindings.length} 处息肉性隆起候选，最高置信度 ${Math.round(highestPolypConfidence * 100)}%，复核优先级为${polypPriority}。该倾向只反映当前模型的候选定位，不等同于病理、良恶性或最终诊断。` : "",
    !structuralPolypFindings.length && lowConfidencePolypFindings.length ? `AI 初步倾向：仅检出 ${lowConfidencePolypFindings.length} 处低可信息肉候选，尚不足以形成结构化病灶；建议先排除反光、皱襞、残渣或局部遮挡。` : "",
    !polypFindings.length && obstructionFindings.length ? `当前未形成息肉候选；图像 AI 提示 ${obstructionFindings.length} 处残渣、泡沫或遮挡相关区域，可视性可能影响判读。` : "",
    !polypFindings.length && !obstructionFindings.length && currentImage?.status === "no_clear_finding" ? "当前图像在模型适用范围内未检出明确候选区域；该阴性结果不能排除模型能力范围外病变，仍需完整阅片。" : "",
    currentImage?.status === "quality_insufficient" ? "当前图像质量未达到可判读要求，本次不形成病灶初判；建议补充清晰、完整、无遮挡的原始图像。" : "",
    !currentImage && !currentOcr ? "尚未获得可用于形成初步结论的图像或报告证据。" : "",
  ].filter(Boolean).join("\n\n");
  const reviewEvidence = [
    structuralPolypFindings.length ? `图像 AI 依据：达到结构化预填阈值的候选区域 ${structuralPolypFindings.map((finding, index) => `${index + 1}（${Math.round(finding.confidence * 100)}%）`).join("、")}；参与模型：${modelSources}。` : "",
    lowConfidencePolypFindings.length ? `低可信候选：${lowConfidencePolypFindings.map((finding, index) => `${index + 1}（${Math.round(finding.confidence * 100)}%）`).join("、")}；未写入结构化病灶，需先排除影像干扰。` : "",
    obstructionFindings.length ? `图像质量提示：检出 ${obstructionFindings.length} 处遮挡相关候选，需先确认清洁度、反光和可视性。` : "",
    ocrSummary ? `报告 OCR 依据：${ocrSummary}` : "",
    polypFindings.length ? "复核重点：逐一核对候选区是否为真实隆起性病变，补录解剖部位、最大径、表面形态、NBI/染色表现及病理/处置结果。" : "",
    currentImage ? "能力边界：当前图像模型用于息肉候选与遮挡复核，不提供毫米测量、形态分型、良恶性判断、用药或手术决定。" : "证据边界：当前草稿仅依据报告 OCR 与规则结果，未包含图像模型判断。",
  ].filter(Boolean).join("\n\n");
  const recommendations = uniqueNonEmpty([
    ...(!adviceLowConfidence ? currentOcr?.advice_sections?.suggestions || [] : []),
    ...(!adviceLowConfidence ? currentOcr?.advice_sections?.followup || [] : []),
    ...(!adviceLowConfidence ? currentOcr?.suggestions || [] : []),
    !adviceLowConfidence ? currentOcr?.structured.original_recommendation : "",
    adviceLowConfidence ? "OCR 临床文字可信度不足，本次不自动采用疾病规则建议；请核对或修订原文后重新分析。" : "",
    structuralPolypFindings.length ? "建议医生逐一核对达到阈值的标注区域，并结合白光/NBI、大小、形态及病理结果决定后续处理。" : "",
    lowConfidencePolypFindings.length ? "低可信候选不建议直接计入病灶数；请在原图及相邻帧中复核后再决定是否记录。" : "",
    obstructionFindings.length ? "建议冲洗或补充清晰图像后复核，避免将残渣、泡沫或遮挡误认为病灶。" : "",
    currentImage?.status === "no_clear_finding" ? "仍需完整阅片；当前阴性模型结果不能排除模型适用范围外病变。" : "",
    currentImage?.status === "quality_insufficient" ? "请重新上传清晰、完整且无遮挡的内镜原图。" : "",
  ], 8);
  const ocrLesions: DoctorStructuredLesion[] = positivePolypFacts.slice(0, 10).map((fact) => ({
    location: fact.location || "",
    count: fact.count_value ?? null,
    max_diameter: fact.max_size_mm ? `${fact.max_size_mm} mm` : "",
    morphology_description: "",
    doctor_assessment: `OCR 结构化提取：${fact.entity}，待医生核对原始报告。`,
    handling: fact.disposition || "",
  }));
  const imageLesions: DoctorStructuredLesion[] = structuralPolypFindings.slice(0, 10).map((finding, index) => {
    const priority = finding.risk_level === "high" ? "高" : finding.risk_level === "review" ? "中" : "低";
    return {
      location: "",
      count: 1,
      max_diameter: "",
      morphology_description: "",
      doctor_assessment: `AI 候选区域 ${index + 1}，复核优先级${priority}，置信度 ${Math.round(finding.confidence * 100)}%；待医生确认或排除。`,
      handling: "",
    };
  });
  const extractedLesions = ocrLesions.length ? ocrLesions : imageLesions;
  const combinedEvidence = [imageSummary, ocrSummary].filter(Boolean).join("\n") || "当前资料未形成可采用的结构化证据，请医生核对原始资料。";
  const replaceConclusion = !doctorEditedFields.has("conclusion") && (replaceExistingAiDraft || !previous.conclusion.trim() || isAiPrefilledText(previous.conclusion));
  const replaceNote = !doctorEditedFields.has("note") && (replaceExistingAiDraft || !previous.note.trim() || isAiPrefilledText(previous.note));
  const replaceStructured = !doctorEditedFields.has("structuredLesions") && (replaceExistingAiDraft || previous.structuredLesions.length === 0 || isAiPrefilledText(previous.conclusion));
  const procedureAdvice = uniqueNonEmpty([
    ...(!adviceLowConfidence ? currentOcr?.advice_sections?.procedure || [] : []),
    structuralPolypFindings.length ? "处置方向由医生结合病灶大小、形态、部位及病理结果决定；AI 不直接判断用药或手术。" : "",
    obstructionFindings.length ? "先改善清洁度和可视性，再由医生决定是否需要补充检查。" : "",
    currentImage?.status === "quality_insufficient" ? "补充可判读资料后再决定处置方向。" : "",
  ], 3).join("；");

  return {
    ...previous,
    conclusion: replaceConclusion ? `${AI_PREFILL_MARKER}\n${clinicalConclusion || `初步复核方向：${suspectedCondition}。`}` : previous.conclusion,
    note: replaceNote ? `${AI_EVIDENCE_MARKER}\n${reviewEvidence || combinedEvidence}` : previous.note,
    recommendations: doctorEditedFields.has("recommendations")
      ? previous.recommendations
      : previous.recommendations.some((item) => item.trim()) && !replaceExistingAiDraft
      ? uniqueNonEmpty([...previous.recommendations, ...recommendations], 12)
      : recommendations,
    dispositionAdvice: doctorEditedFields.has("dispositionAdvice") || (previous.dispositionAdvice.trim() && !replaceExistingAiDraft) ? previous.dispositionAdvice : procedureAdvice,
    structuredLesions: replaceStructured && extractedLesions.length ? extractedLesions : previous.structuredLesions,
    stashed: false,
  };
};

function App() {
  const api = useMemo(() => new LocalApiClient(), []);
  const desktopRuntime = useMemo(() => isWorkstationRuntime(), []);
  const [selectedId, setSelectedId] = useState(() => desktopRuntime ? "" : cases[0].id);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<CaseStatus | "全部">("全部");
  const [caseScope, setCaseScope] = useState<"active" | "history">("active");
  const [tab, setTab] = useState<InspectorTab>("ai");
  const [overlay, setOverlay] = useState(true);
  const [presentationMode, setPresentationMode] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [imageOffset, setImageOffset] = useState({ x: 0, y: 0 });
  const [focusedFindingId, setFocusedFindingId] = useState<string | null>(null);
  const [frame, setFrame] = useState(42);
  const [playing, setPlaying] = useState(false);
  const [videoInspection, setVideoInspection] = useState<VideoInspection | null>(null);
  const [videoState, setVideoState] = useState<"idle" | "loading" | "ready" | "failed">("idle");
  const [videoMessage, setVideoMessage] = useState("");
  const [videoPositionMs, setVideoPositionMs] = useState(0);
  const [videoPlaybackReady, setVideoPlaybackReady] = useState(false);
  const [videoPlaybackRate, setVideoPlaybackRate] = useState(1);
  const [selectedVideoKeyframeId, setSelectedVideoKeyframeId] = useState<string | null>(null);
  const [selectedVideoSegmentId, setSelectedVideoSegmentId] = useState<string | null>(null);
  const [videoReviewForm, setVideoReviewForm] = useState<VideoReviewForm>({ label: "suspected_polyp", decision: "pending", note: "", reviewedBy: "", trainingCandidate: false });
  const [videoReviewSaving, setVideoReviewSaving] = useState(false);
  const [videoAnalysis, setVideoAnalysis] = useState<VideoAnalysisView>(initialVideoAnalysis);
  const [candidateQcForm, setCandidateQcForm] = useState({ qcBy: "", qcNote: "", datasetVersion: "dataset-v1" });
  const [candidateQcBusyId, setCandidateQcBusyId] = useState<string | null>(null);
  const [candidateExporting, setCandidateExporting] = useState(false);
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const [rightCollapsed, setRightCollapsed] = useState(false);
  const [leftWidth, setLeftWidth] = useState(280);
  const [rightWidth, setRightWidth] = useState(372);
  const [compactAnalysisOpen, setCompactAnalysisOpen] = useState(false);
  const [reviews, setReviews] = useState<Record<string, PrototypeReview>>({});
  const [localReviewForm, setLocalReviewForm] = useState<PrototypeReview>(emptyReviewForm);
  const [imageTrainingCandidate, setImageTrainingCandidate] = useState(false);
  const [reviewFormBinding, setReviewFormBinding] = useState<ReviewFormBinding | null>(null);
  const [reviewSaving, setReviewSaving] = useState(false);
  const [reviewSigning, setReviewSigning] = useState(false);
  const [reviewSignOpen, setReviewSignOpen] = useState(false);
  const [finishCaseOpen, setFinishCaseOpen] = useState(false);
  const [generatedReport, setGeneratedReport] = useState<GeneratedReport | null>(null);
  const [reportFormat, setReportFormat] = useState<ReportFormat>("pdf");
  const [reportWorkspaceOpen, setReportWorkspaceOpen] = useState(false);
  const [reportGenerating, setReportGenerating] = useState(false);
  const [reportReconstructionId, setReportReconstructionId] = useState("");
  const [reportReconstructionConfirmed, setReportReconstructionConfirmed] = useState(false);
  const [fusionConfirmation, setFusionConfirmation] = useState<FusionConfirmation | null>(null);
  const [fusionConfirming, setFusionConfirming] = useState(false);
  const [historicalReportLoadingId, setHistoricalReportLoadingId] = useState<string | null>(null);
  const [serviceState, setServiceState] = useState<ServiceState>("offline");
  const [serviceMessage, setServiceMessage] = useState("尚未检查本地分析服务。");
  const [reconstructionMessage, setReconstructionMessage] = useState("等待本地三维能力检查。");
  const [reconstructionResult, setReconstructionResult] = useState<ReconstructionResult | null>(null);
  const [reconstructionTask, setReconstructionTask] = useState({ running: false, progress: 0, message: "" });
  const [reconstructionCancelRequested, setReconstructionCancelRequested] = useState(false);
  const [calibrationWizardOpen, setCalibrationWizardOpen] = useState(false);
  const [calibrationImagePaths, setCalibrationImagePaths] = useState<string[]>([]);
  const [calibrationForm, setCalibrationForm] = useState<CalibrationForm>({ deviceLabel: "", boardColumns: 9, boardRows: 6, squareSizeMm: 10, fieldOfViewDegrees: null, illuminationProfile: "unknown", opticalMetadataSource: "unknown" });
  const [calibrationTask, setCalibrationTask] = useState({ running: false, progress: 0, message: "" });
  const [calibrationResult, setCalibrationResult] = useState<CheckerboardCalibrationResult | null>(null);
  const [calibrationProfiles, setCalibrationProfiles] = useState<CalibrationProfileSummary[]>([]);
  const [selectedCalibrationProfileId, setSelectedCalibrationProfileId] = useState("");
  const [analysis, setAnalysis] = useState<LocalAnalysisView>(initialAnalysis);
  const [ocrAnalysis, setOcrAnalysis] = useState<LocalOcrView>(initialOcrAnalysis);
  const [correctedOcrText, setCorrectedOcrText] = useState("");
  const [historyResultView, setHistoryResultView] = useState<"ai" | "video" | "ocr">("ai");
  const [toast, setToast] = useState("");
  const [operationError, setOperationError] = useState<OperationError | null>(null);
  const [batchAnalysisOpen, setBatchAnalysisOpen] = useState(false);
  const [batchAnalysisMode, setBatchAnalysisMode] = useState<"analysis" | "learning">("analysis");
  const [importCenterOpen, setImportCenterOpen] = useState(false);
  const [batchAnalysisItems, setBatchAnalysisItems] = useState<BatchAnalysisItem[]>([]);
  const [batchAnalysisRunning, setBatchAnalysisRunning] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  const [medicalAssistantOpen, setMedicalAssistantOpen] = useState(false);
  const [cloudAiProvider, setCloudAiProvider] = useState<CloudAiProvider>("deepseek");
  const [cloudAiApiKey, setCloudAiApiKey] = useState("");
  const [cloudAiModel, setCloudAiModel] = useState("deepseek-v4-flash");
  const [cloudAiEndpoint, setCloudAiEndpoint] = useState("");
  const [cloudAiConnectionState, setCloudAiConnectionState] = useState<ApiConnectionState>("idle");
  const [cloudAiConnectionMessage, setCloudAiConnectionMessage] = useState("尚未测试连接。");
  const [cloudAiCredentialStored, setCloudAiCredentialStored] = useState(false);
  const [cloudAiCredentialBusy, setCloudAiCredentialBusy] = useState(false);
  const [cloudAiAssistBusy, setCloudAiAssistBusy] = useState(false);
  const [cloudAiDraftRestoring, setCloudAiDraftRestoring] = useState(false);
  const [cloudAiAssistProgress, setCloudAiAssistProgress] = useState<CloudAiAssistProgress | null>(null);
  const [cloudAiAssistDraft, setCloudAiAssistDraft] = useState<CloudAiDraft | null>(null);
  const [adoptedCloudAiDraftId, setAdoptedCloudAiDraftId] = useState("");
  const [cloudAiRejectedContextId, setCloudAiRejectedContextId] = useState("");
  const [cloudAiAssistError, setCloudAiAssistError] = useState("");
  const [cloudAiDispatch, setCloudAiDispatch] = useState<PendingCloudAiDispatch | null>(null);
  const cloudAiRequestSequence = useRef(0);
  const cloudAiActiveRequestId = useRef<string | null>(null);
  const cloudAiRequestInFlightRef = useRef(false);
  const cloudAiAdoptionInFlightRef = useRef(false);
  const cloudAiAutoFillRequestedRef = useRef(false);
  const cloudAiRestoreSequence = useRef(0);
  const cloudAiConnectionSequence = useRef(0);
  const cloudAiCredentialSequence = useRef(0);
  const cloudAiContextIdRef = useRef("");
  const [reconstructionOpen, setReconstructionOpen] = useState(false);
  const [imageSpatialOpen, setImageSpatialOpen] = useState(false);
  const [localPreview, setLocalPreview] = useState<LocalPreview | null>(null);
  const [caseImages, setCaseImages] = useState<CaseImageItem[]>([]);
  const [selectedCaseImageHash, setSelectedCaseImageHash] = useState("");
  const [competitionPrefill, setCompetitionPrefill] = useState<CompetitionCasePanelPrefill | null>(null);
  const [competitionNarrativeVariant, setCompetitionNarrativeVariant] = useState<CompetitionNarrativeVariant>("comprehensive");
  const [competitionNarrativeProgress, setCompetitionNarrativeProgress] = useState<CompetitionNarrativeProgress | null>(null);
  const competitionNarrativeSequence = useRef(0);
  const [temporaryImageSourcePath, setTemporaryImageSourcePath] = useState<string | null>(null);
  const [localCase, setLocalCase] = useState<LocalCaseDetail | null>(null);
  const [localCaseSummaries, setLocalCaseSummaries] = useState<LocalCaseSummary[]>([]);
  const [caseListState, setCaseListState] = useState<CaseListLoadState>(desktopRuntime ? "idle" : "ready");
  const [caseListMessage, setCaseListMessage] = useState(desktopRuntime ? "等待连接本地病例库。" : "预置病例已载入。");
  const [caseDetailState, setCaseDetailState] = useState<"idle" | "loading" | "ready" | "failed">("idle");
  const [caseDetailMessage, setCaseDetailMessage] = useState("");
  const [dragActive, setDragActive] = useState(false);
  const [caseDialogOpen, setCaseDialogOpen] = useState(false);
  const [standaloneCaseCreation, setStandaloneCaseCreation] = useState(false);
  const [pendingCaseAction, setPendingCaseAction] = useState<PendingCaseAction>(null);
  const [pendingWorkspaceAction, setPendingWorkspaceAction] = useState<PendingWorkspaceAction>(null);
  const [pendingArchiveCaseId, setPendingArchiveCaseId] = useState<string | null>(null);
  const [caseArchiveBusy, setCaseArchiveBusy] = useState(false);
  const [caseSaving, setCaseSaving] = useState(false);
  const [caseForm, setCaseForm] = useState(() => ({ examId: suggestedExamId(), patientId: "", examType: "消化内镜检查" }));
  const viewerRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const pollingController = useRef<AbortController | null>(null);
  const activeTaskId = useRef<string | null>(null);
  const activeTaskKind = useRef<"image" | "video" | "ocr" | "reconstruction" | null>(null);
  const reconstructionCancelRequestedRef = useRef(false);
  const calibrationSequence = useRef(0);
  const batchAnalysisSequence = useRef(0);
  const batchCancelRequested = useRef(false);
  const batchCurrentTaskId = useRef<string | null>(null);
  const analysisSequence = useRef(0);
  const caseSelectionSequence = useRef(0);
  const caseListSequence = useRef(0);
  const serviceCheckSequence = useRef(0);
  const reportGenerationSequence = useRef(0);
  const fusionConfirmationSequence = useRef(0);
  const historicalReportSequence = useRef(0);
  const filePickerSequence = useRef(0);
  const caseCreateSequence = useRef(0);
  const reviewSaveSequence = useRef(0);
  const reviewEditSequence = useRef(0);
  const videoReviewSaveSequence = useRef(0);
  const caseCreateInFlight = useRef<number | null>(null);
  const reviewSaveInFlight = useRef<number | null>(null);
  const videoReviewSaveInFlight = useRef<number | null>(null);
  const toastTimer = useRef<number | null>(null);
  const autoAnalysisSource = useRef("");
  const doctorEditedReviewFields = useRef<Set<EditableReviewField>>(new Set());

  useEffect(() => {
    setReportReconstructionId("");
    setReportReconstructionConfirmed(false);
    setImageTrainingCandidate(false);
  }, [localCase?.exam_id]);

  useEffect(() => {
    setSelectedVideoSegmentId(null);
  }, [videoInspection?.video_session_id]);

  const markReviewDirty = useCallback(<Field extends EditableReviewField,>(field: Field, value: PrototypeReview[Field]) => {
    if (localReviewForm[field] === value) return;
    doctorEditedReviewFields.current.add(field);
    reviewEditSequence.current += 1;
    reportGenerationSequence.current += 1;
    historicalReportSequence.current += 1;
    setReportGenerating(false);
    setHistoricalReportLoadingId(null);
    setGeneratedReport(null);
    setReviewSignOpen(false);
    setLocalReviewForm((previous) => ({ ...previous, [field]: value, stashed: false }));
  }, [localReviewForm]);

  const applyAiReviewPrefill = useCallback((overrides?: { image?: ImageAnalysis | null; ocr?: OcrAnalysis | null; replaceExistingAiDraft?: boolean; automatic?: boolean }) => {
    const currentImage = overrides && "image" in overrides ? overrides.image || null : localCase
      ? (analysis.result?.persistence?.exam_id === localCase.exam_id ? analysis.result : localCase.ai_analysis)
      : analysis.result;
    const currentOcr = overrides && "ocr" in overrides ? overrides.ocr || null : localCase
      ? (ocrAnalysis.result?.persistence?.exam_id === localCase.exam_id ? ocrAnalysis.result : localCase.ocr_analysis)
      : ocrAnalysis.result;
    if (!currentImage && !currentOcr) {
      setToast("当前没有可用于预填的本地图像或 OCR 分析结果。");
      return;
    }

    reviewEditSequence.current += 1;
    reportGenerationSequence.current += 1;
    historicalReportSequence.current += 1;
    setReportGenerating(false);
    setHistoricalReportLoadingId(null);
    setGeneratedReport(null);
    setReviewSignOpen(false);
    setLocalReviewForm((previous) => buildAiReviewPrefill(previous, currentImage || null, currentOcr || null, overrides?.replaceExistingAiDraft, doctorEditedReviewFields.current));
    setToast(overrides?.automatic
      ? "AI 已自动填写复核草稿；请在“医生复核”页核对、修改并保存。"
      : "已根据最新本地图像、OCR 与规则结果补全草稿；请由医生核对并修改。 ");
  }, [analysis.result, localCase, ocrAnalysis.result]);

  const current = cases.find((item) => item.id === selectedId) ?? cases[0];
  const currentReview = reviews[current.id] ?? emptyReviewForm();
  const sourceMode = localPreview ? localPreview.kind : "prototype";
  const localAnalysisState = sourceMode === "report" ? ocrAnalysis.state : sourceMode === "video" ? videoAnalysis.state : analysis.state;
  const localSource = sourceMode !== "prototype";
  const competitionImageMedia = competitionPrefill?.casePackage.media.find((media) => media.kind === "image");
  const competitionVideoMedia = competitionPrefill?.casePackage.media.find((media) => media.kind === "video");
  const competitionImageUrl = competitionImageMedia?.fileNames[0]
    ? `/image-3d-demo/images/${encodeURIComponent(competitionImageMedia.fileNames[0])}`
    : competitionVideoMedia?.uuids[0]
      ? `/image-3d-demo/images/video_keyframe_${competitionVideoMedia.uuids[0]}.jpg`
    : "";
  const visualImage = sourceMode === "report" && competitionImageUrl
    ? competitionImageUrl
    : localPreview?.assetUrl ?? (desktopRuntime ? "" : current.demoImage);
  const visualLabel = localPreview?.label ?? (desktopRuntime ? "请选择左侧本地病例或导入资料" : current.demoImageLabel);
  const isTemporaryImageAnalysis = sourceMode === "image" && temporaryImageSourcePath === localPreview?.sourcePath;
  const activeVideoFrame = useMemo(() => {
    const result = videoAnalysis.result;
    if (sourceMode !== "video" || !result?.frames.length) return null;
    const nearest = result.frames.reduce((best, item) => (
      Math.abs(item.timestamp_ms - videoPositionMs) < Math.abs(best.timestamp_ms - videoPositionMs) ? item : best
    ));
    const tolerance = Math.max(350, 900 / Math.max(0.2, result.target_sample_fps));
    return Math.abs(nearest.timestamp_ms - videoPositionMs) <= tolerance ? nearest : null;
  }, [sourceMode, videoAnalysis.result, videoPositionMs]);
  const visualFindings: WorkstationFinding[] = sourceMode === "image"
    ? (analysis.result?.findings.map(presentFinding) ?? [])
    : sourceMode === "video"
      ? (activeVideoFrame?.findings.map(presentFinding) ?? [])
    : sourceMode === "history" ? (localCase?.ai_analysis?.findings.map(presentFinding) ?? [])
    : sourceMode === "report" && competitionImageUrl
      ? (competitionPrefill?.ai.findings.map(presentReviewedFinding) ?? [])
    : sourceMode === "prototype" ? current.demoFindings : [];
  // A selected history case can be loaded before its original image preview is
  // restored. Case identity must therefore come from the persisted case first.
  const displayedPatient = competitionPrefill?.caseInfo.patientDisplayName
    || localCase?.patient_display_name
    || (localPreview ? "未绑定病例" : desktopRuntime ? "未选择病例" : current.patient);
  const displayedExamId = competitionPrefill?.caseInfo.examId
    || localCase?.exam_id
    || (localPreview ? "LOCAL-PREVIEW" : desktopRuntime ? "—" : current.id);
  const hasDraftSource = !isTemporaryImageAnalysis && Boolean(competitionPrefill || analysis.result || videoAnalysis.result?.segments.length || ocrAnalysis.result || localCase?.ai_analysis || localCase?.ocr_analysis || localReviewForm.conclusion.trim() || localReviewForm.note.trim());
  const caseAnalysisBusy = ["preparing", "running"].includes(analysis.state) || ["preparing", "running"].includes(videoAnalysis.state) || ["preparing", "running"].includes(ocrAnalysis.state);
  const localAiRunId = caseAnalysisBusy
    ? null
    : analysis.result?.persistence?.ai_run_id || (sourceMode !== "image" ? localCase?.ai_analysis?.persistence?.ai_run_id : null) || null;
  const localOcrDocumentId = caseAnalysisBusy
    ? null
    : ocrAnalysis.result?.persistence?.ocr_document_id || (sourceMode !== "report" ? localCase?.ocr_analysis?.persistence?.ocr_document_id : null) || null;

  const sidebarCases: CaseListRecord[] = desktopRuntime ? localCaseSummaries.map((item) => ({
    id: item.exam_id,
    patient: item.patient_display_name,
    exam: item.exam_type || "消化内镜检查",
    date: item.exam_date || "",
    status: item.status === "completed" ? "已完成" : item.status === "review_draft" ? "复核草稿" : item.status === "pending_review" ? "待复核" : "待分析",
    workspaceArchived: item.workspace_archived,
  })) : cases;

  const filteredCases = useMemo(() => deduplicatePatientRecords(sidebarCases.filter((item) => {
    const haystack = `${item.patient} ${item.id} ${item.date}`.toLowerCase();
    const matchesScope = caseScope === "history"
      ? item.workspaceArchived || item.status === "已完成"
      : !item.workspaceArchived && item.status !== "已完成";
    return matchesScope && haystack.includes(search.toLowerCase()) && (caseScope === "history" || statusFilter === "全部" || item.status === statusFilter);
  })), [caseScope, search, sidebarCases, statusFilter]);

  const notify = useCallback((message: string) => {
    if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
    setToast(message);
    toastTimer.current = window.setTimeout(() => {
      toastTimer.current = null;
      setToast("");
    }, 3000);
  }, []);

  useEffect(() => {
    if (!desktopRuntime) return;
    notify("首次使用请查看顶部“功能介绍”；可选云端智能服务位于“智能服务”。");
  }, [desktopRuntime, notify]);

  const upsertCaseSummary = useCallback((summary: LocalCaseSummary) => {
    setLocalCaseSummaries((items) => [summary, ...items.filter((item) => item.exam_id !== summary.exam_id)]);
    setCaseListState("ready");
  }, []);

  const applyCaseStatus = useCallback((examId: string, status: LocalCaseSummary["status"]) => {
    setLocalCaseSummaries((items) => items.map((item) => item.exam_id === examId ? { ...item, status } : item));
    setLocalCase((detail) => detail?.exam_id === examId ? { ...detail, status } : detail);
  }, []);

  const openLocalLogs = useCallback(async () => {
    try {
      await api.openLogDirectory();
      notify("已打开本地日志目录。");
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法打开本地日志目录。");
    }
  }, [api, notify]);

  useEffect(() => {
    if (!desktopRuntime) return;
    const operationId = ++cloudAiCredentialSequence.current;
    const provider = cloudAiProvider;
    const endpoint = cloudAiEndpoint.trim();
    if (provider === "openai-compatible" && !/^https:\/\/.+\/chat\/completions$/.test(endpoint)) {
      setCloudAiCredentialStored(false);
      setCloudAiCredentialBusy(false);
      return;
    }
    setCloudAiCredentialBusy(true);
    getCloudAiCredentialStatus(provider, endpoint || undefined)
      .then((status) => {
        if (operationId !== cloudAiCredentialSequence.current || provider !== cloudAiProvider || endpoint !== cloudAiEndpoint.trim()) return;
        setCloudAiCredentialStored(status.configured);
      })
      .catch((error) => {
        if (operationId !== cloudAiCredentialSequence.current || provider !== cloudAiProvider) return;
        setCloudAiCredentialStored(false);
        setCloudAiConnectionState("error");
        setCloudAiConnectionMessage(error instanceof Error ? error.message : "无法读取 Windows 凭据状态。");
      })
      .finally(() => {
        if (operationId === cloudAiCredentialSequence.current) setCloudAiCredentialBusy(false);
      });
  }, [cloudAiEndpoint, cloudAiProvider, desktopRuntime]);

  const saveCurrentCloudAiCredential = async () => {
    const apiKey = cloudAiApiKey.trim();
    if (!apiKey) return;
    const operationId = ++cloudAiCredentialSequence.current;
    const provider = cloudAiProvider;
    const endpoint = cloudAiEndpoint.trim();
    setCloudAiCredentialBusy(true);
    try {
      await saveCloudAiCredential(provider, apiKey, endpoint || undefined);
      if (operationId !== cloudAiCredentialSequence.current || provider !== cloudAiProvider || endpoint !== cloudAiEndpoint.trim()) return;
      setCloudAiCredentialStored(true);
      setCloudAiApiKey("");
      setCloudAiConnectionState("idle");
      setCloudAiConnectionMessage("API Key 已安全保存，请测试连接。页面不会读取或显示原值。");
      notify("API Key 已保存到当前 Windows 用户的凭据管理器。");
    } catch (error) {
      if (operationId !== cloudAiCredentialSequence.current) return;
      setCloudAiConnectionState("error");
      setCloudAiConnectionMessage(error instanceof Error ? error.message : "API Key 安全保存失败。");
    } finally {
      if (operationId === cloudAiCredentialSequence.current) setCloudAiCredentialBusy(false);
    }
  };

  const deleteCurrentCloudAiCredential = async () => {
    const operationId = ++cloudAiCredentialSequence.current;
    const provider = cloudAiProvider;
    const endpoint = cloudAiEndpoint.trim();
    setCloudAiCredentialBusy(true);
    try {
      await deleteCloudAiCredential(provider, endpoint || undefined);
      if (operationId !== cloudAiCredentialSequence.current || provider !== cloudAiProvider || endpoint !== cloudAiEndpoint.trim()) return;
      setCloudAiCredentialStored(false);
      setCloudAiApiKey("");
      setCloudAiConnectionState("idle");
      setCloudAiConnectionMessage("已删除当前服务商安全保存的 API Key。");
      notify("已从 Windows 凭据管理器删除当前服务商的 API Key。");
    } catch (error) {
      if (operationId !== cloudAiCredentialSequence.current) return;
      setCloudAiConnectionState("error");
      setCloudAiConnectionMessage(error instanceof Error ? error.message : "删除已保存 API Key 失败。");
    } finally {
      if (operationId === cloudAiCredentialSequence.current) setCloudAiCredentialBusy(false);
    }
  };

  const testCloudAi = async () => {
    const operationId = ++cloudAiConnectionSequence.current;
    const configSnapshot = { provider: cloudAiProvider, apiKey: cloudAiApiKey, model: cloudAiModel, endpoint: cloudAiEndpoint };
    setCloudAiConnectionState("testing");
    setCloudAiConnectionMessage("正在测试云端智能服务，不会发送病例数据。");
    try {
      const result = await testCloudAiConnection(configSnapshot);
      if (operationId !== cloudAiConnectionSequence.current || configSnapshot.provider !== cloudAiProvider || configSnapshot.apiKey !== cloudAiApiKey || configSnapshot.model !== cloudAiModel || configSnapshot.endpoint !== cloudAiEndpoint) return;
      setCloudAiConnectionState("ready");
      setCloudAiConnectionMessage(`${result.provider} · ${result.model} 已连接；${cloudAiCredentialStored && !configSnapshot.apiKey ? "使用 Windows 凭据管理器中的密钥。" : "使用本次运行内存中的密钥。"}`);
    } catch (error) {
      if (operationId !== cloudAiConnectionSequence.current) return;
      setCloudAiConnectionState("error");
      setCloudAiConnectionMessage(error instanceof Error ? error.message : "云端智能服务连接失败。");
    }
  };

  useEffect(() => {
    if (
      !desktopRuntime
      || !cloudAiCredentialStored
      || cloudAiCredentialBusy
      || cloudAiApiKey.trim()
      || cloudAiConnectionState !== "idle"
    ) return;
    const timer = window.setTimeout(() => { void testCloudAi(); }, 300);
    return () => window.clearTimeout(timer);
  }, [cloudAiApiKey, cloudAiConnectionState, cloudAiCredentialBusy, cloudAiCredentialStored, cloudAiEndpoint, cloudAiModel, cloudAiProvider, desktopRuntime]);

  const selectedCloudProvider = cloudAiProviderOptions.find((item) => item.id === cloudAiProvider) ?? cloudAiProviderOptions[0];
  const currentFusionConfirmed = Boolean(
    localCase
    && localAiRunId
    && localOcrDocumentId
    && fusionConfirmation?.exam_id === localCase.exam_id
    && fusionConfirmation.ai_run_id === localAiRunId
    && fusionConfirmation.ocr_document_id === localOcrDocumentId
  );
  const reviewSourceMatchesCurrent = Boolean(
    reviewFormBinding
    && localCase?.review
    && reviewFormBinding.reviewId === localCase.review.review_id
    && reviewFormBinding.revision === localCase.review.revision
    && reviewFormBinding.aiRunId === (localCase.review.ai_run_id || null)
    && reviewFormBinding.ocrDocumentId === (localCase.review.ocr_document_id || null)
    && (localAiRunId
      ? localCase.review.ai_run_id === localAiRunId
      : localOcrDocumentId
        ? !localCase.review.ai_run_id && localCase.review.ocr_document_id === localOcrDocumentId
        : !localCase.review.ai_run_id && !localCase.review.ocr_document_id && Boolean(localCase.video_keyframe_reviews.length))
  );
  const reviewSaved = Boolean(localReviewForm.stashed && reviewSourceMatchesCurrent);
  const reviewHasEditableContent = Boolean(
    localReviewForm.decision !== "pending"
    || localReviewForm.reviewedBy.trim()
    || localReviewForm.conclusion.trim()
    || localReviewForm.note.trim()
    || localReviewForm.doctorResult !== "not_documented"
    || localReviewForm.recommendations.some((item) => item.trim())
    || localReviewForm.dispositionAdvice.trim()
    || localReviewForm.structuredLesions.length
  );
  const hasUnsavedReviewChanges = Boolean(localCase && !reviewSaved && reviewHasEditableContent);
  const displayedReviewStatus = reviewFormBinding && (localAiRunId
    ? reviewFormBinding.aiRunId === localAiRunId
    : localOcrDocumentId
      ? !reviewFormBinding.aiRunId && reviewFormBinding.ocrDocumentId === localOcrDocumentId
      : !reviewFormBinding.aiRunId && !reviewFormBinding.ocrDocumentId && Boolean(localCase?.video_keyframe_reviews.length))
    ? reviewFormBinding.signStatus : undefined;
  const structuredReviewComplete = isStructuredReviewComplete(localReviewForm);
  const unreviewedCaseImageCount = localCase?.image_analyses.filter(
    (item) => item.review?.sign_status !== "signed",
  ).length || 0;
  const finishCaseReady = Boolean(localCase?.status === "completed" && localCase.review?.sign_status === "signed");
  const finishCaseBlockers: string[] = [];
  if (unreviewedCaseImageCount > 0) {
    finishCaseBlockers.push(`还有 ${unreviewedCaseImageCount} 张图片尚未完成医生复核与本地确认`);
  }
  if (!localAiRunId && !localOcrDocumentId && !localCase?.video_keyframe_reviews.length) finishCaseBlockers.push("先导入资料，并完成图像 AI、报告 OCR 或视频关键帧复核");
  if (!finishCaseReady) {
    if (!localReviewForm.reviewedBy.trim()) finishCaseBlockers.push("填写复核医生");
    if (!localReviewForm.conclusion.trim()) finishCaseBlockers.push("填写医生复核结论");
    if (!localReviewForm.note.trim()) finishCaseBlockers.push("填写复核依据与随访建议");
    if (localReviewForm.decision === "pending") finishCaseBlockers.push("将复核判断从“待确认”改为明确结论");
    if (!structuredReviewComplete) finishCaseBlockers.push("补全医生结构化结果、病灶信息及随访或处置建议");
    if (!reviewSaved) finishCaseBlockers.push("保存当前医生复核草稿");
    if (localCase?.review?.sign_status !== "signed") finishCaseBlockers.push("点击“本地确认”，锁定当前复核版本");
  }
  const reviewCanSign = Boolean(
    serviceState === "ready"
    && Boolean(localAiRunId || localOcrDocumentId || localCase?.video_keyframe_reviews.length)
    && reviewSaved
    && localCase?.review?.sign_status === "draft"
    && localReviewForm.decision !== "pending"
    && structuredReviewComplete
    && !reviewSaving
    && !reviewSigning
  );
  const reportCanGenerate = Boolean(
    serviceState === "ready"
    && !isTemporaryImageAnalysis
    && reviewSaved
    && localCase?.review?.sign_status === "signed"
    && localReviewForm.decision !== "pending"
    && structuredReviewComplete
    && !caseAnalysisBusy
    && (!(localAiRunId && localOcrDocumentId) || currentFusionConfirmed)
  );
  // Bind cloud results to the case evidence and provider, not to every
  // keystroke in the editable review form. A separate edit sequence prevents
  // automatic replacement when the doctor changes text during a request.
  const currentCloudAiContextId = `${selectedId}|${localAiRunId || "no-run"}|${localOcrDocumentId || "no-ocr"}|${localCase?.video_analysis?.persistence?.video_ai_run_id || "no-video-run"}|${localCase?.video_analysis?.persistence?.source_hash || "no-video-source"}|${currentFusionConfirmed ? fusionConfirmation?.confirmation_id : "no-fusion"}|${localCase?.review?.revision || 0}|${cloudAiProvider}|${cloudAiModel}|${cloudAiEndpoint}`;
  cloudAiContextIdRef.current = currentCloudAiContextId;
  const visibleCloudAiAssistDraft = cloudAiAssistDraft?.contextId === currentCloudAiContextId ? cloudAiAssistDraft : null;
  const adoptedCloudAiAssistDraft = cloudAiAssistDraft && (
    adoptedCloudAiDraftId === cloudAiAssistDraft.auditDraftId
    || Boolean(localCase?.review?.external_ai_draft_ids?.includes(cloudAiAssistDraft.auditDraftId))
  )
    ? cloudAiAssistDraft
    : null;
  const reportCloudAiDraft = visibleCloudAiAssistDraft || adoptedCloudAiAssistDraft;
  const draftReportHtml = useMemo(() => hasDraftSource ? buildReviewDraftHtml({
    patient: displayedPatient,
    examId: displayedExamId,
    examType: localCase?.exam_type || (sourceMode === "report" ? "消化内镜检查报告" : "消化内镜检查"),
    examDate: competitionPrefill?.caseInfo.examDate || localCase?.exam_date || "未提供",
    review: localReviewForm,
    hasImageAnalysis: Boolean(analysis.result || localCase?.ai_analysis),
    imageAnalysis: analysis.result || localCase?.ai_analysis || null,
    hasOcrAnalysis: Boolean(ocrAnalysis.result || localCase?.ocr_analysis),
    ocrAnalysis: ocrAnalysis.result || localCase?.ocr_analysis || null,
    hasVideoReview: Boolean(localCase?.video_keyframe_reviews.length || (sourceMode === "video" && localReviewForm.conclusion.trim())),
    caseReport: competitionPrefill?.report || null,
    caseStructuredLesions: competitionPrefill?.doctor.structuredLesions || [],
    externalAi: reportCloudAiDraft ? {
      content: reportCloudAiDraft.content,
      source: `${reportCloudAiDraft.provider} · ${reportCloudAiDraft.model}`,
      adopted: Boolean(adoptedCloudAiAssistDraft),
    } : null,
  }) : "", [adoptedCloudAiAssistDraft, analysis.result, competitionPrefill, displayedExamId, displayedPatient, hasDraftSource, localCase?.ai_analysis, localCase?.exam_date, localCase?.exam_type, localCase?.ocr_analysis, localCase?.video_keyframe_reviews.length, localReviewForm, ocrAnalysis.result, reportCloudAiDraft, sourceMode]);
  const cloudAiServiceConfigured = cloudAiConnectionState === "ready" && Boolean(cloudAiApiKey.trim() || cloudAiCredentialStored);
  const currentCloudAiSource = useMemo<CloudAiEvidenceSource | null>(() => {
    if (!localCase) return null;
    const currentImage = analysis.result?.persistence?.exam_id === localCase.exam_id
      && analysis.result.persistence.ai_run_id === localAiRunId
      ? analysis.result
      : localCase.ai_analysis;
    if (
      localAiRunId
      && currentImage?.persistence?.exam_id === localCase.exam_id
      && currentImage.persistence.ai_run_id === localAiRunId
      && currentImage.persistence.source_hash
    ) {
      return { sourceType: "image_ai", sourceId: localAiRunId, sourceHash: currentImage.persistence.source_hash };
    }
    const currentOcr = ocrAnalysis.result?.persistence?.exam_id === localCase.exam_id
      && ocrAnalysis.result.persistence.ocr_document_id === localOcrDocumentId
      ? ocrAnalysis.result
      : localCase.ocr_analysis;
    if (
      localOcrDocumentId
      && currentOcr?.persistence?.exam_id === localCase.exam_id
      && currentOcr.persistence.ocr_document_id === localOcrDocumentId
      && currentOcr.persistence.source_hash
    ) {
      return { sourceType: "ocr_document", sourceId: localOcrDocumentId, sourceHash: currentOcr.persistence.source_hash };
    }
    const currentVideo = videoAnalysis.result?.persistence?.exam_id === localCase.exam_id
      ? videoAnalysis.result
      : localCase.video_analysis;
    if (
      currentVideo?.persistence?.exam_id === localCase.exam_id
      && currentVideo.persistence.video_ai_run_id
      && currentVideo.persistence.source_hash
    ) {
      return {
        sourceType: "video_review_bundle",
        sourceId: currentVideo.persistence.video_ai_run_id,
        sourceHash: currentVideo.persistence.source_hash,
      };
    }
    return null;
  }, [analysis.result, localAiRunId, localCase, localOcrDocumentId, ocrAnalysis.result, videoAnalysis.result]);
  const cloudAiAssistReady = Boolean(cloudAiServiceConfigured && localCase && currentCloudAiSource);
  const cloudAiAssistMessage = !cloudAiServiceConfigured
    ? "尚未连接智能服务。点击下方按钮配置 API Key 并测试连接。"
    : !localCase || !currentCloudAiSource
      ? "智能服务已连接；请先建立本地病例并完成一次本地图像分析。"
      : "生成条件已满足。点击按钮即可基于当前病例的脱敏证据生成 AI 专属建议。";

  const buildCurrentCloudAiEvidence = useCallback((review: PrototypeReview = localReviewForm) => {
    if (!localCase || !currentCloudAiSource) return "";
    const currentImageEvidence = analysis.result?.persistence?.exam_id === localCase.exam_id && analysis.result.persistence.ai_run_id === localAiRunId
      ? analysis.result
      : localCase.ai_analysis?.persistence?.exam_id === localCase.exam_id && localCase.ai_analysis.persistence.ai_run_id === localAiRunId ? localCase.ai_analysis : null;
    const currentOcrEvidence = ocrAnalysis.result?.persistence?.exam_id === localCase.exam_id && ocrAnalysis.result.persistence.ocr_document_id === localOcrDocumentId
      ? ocrAnalysis.result
      : localCase.ocr_analysis?.persistence?.exam_id === localCase.exam_id && localCase.ocr_analysis.persistence.ocr_document_id === localOcrDocumentId ? localCase.ocr_analysis : null;
    return buildDeidentifiedCloudAiEvidence({
      imageAnalysis: currentImageEvidence,
      videoAnalysis: videoAnalysis.result?.persistence?.exam_id === localCase.exam_id
        ? videoAnalysis.result
        : localCase.video_analysis,
      ocrAnalysis: currentOcrEvidence,
      ocrFusionConfirmed: Boolean(currentOcrEvidence && currentFusionConfirmed),
      fusionSummary: currentFusionConfirmed ? fusionConfirmation?.fusion_summary : null,
      doctorConclusion: review.conclusion,
      doctorNote: review.note,
      doctorRecommendations: review.recommendations,
      doctorDispositionAdvice: review.dispositionAdvice,
      excludedIdentifiers: [localCase.exam_id, localCase.patient_display_name],
    });
  }, [analysis.result, currentCloudAiSource, currentFusionConfirmed, fusionConfirmation?.fusion_summary, localAiRunId, localCase, localOcrDocumentId, localReviewForm, ocrAnalysis.result, videoAnalysis.result]);

  const buildCurrentMedicalAssistantContext = useCallback((review: PrototypeReview = localReviewForm) => {
    if (!localCase) return "";
    const currentImageEvidence = analysis.result?.persistence?.exam_id === localCase.exam_id && analysis.result.persistence.ai_run_id === localAiRunId
      ? analysis.result
      : localCase.ai_analysis?.persistence?.exam_id === localCase.exam_id && localCase.ai_analysis.persistence.ai_run_id === localAiRunId ? localCase.ai_analysis : null;
    const currentOcrEvidence = ocrAnalysis.result?.persistence?.exam_id === localCase.exam_id && ocrAnalysis.result.persistence.ocr_document_id === localOcrDocumentId
      ? ocrAnalysis.result
      : localCase.ocr_analysis?.persistence?.exam_id === localCase.exam_id && localCase.ocr_analysis.persistence.ocr_document_id === localOcrDocumentId ? localCase.ocr_analysis : null;
    return buildDeidentifiedMedicalAssistantContext({
      imageAnalysis: currentImageEvidence,
      videoAnalysis: videoAnalysis.result?.persistence?.exam_id === localCase.exam_id
        ? videoAnalysis.result
        : localCase.video_analysis,
      ocrAnalysis: currentOcrEvidence,
      ocrFusionConfirmed: Boolean(currentOcrEvidence && currentFusionConfirmed),
      fusionSummary: currentFusionConfirmed ? fusionConfirmation?.fusion_summary : null,
      doctorConclusion: review.conclusion,
      doctorNote: review.note,
      doctorRecommendations: review.recommendations,
      doctorDispositionAdvice: review.dispositionAdvice,
      excludedIdentifiers: [localCase.exam_id, localCase.patient_display_name],
    });
  }, [analysis.result, currentFusionConfirmed, fusionConfirmation?.fusion_summary, localAiRunId, localCase, localOcrDocumentId, localReviewForm, ocrAnalysis.result, videoAnalysis.result]);

  const appendMedicalAssistantToReport = useCallback((addition: AssistantReportAddition) => {
    if (!localCase) {
      notify("请先选择本地病例，再将 AI 建议加入报告草稿。");
      return;
    }
    const currentContext = buildCurrentMedicalAssistantContext(localReviewForm);
    if (!currentContext || addition.contextVersion !== currentContext) {
      notify("当前病例证据已变化，AI 建议未写入报告；请重新确认病例摘要并生成。");
      return;
    }
    const isActionable = (item: string) => !/^(暂无|无|未提供|不适用)[。.]?$/.test(item.trim());
    const nextSteps = addition.structured["建议采取的下一步"].filter(isActionable);
    const informationGaps = addition.structured["需要补充的信息"].filter(isActionable);
    const source = `${addition.provider} · ${addition.model}`;
    const additions = uniqueNonEmpty([
      ...nextSteps.map((item) => `AI 助手建议（${source}，待医生确认）：${item}`),
      ...informationGaps.map((item) => `AI 助手信息缺口（${source}，待医生确认）：${item}`),
    ], 12);
    if (!additions.length) {
      notify("本次 AI 回复没有可加入报告草稿的建议或信息缺口。");
      return;
    }
    doctorEditedReviewFields.current.add("recommendations");
    reviewEditSequence.current += 1;
    reportGenerationSequence.current += 1;
    historicalReportSequence.current += 1;
    setGeneratedReport(null);
    setReviewSignOpen(false);
    setLocalReviewForm((previous) => ({
      ...previous,
      recommendations: uniqueNonEmpty([
        ...previous.recommendations,
        ...additions,
      ], 20),
      stashed: false,
    }));
    notify("AI 建议已追加到待确认报告草稿；不会覆盖医生内容，保存或签署前仍可修改。");
  }, [buildCurrentMedicalAssistantContext, localCase, localReviewForm, notify]);

  const readLocalDocumentForAssistant = useCallback(async (): Promise<AssistantLocalDocument | null> => {
    if (serviceState !== "ready") throw new Error("本地分析服务尚未就绪，请稍后重试。");
    const sourcePath = await chooseLocalMedia("assistant-document");
    if (!sourcePath) return null;
    const grant = await grantSelectedMedia(sourcePath);
    const redact = (value: string | null | undefined) => (value || "")
      .replace(/(?:姓名|患者姓名|病历号|住院号|门诊号|身份证号|联系电话|手机号)\s*[:：]?\s*[^\s，,；;。]{2,}/gi, "[身份信息已移除]")
      .replace(/\b1[3-9]\d{9}\b/g, "[手机号已移除]")
      .replace(/\b\d{17}[\dXx]\b/g, "[身份证号已移除]")
      .trim();
    if (grant.media_kind === "document") {
      const extracted = await api.extractLocalDocument(grant.grant_id);
      const safeText = redact(extracted.text);
      if (safeText.length < 2) throw new Error("资料文字过少，暂时无法形成可供 AI 阅读的脱敏摘要。");
      return {
        name: sourcePath.split(/[\\/]/).pop() || "本地文字资料",
        summary: [
          `资料类型：${extracted.document_kind === "word" ? "Word 文档" : extracted.document_kind === "spreadsheet" ? "Excel 工作簿" : "文本资料"}`,
          safeText.slice(0, 5_600),
          extracted.truncated ? "说明：资料较长，仅引用前 40000 个本地提取字符。" : "",
          "说明：内容已在本机提取并移除常见患者标识；发送前仍需人工检查脱敏摘要。",
        ].filter(Boolean).join("\n").slice(0, 6_000),
      };
    }
    const task = await api.startOcrAnalysis(grant.grant_id, { mode: "recognize" });
    const completed = await api.waitForTask(task.task_id);
    if (completed.state !== "completed" || !isOcrAnalysis(completed.result)) {
      throw new Error(completed.error?.message || "没有从该资料中读取到可用的报告文字。");
    }
    const result = completed.result;
    const structured = result.structured;
    const lines = [
      structured.exam_type ? `检查类型：${redact(structured.exam_type)}` : "",
      structured.findings_text ? `检查所见：${redact(structured.findings_text)}` : "",
      structured.diagnosis_text ? `诊断意见：${redact(structured.diagnosis_text)}` : "",
      structured.pathology_result ? `病理结果：${redact(structured.pathology_result)}` : "",
      structured.hp_result ? `幽门螺杆菌：${redact(structured.hp_result)}` : "",
      structured.original_recommendation ? `原始建议：${redact(structured.original_recommendation)}` : "",
      result.risk_level ? `本地规则风险层级：${result.risk_level}` : "",
      result.matched_rules.length ? `命中规则：${result.matched_rules.map(redact).filter(Boolean).join("；")}` : "",
      result.suggestions.length ? `本地结构化建议：${result.suggestions.map(redact).filter(Boolean).join("；")}` : "",
      `OCR文字可信度：${typeof result.text_confidence === "number" ? `${Math.round(result.text_confidence * 100)}%` : "未提供"}`,
      "说明：以上内容由本机 OCR 与规则引擎整理，已排除患者姓名、年龄和身份字段，仍需对照原资料复核。",
    ].filter(Boolean);
    if (lines.length <= 2) throw new Error("资料文字过少，暂时无法形成可供 AI 阅读的脱敏摘要。");
    return {
      name: sourcePath.split(/[\\/]/).pop() || "本地报告资料",
      summary: lines.join("\n").slice(0, 6_000),
    };
  }, [api, serviceState]);

  const prepareCloudAiAssist = (review: PrototypeReview = localReviewForm, autoFill = false) => {
    setCloudAiAssistError("");
    if (cloudAiConnectionState !== "ready") {
      setSettingsOpen(true);
      notify("请先在智能服务中配置并测试云端智能服务。");
      return;
    }
    if (!localCase || !currentCloudAiSource) {
      notify("请先建立本地病例并完成一次本地 AI 图像分析，再使用云端文字辅助。");
      return;
    }
    const approvedText = buildCurrentCloudAiEvidence(review);
    if (!approvedText) {
      notify("当前病例还没有可整理的本地图像、OCR、规则或医生复核证据。");
      return;
    }
    cloudAiAutoFillRequestedRef.current = autoFill;
    // Commit visible progress before invoking the native command. This keeps the
    // WebView responsive while a cloud request is prepared.
    setCloudAiAssistProgress({ stage: "checking_local_audit", progress: 4, message: "正在准备本次脱敏证据。" });
    setCloudAiDispatch({ text: approvedText, autoFill });
  };

  const generatePaidAiReviewDraft = () => {
    if (!cloudAiServiceConfigured) {
      setSettingsOpen(true);
      notify("请先配置 API Key 并测试智能服务连接。");
      return;
    }
    if (!localCase || !currentCloudAiSource) {
      notify("请先建立本地病例并完成一次图像分析，再调用 AI 生成病例专属建议。");
      return;
    }
    reviewEditSequence.current += 1;
    reportGenerationSequence.current += 1;
    setGeneratedReport(null);
    // Preserve the completed local AI draft while the cloud request is in
    // flight. A cloud failure must never leave the review form blank.
    setLocalReviewForm((previous) => ({ ...previous, stashed: false }));
    prepareCloudAiAssist(localReviewForm, true);
  };

  const adoptCloudAiDraftIntoReview = async (draft: CloudAiDraft, automatic = false) => {
    if (!localCase || !currentCloudAiSource) return false;
    if (cloudAiAdoptionInFlightRef.current) return false;
    cloudAiAdoptionInFlightRef.current = true;
    try {
      await api.recordExternalAiAdoption(localCase.exam_id, {
        source: {
          source_type: currentCloudAiSource.sourceType,
          source_id: currentCloudAiSource.sourceId,
          source_hash: currentCloudAiSource.sourceHash,
        },
        draftId: draft.auditDraftId,
        decision: "quoted",
        adoptedTextSha256: draft.outputSha256,
        actor: localReviewForm.reviewedBy.trim() || "本地工作站操作员（待医生确认）",
      });
    } finally {
      cloudAiAdoptionInFlightRef.current = false;
    }
    const suggestions = draft.content.split(/\r?\n/)
      .map((line) => line.trim().replace(/^- \[AI建议\]\s*/, ""))
      .filter((line, index, lines) => line && lines.indexOf(line) === index && draft.content.includes(`- [AI建议] ${line}`))
      .slice(0, 8);
    const cloudConclusion = cloudAiDraftLine(draft.content, "AI结论草稿");
    const cloudEvidence = cloudAiDraftLine(draft.content, "AI复核依据");
    const cloudFollowUp = cloudAiDraftLine(draft.content, "AI随访提示");
    const cloudInformationGaps = cloudAiDraftItems(draft.content, "信息缺口");
    reviewEditSequence.current += 1;
    reportGenerationSequence.current += 1;
    historicalReportSequence.current += 1;
    setGeneratedReport(null);
    setReviewSignOpen(false);
    setLocalReviewForm((previous) => {
      const existing = reportVisibleReviewText(previous.note);
      const replaceGeneratedConclusion = automatic && cloudConclusion && (isAiPrefilledText(previous.conclusion) || !previous.conclusion.trim());
      const replaceGeneratedEvidence = automatic && (cloudEvidence || cloudFollowUp) && (isAiPrefilledText(previous.note) || !previous.note.trim());
      const cloudEvidenceText = [
        CLOUD_AI_EVIDENCE_MARKER,
        cloudEvidence,
        cloudInformationGaps.length ? `信息缺口：${cloudInformationGaps.join("；")}` : "",
        cloudFollowUp ? `随访与处置提示：${cloudFollowUp}` : "",
      ].filter(Boolean).join("\n");
      return {
        ...previous,
        conclusion: replaceGeneratedConclusion ? [CLOUD_AI_REVIEW_MARKER, cloudConclusion].join("\n") : previous.conclusion,
        note: replaceGeneratedEvidence ? cloudEvidenceText : [existing, cloudEvidenceText].filter(Boolean).join("\n\n"),
        recommendations: [...new Set([...previous.recommendations.map((item) => item.trim()).filter(Boolean), ...suggestions])].slice(0, 20),
        dispositionAdvice: automatic && cloudFollowUp && !doctorEditedReviewFields.current.has("dispositionAdvice") ? cloudFollowUp : previous.dispositionAdvice,
        stashed: false,
      };
    });
    setAdoptedCloudAiDraftId(draft.auditDraftId);
    notify(automatic
      ? "AI 已完成病例专属文字整理并写入待确认草稿；请医生逐项核对后保存。"
      : "AI 建议稿及审计来源已加入复核依据，仍需医生核对后保存。");
    return true;
  };

  const applyCloudAiDraftToReview = async () => {
    if (!visibleCloudAiAssistDraft?.content.trim()) {
      notify("当前没有可采纳的 AI 建议稿。");
      return;
    }
    if (!localCase || !currentCloudAiSource) {
      notify("请先绑定病例并完成本地分析。");
      return;
    }
    try {
      await adoptCloudAiDraftIntoReview(visibleCloudAiAssistDraft);
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法记录 AI 建议稿引用，已阻止写入复核。 ");
    }
  };

  const rejectCloudAiDraft = async () => {
    if (!visibleCloudAiAssistDraft || !localCase || !currentCloudAiSource) {
      notify("当前没有可排除的 AI 建议稿。");
      return;
    }
    try {
      await api.recordExternalAiAdoption(localCase.exam_id, {
        source: {
          source_type: currentCloudAiSource.sourceType,
          source_id: currentCloudAiSource.sourceId,
          source_hash: currentCloudAiSource.sourceHash,
        },
        draftId: visibleCloudAiAssistDraft.auditDraftId,
        decision: "rejected",
        adoptedTextSha256: visibleCloudAiAssistDraft.outputSha256,
        actor: localReviewForm.reviewedBy.trim() || "本地工作站操作员（待医生确认）",
      });
      setCloudAiRejectedContextId(currentCloudAiContextId);
      setAdoptedCloudAiDraftId("");
      setCloudAiAssistDraft(null);
      setCloudAiAssistProgress({ stage: "completed", progress: 100, message: "医生已排除本次 AI 建议；决定已写入本地审计。" });
      notify("已排除本次 AI 建议并保留审计记录；正式报告仍保留本地三模型分析。 ");
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法记录 AI 建议排除决定。 ");
    }
  };

  const sendCloudAiAssist = async (preparedText?: string) => {
    const text = preparedText?.trim();
    if (cloudAiRequestInFlightRef.current || cloudAiAssistBusy || !text || !localCase || !currentCloudAiSource) return;
    // State updates are asynchronous; keep a synchronous guard so a rapid double-click cannot issue a second paid request.
    cloudAiRequestInFlightRef.current = true;
    const operationId = ++cloudAiRequestSequence.current;
    const cloudRequestId = crypto.randomUUID();
    const requestContextId = currentCloudAiContextId;
    const targetExamId = localCase.exam_id;
    const targetSource = currentCloudAiSource;
    const requestReviewEditSequence = reviewEditSequence.current;
    const actor = localReviewForm.reviewedBy.trim() || "本地工作站操作员（待医生确认）";
    setCloudAiAssistBusy(true);
    setCloudAiAssistDraft(null);
    setAdoptedCloudAiDraftId("");
    setCloudAiRejectedContextId("");
    setCloudAiAssistError("");
    cloudAiActiveRequestId.current = cloudRequestId;
    setCloudAiAssistProgress({ stage: "checking_local_audit", progress: 8, message: "正在准备脱敏证据并查询本地审计记录。" });
    try {
      const inputSha256 = await sha256Hex(new TextEncoder().encode(text));
      const result = await assistReportWithCloudAi({
        provider: cloudAiProvider,
        apiKey: cloudAiApiKey,
        model: cloudAiModel,
        endpoint: cloudAiEndpoint || undefined,
        deidentifiedText: text,
        deidentifiedConfirmed: true,
        examId: targetExamId,
        aiRunId: targetSource.sourceId,
        source: targetSource,
        requestId: cloudRequestId,
        inputSha256,
        actor,
      });
      if (operationId !== cloudAiRequestSequence.current || requestContextId !== cloudAiContextIdRef.current) return;
      if (!result.auditDraftId || !result.outputSha256 || !result.generatedAt) throw new Error("云端建议已返回，但本地审计未完成，内容未展示。");
      const reviewChangedDuringRequest = requestReviewEditSequence !== reviewEditSequence.current;
      const auditedDraft: CloudAiDraft = {
        ...result,
        generatedAt: new Date(result.generatedAt).toLocaleString("zh-CN", { hour12: false }),
        contextId: requestContextId,
        auditDraftId: result.auditDraftId,
        outputSha256: result.outputSha256,
        contextChanged: reviewChangedDuringRequest,
      };
      setCloudAiAssistDraft(auditedDraft);
      setCloudAiAssistProgress({
        stage: result.cacheHit ? "cache_hit" : "completed",
        progress: 100,
        message: reviewChangedDuringRequest
          ? "AI 建议已保留；检测到您在生成期间修改了草稿，请比较后手动采用。"
          : result.cacheHit ? "已恢复相同证据的本地审计建议稿，未发起外网请求。" : "建议稿已完成本地审计，等待医生采纳或排除。",
      });
      setCloudAiAssistError("");
      if (cloudAiAutoFillRequestedRef.current && !reviewChangedDuringRequest) {
        await adoptCloudAiDraftIntoReview(auditedDraft, true);
      }
      notify(reviewChangedDuringRequest
        ? "AI 建议已生成并保留。由于您在等待期间修改了草稿，系统没有自动覆盖，请核对后采用。"
        : "AI 建议已生成完毕，可在医生复核页查看。");
    } catch (error) {
      if (operationId !== cloudAiRequestSequence.current) return;
      const message = error instanceof Error ? error.message : "AI 辅助整理失败。";
      setCloudAiAssistError(message);
      setCloudAiAssistProgress(null);
      if (/连接|API|网络|模型|服务/.test(message)) {
        setCloudAiConnectionState("error");
        setCloudAiConnectionMessage(message);
        setSettingsOpen(true);
      }
      notify(message);
    } finally {
      cloudAiAutoFillRequestedRef.current = false;
      cloudAiRequestInFlightRef.current = false;
      if (operationId === cloudAiRequestSequence.current) {
        setCloudAiAssistBusy(false);
        cloudAiActiveRequestId.current = null;
      }
    }
  };

  useEffect(() => {
    if (!cloudAiDispatch || cloudAiAssistBusy) return;
    const queued = cloudAiDispatch;
    setCloudAiDispatch(null);
    // Invoke after React has committed the progress state instead of directly
    // inside a form event that may also update the review draft.
    void sendCloudAiAssist(queued.text);
  }, [cloudAiAssistBusy, cloudAiDispatch]);

  useEffect(() => {
    if (!desktopRuntime) return;
    let disposed = false;
    let unlisten: (() => void) | undefined;
    void import("@tauri-apps/api/event").then(({ listen }) => listen<CloudAiProgressEvent>("cloud-ai-progress", (event) => {
      if (disposed || event.payload.requestId !== cloudAiActiveRequestId.current) return;
      setCloudAiAssistProgress({
        stage: event.payload.stage,
        progress: event.payload.progress,
        message: event.payload.message,
      });
    })).then((listener) => {
      if (disposed) listener();
      else unlisten = listener;
    }).catch(() => undefined);
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, [desktopRuntime]);

  useEffect(() => {
    const restoreId = ++cloudAiRestoreSequence.current;
    let disposed = false;
    const complete = (callback: () => void) => {
      if (!disposed && restoreId === cloudAiRestoreSequence.current) callback();
    };
    // Restore only against a persisted review snapshot. Live doctor edits change the
    // evidence hash on every keystroke and must never start background restoration.
    if (!desktopRuntime || cloudAiAssistBusy || !reviewSaved || !localCase || !currentCloudAiSource || !localReviewForm.reviewedBy.trim()) {
      setCloudAiDraftRestoring(false);
      return () => { disposed = true; };
    }
    const evidence = buildCurrentCloudAiEvidence();
    if (!evidence) {
      setCloudAiDraftRestoring(false);
      return () => { disposed = true; };
    }
    const timer = window.setTimeout(() => {
      void (async () => {
        complete(() => {
          setCloudAiDraftRestoring(true);
          setCloudAiAssistProgress({ stage: "checking_local_audit", progress: 12, message: "正在恢复本病例已审计的建议稿。" });
        });
        try {
          const inputSha256 = await sha256Hex(new TextEncoder().encode(evidence));
          const result = await restoreCloudAiDraft({
            provider: cloudAiProvider,
            model: cloudAiModel,
            endpoint: cloudAiEndpoint || undefined,
            deidentifiedText: evidence,
            examId: localCase.exam_id,
            aiRunId: currentCloudAiSource.sourceId,
            source: currentCloudAiSource,
            inputSha256,
          });
          complete(() => {
            if (result?.auditDraftId && result.outputSha256 && result.generatedAt) {
              setCloudAiAssistDraft({
                ...result,
                generatedAt: new Date(result.generatedAt).toLocaleString("zh-CN", { hour12: false }),
                contextId: currentCloudAiContextId,
                auditDraftId: result.auditDraftId,
                outputSha256: result.outputSha256,
                contextChanged: false,
              });
              setCloudAiAssistProgress({ stage: "cache_hit", progress: 100, message: "已恢复相同证据的本地审计建议稿，未发起外网请求。" });
            } else {
              setCloudAiAssistProgress(null);
            }
            setCloudAiAssistError("");
          });
        } catch {
          complete(() => setCloudAiAssistProgress(null));
        } finally {
          complete(() => setCloudAiDraftRestoring(false));
        }
      })();
    }, 250);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
    };
  }, [buildCurrentCloudAiEvidence, cloudAiAssistBusy, cloudAiEndpoint, cloudAiModel, cloudAiProvider, currentCloudAiContextId, currentCloudAiSource, desktopRuntime, localCase, localReviewForm.reviewedBy, reviewSaved]);

  useEffect(() => {
    cloudAiRequestSequence.current += 1;
    cloudAiActiveRequestId.current = null;
    setCloudAiAssistBusy(false);
    setCloudAiDraftRestoring(false);
    setCloudAiAssistProgress(null);
    setCloudAiAssistDraft(null);
    setAdoptedCloudAiDraftId("");
    setCloudAiAssistError("");
    setCloudAiDispatch(null);
  }, [currentCloudAiContextId]);

  useEffect(() => () => {
    if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
  }, []);

  // Desktop software should always be able to close from the Windows title bar.
  // Review changes remain protected by the explicit prompts used when switching,
  // importing, or archiving a case; a browser-style beforeunload blocker can
  // otherwise leave a desktop window looking unresponsive.

  useEffect(() => {
    if (!desktopRuntime) return;
    const guideKey = "medical-workstation-guide-v2";
    if (window.localStorage.getItem(guideKey)) return;
    const timer = window.setTimeout(() => {
      setGuideOpen(true);
      window.localStorage.setItem(guideKey, "shown");
    }, 700);
    return () => window.clearTimeout(timer);
  }, [desktopRuntime]);

  const resetViewer = useCallback((value = 1) => {
    setZoom(value);
    setImageOffset({ x: 0, y: 0 });
  }, []);

  const locateFinding = useCallback((finding: WorkstationFinding) => {
    if (!finding.box) {
      notify("该发现没有可用的病灶框坐标，无法在影像中定位。 ");
      return;
    }
    setOverlay(true);
    setFocusedFindingId(finding.id);
    resetViewer(1.15);
    notify(`已在当前影像中高亮 ${finding.title}。`);
  }, [notify, resetViewer]);

  const refreshCaseSummaries = useCallback(async (boundSequence?: number, silent = false): Promise<"ready" | "failed" | "stale"> => {
    if (!desktopRuntime) return "ready";
    const sequence = boundSequence ?? ++caseListSequence.current;
    if (sequence !== caseListSequence.current) return "stale";
    if (!silent) {
      setCaseListState("loading");
      setCaseListMessage("正在读取本机 SQLite 病例索引。");
    }
    try {
      const summaries = await api.listCases();
      if (sequence !== caseListSequence.current) return "stale";
      setLocalCaseSummaries(summaries);
      setCaseListState(summaries.length ? "ready" : "empty");
      setCaseListMessage(summaries.length ? `已读取 ${summaries.length} 条本地病例。` : "病例库当前为空。");
      return "ready";
    } catch (error) {
      if (sequence !== caseListSequence.current) return "stale";
      if (!silent) {
        setCaseListState("failed");
        setCaseListMessage(error instanceof Error ? error.message : "无法读取本地病例索引。");
      }
      return "failed";
    }
  }, [api, desktopRuntime]);

  const checkLocalService = useCallback(async (): Promise<ServiceCheckResult> => {
    const checkSequence = ++serviceCheckSequence.current;
    const caseSequence = ++caseListSequence.current;
    const isServiceStale = () => checkSequence !== serviceCheckSequence.current;
    const isCaseListStale = () => caseSequence !== caseListSequence.current;
    setServiceState("checking");
    setServiceMessage("正在检查仅监听本机的分析服务。");
    if (desktopRuntime) {
      setCaseListState("loading");
      setCaseListMessage("正在连接本地病例库。");
    }
    try {
      let status = await api.backendStatus();
      if (isServiceStale()) return "stale";
      if (desktopRuntime && status.state === "offline") {
        status = await api.restartBackend();
        if (isServiceStale()) return "stale";
        setServiceMessage(status.message);
        for (let attempt = 0; status.state !== "ready" && attempt < 40; attempt += 1) {
          await new Promise((resolve) => window.setTimeout(resolve, 250));
          if (isServiceStale()) return "stale";
          status = await api.backendStatus();
        }
      }
      if (status.state !== "ready") {
        setServiceState(status.state === "offline" ? "offline" : "checking");
        setServiceMessage(status.message);
        if (desktopRuntime && !isCaseListStale()) {
          setCaseListState("failed");
          setCaseListMessage(status.message);
        }
        return "unavailable";
      }
      const health = await api.health();
      if (isServiceStale()) return "stale";
      const protectedServiceMessage = health.data_at_rest_protection === "windows_user_dpapi_v1" && health.data_protection_verified
        ? `${status.message} 病例敏感字段保护：Windows 用户级加密（已自检）。`
        : `${status.message} 当前开发环境未启用 Windows 数据加密。`;
      try {
          const reconstruction = await api.getReconstructionCapability();
          if (isServiceStale()) return "stale";
          setReconstructionMessage(`${reconstruction.message} ${reconstruction.dense_research_message}`);
      } catch {
        if (isServiceStale()) return "stale";
        setReconstructionMessage("相对空间地图能力状态查询失败；入口保持只读，不展示任何空间结果。");
      }
      try {
        const calibrationIndex = await api.listCalibrationProfiles();
        if (isServiceStale()) return "stale";
        setCalibrationProfiles(calibrationIndex.profiles);
        setSelectedCalibrationProfileId((current) => current && calibrationIndex.profiles.some((profile) => profile.profile_id === current) ? current : "");
      } catch {
        if (isServiceStale()) return "stale";
        setCalibrationProfiles([]);
      }
      if (isServiceStale()) return "stale";
      if (isCaseListStale()) {
        setServiceState("ready");
        setServiceMessage(protectedServiceMessage);
        return "ready";
      }
      const caseIndexState = await refreshCaseSummaries(caseSequence);
      if (isServiceStale()) return "stale";
      if (caseIndexState === "stale") {
        setServiceState("ready");
        setServiceMessage(protectedServiceMessage);
        return "ready";
      }
      if (caseIndexState === "failed") {
        setServiceState("error");
        setServiceMessage("本地服务已连接，但病例库暂时不可用。请重试读取。");
        return "unavailable";
      }
      setServiceState("ready");
      setServiceMessage(protectedServiceMessage);
      return "ready";
    } catch (error) {
      if (isServiceStale()) return "stale";
      const message = error instanceof Error ? error.message : "无法连接本地分析服务。";
      setServiceState("error");
      setServiceMessage(message);
      if (desktopRuntime && !isCaseListStale()) {
        setCaseListState("failed");
        setCaseListMessage(message);
      }
      return "unavailable";
    }
  }, [api, desktopRuntime, refreshCaseSummaries]);

  const abandonLocalTask = useCallback(() => {
    analysisSequence.current += 1;
    pollingController.current?.abort();
    const taskId = activeTaskId.current;
    activeTaskId.current = null;
    activeTaskKind.current = null;
    if (taskId) void api.cancelAnalysisTask(taskId).catch(() => undefined);
  }, [api]);

  const invalidateWorkspaceWrites = useCallback(() => {
    caseListSequence.current += 1;
    caseCreateSequence.current += 1;
    reviewSaveSequence.current += 1;
    videoReviewSaveSequence.current += 1;
    caseCreateInFlight.current = null;
    reviewSaveInFlight.current = null;
    videoReviewSaveInFlight.current = null;
    setCaseSaving(false);
    setReviewSaving(false);
    setVideoReviewSaving(false);
    setPendingCaseAction(null);
  }, []);

  const ensureCompetitionCase = useCallback(async (
    prefill: CompetitionCasePanelPrefill,
    videoSessionId?: string,
  ): Promise<LocalCaseDetail> => {
    try {
      return await api.getCase(prefill.caseInfo.examId);
    } catch (caseError) {
      const errorCode = caseError instanceof Error && "code" in caseError
        ? String((caseError as Error & { code?: string }).code || "")
        : "";
      if (errorCode !== "RECORD_NOT_FOUND") throw caseError;
      return api.createCase({
        exam_id: prefill.caseInfo.examId,
        patient_id: prefill.caseInfo.patientId,
        accession_number: prefill.casePackage.media[0]?.uuids[0] || prefill.casePackage.caseId,
        exam_type: prefill.caseInfo.examType,
        exam_time: prefill.caseInfo.examDate === "未提供" ? "" : prefill.caseInfo.examDate,
        actor: "competition-demo",
        video_session_id: videoSessionId,
      });
    }
  }, [api]);

  const loadLocalImage = useCallback(async (sourcePath: string, pickerOperation?: number, boundCase?: LocalCaseDetail | null) => {
    if (!boundCase) {
      setStandaloneCaseCreation(true);
      setCaseDialogOpen(true);
      notify("请先新建或选择一个病例，再导入内镜图片。");
      return;
    }
    const operation = pickerOperation ?? ++filePickerSequence.current;
    const selection = ++caseSelectionSequence.current;
    abandonLocalTask();
    invalidateWorkspaceWrites();
    reportGenerationSequence.current += 1;
    fusionConfirmationSequence.current += 1;
    historicalReportSequence.current += 1;
    setReportGenerating(false);
    setFusionConfirming(false);
    try {
      const assetUrl = await localMediaAssetUrl(sourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const name = sourcePath.split(/[\\/]/).pop() || "本地内镜图片";
      const sourceSha256 = await hashSelectedMedia(sourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const matchedPrefill = competitionPrefillForPath(sourcePath, sourceSha256);
      const demoPrefill = boundCase && matchedPrefill?.caseInfo.examId !== boundCase.exam_id ? null : matchedPrefill;
      const effectiveBoundCase = boundCase;
      let retainedSourcePath = sourcePath;
      let retainedAssetUrl = assetUrl;
      let retainedLabel = name;
      if (effectiveBoundCase) {
        const archivedImage = await archiveCaseMedia(effectiveBoundCase.exam_id, sourcePath, "image");
        if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
        retainedSourcePath = archivedImage.sourcePath;
        retainedAssetUrl = await localMediaAssetUrl(archivedImage.sourcePath);
        retainedLabel = `${archivedImage.fileName} · 已导入当前病例`;
        setCaseImages((items) => [
          { ...archivedImage, assetUrl: retainedAssetUrl },
          ...items.filter((item) => item.sourceHash !== archivedImage.sourceHash),
        ]);
        setSelectedCaseImageHash(archivedImage.sourceHash);
        if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      }
      setCompetitionPrefill(demoPrefill);
      setLocalPreview({ kind: "image", sourcePath: retainedSourcePath, assetUrl: retainedAssetUrl, label: retainedLabel, isPdf: false });
      setTemporaryImageSourcePath(null);
      autoAnalysisSource.current = "";
      doctorEditedReviewFields.current.clear();
      setCaseDetailState("idle");
      setCaseDetailMessage("");
      setVideoInspection(null);
      setVideoAnalysis(initialVideoAnalysis);
      setVideoState("idle");
      setVideoMessage("");
      setVideoPositionMs(0);
      setVideoPlaybackReady(false);
      setVideoPlaybackRate(1);
      setSelectedVideoKeyframeId(null);
      setSelectedId(effectiveBoundCase?.exam_id || demoPrefill?.caseInfo.examId || "");
      setLocalCase(effectiveBoundCase || null);
      setGeneratedReport(null);
      setHistoricalReportLoadingId(null);
      setFusionConfirmation(null);
      setLocalReviewForm(!effectiveBoundCase && demoPrefill
        ? competitionPrefillReviewToForm(demoPrefill)
        : emptyReviewForm());
      setReviewFormBinding(null);
      if (!effectiveBoundCase) setCaseForm(demoPrefill
        ? {
            examId: demoPrefill.caseInfo.examId,
            patientId: demoPrefill.caseInfo.patientId,
            examType: demoPrefill.caseInfo.examType,
          }
        : { examId: suggestedExamId(), patientId: "", examType: "消化内镜检查" });
      setPendingCaseAction(null);
      setAnalysis({ ...initialAnalysis, message: "图片已载入，正在准备自动分析。" });
      setOcrAnalysis(initialOcrAnalysis);
      setCorrectedOcrText("");
      setFocusedFindingId(null);
      setOverlay(false);
      setPresentationMode(false);
      setPlaying(false);
      setTab("ai");
      resetViewer();
      if (demoPrefill && !effectiveBoundCase) {
        const ready = serviceState === "ready" ? "ready" : await checkLocalService();
        if (ready !== "ready") throw new Error("病例资料已识别，但本地服务尚未就绪，无法建立可追溯病例。");
        const detail = await ensureCompetitionCase(demoPrefill);
        if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
        setLocalCase(detail);
        setSelectedId(detail.exam_id);
        const archivedImage = await archiveCaseMedia(detail.exam_id, sourcePath, "image");
        if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
        const archivedAssetUrl = await localMediaAssetUrl(archivedImage.sourcePath);
        if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
        setLocalPreview({
          kind: "image",
          sourcePath: archivedImage.sourcePath,
          assetUrl: archivedAssetUrl,
          label: `${archivedImage.fileName} · 已导入当前病例`,
          isPdf: false,
        });
        setLocalReviewForm(detail.review ? reviewToForm(detail.review) : competitionPrefillReviewToForm(demoPrefill));
        setReviewFormBinding(reviewToBinding(detail.review));
        setCaseDetailState("ready");
        setCaseDetailMessage(`${demoPrefill.casePackage.title}已就绪；图片、四页签、报告与三维场景来自同一病例包。`);
        upsertCaseSummary(detail);
        void refreshCaseSummaries(undefined, true).catch(() => undefined);
        notify(`图片已识别：${demoPrefill.casePackage.title}。正在运行本地模型，四页签已先行预填。`);
      } else {
        void checkLocalService();
        notify(effectiveBoundCase ? `图片已载入并绑定病例 ${effectiveBoundCase.exam_id}，即将自动分析并预填复核草稿。` : "图片已载入；建立最少病例信息后将自动分析并预填复核草稿。 ");
      }
    } catch (error) {
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      notify(error instanceof Error ? error.message : "无法读取导入的本地图片，请使用“导入本地图片”重新选择。 ");
    }
  }, [abandonLocalTask, checkLocalService, ensureCompetitionCase, invalidateWorkspaceWrites, notify, refreshCaseSummaries, resetViewer, serviceState, upsertCaseSummary]);

  const loadLocalReport = useCallback(async (sourcePath: string, pickerOperation?: number, boundCase?: LocalCaseDetail | null) => {
    const operation = pickerOperation ?? ++filePickerSequence.current;
    const selection = ++caseSelectionSequence.current;
    try {
      abandonLocalTask();
      invalidateWorkspaceWrites();
      reportGenerationSequence.current += 1;
      fusionConfirmationSequence.current += 1;
      historicalReportSequence.current += 1;
      setReportGenerating(false);
      setFusionConfirming(false);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const name = sourcePath.split(/[\\/]/).pop() || "本地检查报告";
      const isPdf = /\.pdf$/i.test(sourcePath);
      const assetUrl = isPdf ? "" : await localMediaAssetUrl(sourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const sourceSha256 = await hashSelectedMedia(sourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const matchedPrefill = competitionPrefillForPath(sourcePath, sourceSha256);
      const demoPrefill = boundCase && matchedPrefill?.caseInfo.examId !== boundCase.exam_id ? null : matchedPrefill;
      const effectiveBoundCase = boundCase;
      setCompetitionPrefill(demoPrefill);
      setLocalPreview({ kind: "report", sourcePath, assetUrl, label: name, isPdf });
      autoAnalysisSource.current = "";
      doctorEditedReviewFields.current = new Set(effectiveBoundCase?.review ? ["decision", "note", "reviewedBy", "conclusion", "doctorResult", "recommendations", "dispositionAdvice", "structuredLesions"] : []);
      setCaseDetailState("idle");
      setCaseDetailMessage("");
      setVideoInspection(null);
      setVideoAnalysis(initialVideoAnalysis);
      setVideoState("idle");
      setVideoMessage("");
      setVideoPositionMs(0);
      setVideoPlaybackReady(false);
      setVideoPlaybackRate(1);
      setSelectedVideoKeyframeId(null);
      setSelectedId(effectiveBoundCase?.exam_id || demoPrefill?.caseInfo.examId || "");
      setLocalCase(effectiveBoundCase || null);
      setGeneratedReport(null);
      setHistoricalReportLoadingId(null);
      setFusionConfirmation(null);
      setLocalReviewForm(effectiveBoundCase?.review
        ? reviewToForm(effectiveBoundCase.review)
        : demoPrefill
          ? competitionPrefillReviewToForm(demoPrefill)
          : emptyReviewForm());
      setReviewFormBinding(reviewToBinding(effectiveBoundCase?.review));
      if (!effectiveBoundCase) setCaseForm(demoPrefill
        ? {
            examId: demoPrefill.caseInfo.examId,
            patientId: demoPrefill.caseInfo.patientId,
            examType: demoPrefill.caseInfo.examType,
          }
        : { examId: suggestedExamId(), patientId: "", examType: "消化内镜检查报告" });
      setPendingCaseAction(null);
      setAnalysis(initialAnalysis);
      setOcrAnalysis({ ...initialOcrAnalysis, message: isPdf ? "PDF 报告已载入，正在准备自动 OCR。" : "报告图片已载入，正在准备自动 OCR。" });
      setCorrectedOcrText("");
      setFocusedFindingId(null);
      setOverlay(Boolean(
        demoPrefill
        && demoPrefill.ai.findings.some((finding) => finding.box !== null),
      ));
      setPlaying(false);
      setTab("ai");
      resetViewer();
      if (demoPrefill && !effectiveBoundCase) {
        const ready = serviceState === "ready" ? "ready" : await checkLocalService();
        if (ready !== "ready") throw new Error("配套报告已识别，但本地服务尚未就绪，无法建立可追溯病例。");
        const detail = await ensureCompetitionCase(demoPrefill);
        if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
        setLocalCase(detail);
        setSelectedId(detail.exam_id);
        setLocalReviewForm(detail.review ? reviewToForm(detail.review) : competitionPrefillReviewToForm(demoPrefill));
        setReviewFormBinding(reviewToBinding(detail.review));
        setCaseDetailState("ready");
        setCaseDetailMessage(`${demoPrefill.casePackage.title}已就绪；报告、对应媒体、四页签和三维场景已对齐。`);
        upsertCaseSummary(detail);
        void refreshCaseSummaries(undefined, true).catch(() => undefined);
        notify(`配套报告已识别：${demoPrefill.casePackage.title}。正在运行OCR，完整病例草稿已先行预填。`);
      } else {
        void checkLocalService();
        notify(effectiveBoundCase ? `报告已载入并绑定病例 ${effectiveBoundCase.exam_id}，即将自动 OCR 并预填复核草稿。` : "报告已载入；建立最少病例信息后将自动 OCR、结构化并预填复核草稿。 ");
      }
    } catch (error) {
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      notify(error instanceof Error ? error.message : "无法读取导入的本地报告，请重新选择。 ");
    }
  }, [abandonLocalTask, checkLocalService, ensureCompetitionCase, invalidateWorkspaceWrites, notify, refreshCaseSummaries, resetViewer, serviceState, upsertCaseSummary]);

  const runVideoAnalysis = useCallback(async (
    sourceGrantId: string,
    inspection: VideoInspection,
    examId: string,
    operation: number,
    selection: number,
  ) => {
    const sequence = ++analysisSequence.current;
    setVideoAnalysis({ state: "preparing", progress: 5, message: "正在启动视频三模型随播识别。", result: null, error: null });
    setOverlay(true);
    try {
      const task = await api.startVideoAnalysis(sourceGrantId, inspection.video_session_id, examId);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current || sequence !== analysisSequence.current) {
        void api.cancelAnalysisTask(task.task_id).catch(() => undefined);
        return;
      }
      activeTaskId.current = task.task_id;
      activeTaskKind.current = "video";
      setVideoAnalysis({ state: "running", progress: task.progress, message: task.message, result: isVideoAnalysis(task.result) ? task.result : null, error: null });
      let videoFrameCursor = isVideoAnalysis(task.result) ? task.result.frames.length : 0;
      const controller = new AbortController();
      pollingController.current = controller;
      const completed = await api.waitForTask(task.task_id, {
        signal: controller.signal,
        pollIntervalMs: 350,
        videoFrameCursor: () => videoFrameCursor,
        onProgress: (currentTask) => {
          if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current || sequence !== analysisSequence.current) return;
          const partial = isVideoAnalysis(currentTask.result)
            && currentTask.result.exam_id === examId
            && currentTask.result.video_session_id === inspection.video_session_id
            ? currentTask.result
            : null;
          const delta = isVideoAnalysisProgressDelta(currentTask.result_delta)
            && currentTask.result_delta.exam_id === examId
            && currentTask.result_delta.video_session_id === inspection.video_session_id
            ? currentTask.result_delta
            : null;
          if (delta) {
            videoFrameCursor = Math.max(videoFrameCursor, delta.frame_cursor + delta.frames.length);
          } else if (partial) {
            videoFrameCursor = Math.max(videoFrameCursor, partial.frames.length);
          }
          setVideoAnalysis((previous) => ({
            state: "running",
            progress: currentTask.progress,
            message: currentTask.message,
            result: partial || (delta ? mergeVideoAnalysisProgress(previous.result, delta) : previous.result),
            error: null,
          }));
        },
      });
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current || sequence !== analysisSequence.current) return;
      activeTaskId.current = null;
      activeTaskKind.current = null;
      pollingController.current = null;
      const result = isVideoAnalysis(completed.result)
        && completed.result.exam_id === examId
        && completed.result.video_session_id === inspection.video_session_id
        ? completed.result
        : null;
      if (completed.state === "completed" && result) {
        setVideoAnalysis({ state: "completed", progress: 100, message: "视频三模型识别完成。", result, error: null });
        setVideoMessage(`视频 AI 已完成 ${result.sampled_frame_count} 个采样帧，形成 ${result.segments.length} 个待复核时间片。`);
        setOverlay(true);
        notify(result.segments.length
          ? `视频识别完成：发现 ${result.segments.length} 个需医生复核的时间片，可在时间轴点击定位。`
          : "视频识别完成：未发现达到当前息肉或残渣模型阈值的时间片，仍需医生通览原视频。");
        return;
      }
      if (completed.state === "cancelled") {
        setVideoAnalysis({ state: "cancelled", progress: 100, message: completed.message, result, error: null });
        return;
      }
      setVideoAnalysis({ state: "failed", progress: 100, message: completed.message, result, error: completed.error?.message || "视频 AI 未返回有效结果。" });
    } catch (error) {
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current || sequence !== analysisSequence.current || isAbort(error)) return;
      activeTaskId.current = null;
      activeTaskKind.current = null;
      pollingController.current = null;
      setVideoAnalysis((previous) => ({
        ...previous,
        state: "failed",
        progress: 100,
        message: "视频 AI 识别未完成。",
        error: error instanceof Error ? error.message : "本地视频分析服务发生未知错误。",
      }));
    }
  }, [api, notify]);

  const loadLocalVideo = useCallback(async (sourcePath: string, pickerOperation?: number, boundCase?: LocalCaseDetail | null) => {
    const operation = pickerOperation ?? ++filePickerSequence.current;
    const selection = ++caseSelectionSequence.current;
    const previousVideoResult = videoAnalysis.result;
    try {
      abandonLocalTask();
      invalidateWorkspaceWrites();
      reportGenerationSequence.current += 1;
      fusionConfirmationSequence.current += 1;
      historicalReportSequence.current += 1;
      setReportGenerating(false);
      setFusionConfirming(false);
      const sourceSha256 = await hashSelectedMedia(sourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const name = sourcePath.split(/[\\/]/).pop() || "本地内镜检查视频";
      const matchedPrefill = competitionPrefillForPath(sourcePath, sourceSha256);
      const demoPrefill = boundCase && matchedPrefill?.caseInfo.examId !== boundCase.exam_id ? null : matchedPrefill;
      let retainedSourcePath = sourcePath;
      let retainedLabel = name;
      if (boundCase) {
        const archivedVideo = await archiveCaseMedia(boundCase.exam_id, sourcePath, "video");
        retainedSourcePath = archivedVideo.sourcePath;
        retainedLabel = `${archivedVideo.fileName} · 已导入当前病例`;
      }
      const assetUrl = await localMediaAssetUrl(retainedSourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      setLocalPreview({ kind: "video", sourcePath: retainedSourcePath, assetUrl, label: retainedLabel, isPdf: false });
      setCaseDetailState("idle");
      setCaseDetailMessage("");
      setSelectedId(boundCase?.exam_id || "");
      setLocalCase(boundCase || null);
      setGeneratedReport(null);
      setHistoricalReportLoadingId(null);
      setFusionConfirmation(null);
      setLocalReviewForm(boundCase?.review ? reviewToForm(boundCase.review) : demoPrefill ? competitionPrefillReviewToForm(demoPrefill) : emptyReviewForm());
      setReviewFormBinding(reviewToBinding(boundCase?.review));
      setAnalysis(initialAnalysis);
      setVideoAnalysis(initialVideoAnalysis);
      setOcrAnalysis(initialOcrAnalysis);
      setCorrectedOcrText("");
      setFocusedFindingId(null);
      setOverlay(false);
      setPlaying(false);
      setVideoInspection(null);
      setReconstructionResult(null);
      setReconstructionTask({ running: false, progress: 0, message: "" });
      setVideoState("loading");
      setVideoMessage("正在读取真实视频元数据和关键帧。");
      setVideoPositionMs(0);
      setVideoPlaybackReady(false);
      setVideoPlaybackRate(1);
      setSelectedVideoKeyframeId(null);
      setVideoReviewForm({ label: "suspected_polyp", decision: "pending", note: "", reviewedBy: "", trainingCandidate: false });
      if (!boundCase) setCaseForm({
        examId: demoPrefill?.caseInfo.examId || suggestedExamId(),
        patientId: demoPrefill?.caseInfo.patientId || `LOCAL-${sourceSha256.slice(0, 12)}`,
        examType: demoPrefill?.caseInfo.examType || "消化内镜视频检查",
      });
      setTab("ai");
      resetViewer();
      if (serviceState !== "ready") await checkLocalService();
      const grant = await grantSelectedMedia(retainedSourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      if (grant.media_kind !== "video") throw new Error("所选资料未被本地服务识别为检查视频。");
      const inspection = await api.inspectVideo(grant.grant_id, 8, selectedCalibrationProfileId ? { calibrationProfileId: selectedCalibrationProfileId } : {});
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      setVideoInspection(inspection);
      setSelectedVideoKeyframeId(inspection.keyframes[0]?.keyframe_id || null);
      setCompetitionPrefill(demoPrefill);
      setCaseDetailState("loading");
      setCaseDetailMessage(boundCase ? `正在将视频绑定到当前病例 ${boundCase.exam_id}。` : "正在建立本地视频病例。");
      try {
        let detail = boundCase || (demoPrefill
          ? await ensureCompetitionCase(demoPrefill, inspection.video_session_id)
          : await api.createCase({
              exam_id: suggestedExamId(),
              patient_id: `LOCAL-${sourceSha256.slice(0, 12)}`,
              accession_number: sourceSha256.slice(0, 24),
              exam_type: "消化内镜视频检查",
              exam_time: "",
              actor: "local-user",
              video_session_id: inspection.video_session_id,
            }));
        if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current || !detail) return;
        if (!boundCase) {
          try {
            const archivedVideo = await archiveCaseMedia(detail.exam_id, sourcePath, "video");
            const archivedAssetUrl = await localMediaAssetUrl(archivedVideo.sourcePath);
            if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
            setLocalPreview({
              kind: "video",
              sourcePath: archivedVideo.sourcePath,
              assetUrl: archivedAssetUrl,
              label: `${archivedVideo.fileName} · 已导入当前病例`,
              isPdf: false,
            });
          } catch (archiveError) {
            notify(`视频病例已建立，但原视频复制失败：${archiveError instanceof Error ? archiveError.message : "仍可使用当前已授权视频继续查看。"}`);
          }
        }

        detail = await api.getCase(detail.exam_id);
        if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
        setLocalCase(detail);
        setSelectedId(detail.exam_id);
        setLocalReviewForm(detail.review ? reviewToForm(detail.review) : demoPrefill ? competitionPrefillReviewToForm(demoPrefill) : emptyReviewForm());
        setReviewFormBinding(reviewToBinding(detail.review));
        setCaseScope("active");
        setTab("ai");
        setCaseDetailState("ready");
        setCaseDetailMessage(`视频已绑定病例 ${detail.exam_id}，正在进行本地三模型随播识别。`);
        setVideoMessage("视频已载入，三模型正在后台连续分析；播放和拖动时间轴不会被阻塞。");
        upsertCaseSummary(detail);
        void refreshCaseSummaries(undefined, true).catch(() => undefined);
        const duplicateInCurrentSession = previousVideoResult?.exam_id === detail.exam_id
          && previousVideoResult.source_fingerprint.toLowerCase() === sourceSha256.toLowerCase();
        if (duplicateInCurrentSession) {
          setVideoAnalysis({ state: "completed", progress: 100, message: "该视频已完成本次识别。", result: previousVideoResult, error: null });
          notify("该视频已存在于当前病例，已直接恢复本次识别结果，不会重复运行。");
        } else {
          void runVideoAnalysis(grant.grant_id, inspection, detail.exam_id, operation, selection);
        }
      } catch (demoError) {
        if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
        setCaseDetailState("failed");
        setCaseDetailMessage(demoError instanceof Error ? demoError.message : "病例资料自动整理失败。");
        setVideoMessage(`${inspection.notice} 视频仍可查看，但未启动 AI 识别。`);
        notify(`视频已载入，但病例绑定失败：${demoError instanceof Error ? demoError.message : "请检查本地服务后重试。"}`);
      }
    } catch (error) {
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      setVideoState("failed");
      setVideoMessage(error instanceof Error ? error.message : "无法读取本地检查视频。");
      notify(error instanceof Error ? error.message : "无法读取本地检查视频。");
    }
  }, [abandonLocalTask, api, checkLocalService, ensureCompetitionCase, invalidateWorkspaceWrites, notify, refreshCaseSummaries, resetViewer, runVideoAnalysis, selectedCalibrationProfileId, serviceState, upsertCaseSummary, videoAnalysis.result]);

  const reinspectCurrentVideoWithCalibration = async () => {
    if (!localPreview || localPreview.kind !== "video") {
      notify("请先导入一段连续内镜检查视频，再选择设备档案。 ");
      return;
    }
    if (serviceState !== "ready") {
      notify("本地分析服务尚未就绪，正在重新检查。 ");
      void checkLocalService();
      return;
    }
    const operation = ++filePickerSequence.current;
    const selection = caseSelectionSequence.current;
    setReconstructionResult(null);
    setVideoState("loading");
    setVideoMessage("正在按所选设备档案重新检查视频；原始视频不会上传或覆盖。 ");
    try {
      const grant = await grantSelectedMedia(localPreview.sourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      if (grant.media_kind !== "video") throw new Error("当前资料不再是可用的内镜检查视频，请重新导入。 ");
      const inspection = await api.inspectVideo(grant.grant_id, 8, selectedCalibrationProfileId ? { calibrationProfileId: selectedCalibrationProfileId } : {});
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      setVideoInspection(inspection);
      setSelectedVideoKeyframeId(inspection.keyframes[0]?.keyframe_id || null);
      setVideoState("ready");
      setVideoMessage(inspection.notice);
      notify(inspection.calibration.state === "matched_validated"
        ? "视频已按已验证设备档案重新检查；后续相对点云会执行去畸变，但仍不提供毫米测量。"
        : inspection.calibration.message);
    } catch (error) {
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      setVideoState("failed");
      setVideoMessage(error instanceof Error ? error.message : "无法按设备档案重新检查当前视频。 ");
      notify(error instanceof Error ? error.message : "无法按设备档案重新检查当前视频。 ");
    }
  };

  useEffect(() => {
    let disposed = false;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let attempts = 0;
    const probe = async () => {
      const result = await checkLocalService();
      if (disposed || result === "ready") return;
      if (result === "stale") {
        retryTimer = setTimeout(() => void probe(), 250);
        return;
      }
      attempts += 1;
      if (attempts < 20) {
        retryTimer = setTimeout(() => void probe(), 750);
      } else {
        setServiceState("error");
        setServiceMessage("本地分析服务启动超时。请点击重试；若仍失败，请查看本地后端日志。");
      }
    };
    void probe();
    return () => {
      disposed = true;
      if (retryTimer) clearTimeout(retryTimer);
      abandonLocalTask();
    };
  }, [abandonLocalTask, checkLocalService]);

  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | undefined;
    void subscribeToLocalMediaDrop(
      "endoscopy-image",
      (sourcePath) => {
        if (!localCase) {
          setStandaloneCaseCreation(true);
          setCaseDialogOpen(true);
          notify("请先新建或选择一个病例，再拖入内镜图片。");
          return;
        }
        void loadLocalImage(sourcePath, undefined, localCase);
      },
      setDragActive,
    ).then((listener) => {
      if (disposed) listener();
      else unlisten = listener;
    }).catch(() => setDragActive(false));
    return () => {
      disposed = true;
      setDragActive(false);
      unlisten?.();
    };
  }, [loadLocalImage, localCase]);

  useEffect(() => {
    let disposed = false;
    if (!desktopRuntime || !localCase) {
      setCaseImages([]);
      setSelectedCaseImageHash("");
      return;
    }
    void listArchivedCaseImages(localCase.exam_id)
      .then(async (items) => Promise.all(items.map(async (item) => ({
        ...item,
        assetUrl: await localMediaAssetUrl(item.sourcePath),
      }))))
      .then((items) => {
        if (disposed) return;
        setCaseImages(items);
        setSelectedCaseImageHash((currentHash) => (
          items.some((item) => item.sourceHash === currentHash)
            ? currentHash
            : items[0]?.sourceHash || ""
        ));
      })
      .catch(() => {
        if (!disposed) setCaseImages([]);
      });
    return () => {
      disposed = true;
    };
  }, [desktopRuntime, localCase?.exam_id]);

  useEffect(() => {
    if (!playing || sourceMode !== "prototype") return;
    const timer = window.setInterval(() => setFrame((value) => (value + 1) % 120), 180);
    return () => window.clearInterval(timer);
  }, [playing, sourceMode]);

  useEffect(() => {
    if (sourceMode === "video" && videoInspection && videoPlaybackReady && videoState === "loading") {
      setVideoState("ready");
    }
  }, [sourceMode, videoInspection, videoPlaybackReady, videoState]);

  useEffect(() => {
    if (sourceMode === "video" && videoRef.current) videoRef.current.playbackRate = videoPlaybackRate;
  }, [sourceMode, videoPlaybackRate, videoPlaybackReady]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      if (event.ctrlKey && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "o") {
        event.preventDefault();
        if (!localCase) {
          setStandaloneCaseCreation(true);
          setCaseDialogOpen(true);
          notify("请先建立病例，再导入检查资料。");
        } else if (hasUnsavedReviewChanges) setPendingWorkspaceAction({ kind: "import" });
        else setImportCenterOpen(true);
        return;
      }
      if (event.key === "Escape" && importCenterOpen) {
        event.preventDefault();
        setImportCenterOpen(false);
        return;
      }
      const target = event.target instanceof HTMLElement ? event.target : null;
      if (target?.closest('input, textarea, select, button, [contenteditable="true"], [role="tab"], [role="separator"]')) return;
      if (event.key === " " && sourceMode === "prototype") { event.preventDefault(); setPlaying((value) => !value); }
      if (event.key === " " && sourceMode === "video") {
        event.preventDefault();
        const video = videoRef.current;
        if (video) video.paused ? void video.play().catch(() => notify("当前视频无法开始播放，请检查编码支持。")) : video.pause();
      }
      if (event.key === "ArrowLeft" && sourceMode === "prototype") setFrame((value) => Math.max(0, value - 1));
      if (event.key === "ArrowRight" && sourceMode === "prototype") setFrame((value) => Math.min(119, value + 1));
      if ((event.key === "ArrowLeft" || event.key === "ArrowRight") && sourceMode === "video" && videoInspection && videoRef.current) {
        const direction = event.key === "ArrowLeft" ? -1 : 1;
        const next = Math.max(0, Math.min(videoInspection.duration_ms, videoPositionMs + direction * 1000 / videoInspection.fps));
        videoRef.current.currentTime = next / 1000;
        setVideoPositionMs(next);
      }
      if (event.key.toLowerCase() === "o" && (sourceMode === "prototype" || (sourceMode === "image" && analysis.state === "completed"))) setOverlay((value) => !value);
      if (event.key.toLowerCase() === "f") void toggleFullscreen();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [analysis.state, hasUnsavedReviewChanges, importCenterOpen, localCase, sourceMode, videoInspection, videoPositionMs]);

  const toggleFullscreen = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await viewerRef.current?.requestFullscreen();
    } catch {
      notify("当前容器不支持全屏，请在桌面工作站中使用全屏阅片。");
    }
  };

  const startPanelResize = (side: "left" | "right") => (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const initialPointer = event.clientX;
    const initialWidth = side === "left" ? leftWidth : rightWidth;
    const onMove = (move: PointerEvent) => {
      const delta = move.clientX - initialPointer;
      if (side === "left") setLeftWidth(Math.min(MAX_LEFT_WIDTH, Math.max(MIN_LEFT_WIDTH, initialWidth + delta)));
      else setRightWidth(Math.min(MAX_RIGHT_WIDTH, Math.max(MIN_RIGHT_WIDTH, initialWidth - delta)));
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const resizePanelWithKeyboard = (side: "left" | "right") => (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const direction = event.key === "ArrowRight" ? 1 : -1;
    if (side === "left") setLeftWidth((value) => Math.min(MAX_LEFT_WIDTH, Math.max(MIN_LEFT_WIDTH, value + direction * 12)));
    else setRightWidth((value) => Math.min(MAX_RIGHT_WIDTH, Math.max(MIN_RIGHT_WIDTH, value - direction * 12)));
  };

  const startPan = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || sourceMode === "video") return;
    const start = { x: event.clientX, y: event.clientY, offsetX: imageOffset.x, offsetY: imageOffset.y };
    const onMove = (move: PointerEvent) => setImageOffset({ x: start.offsetX + move.clientX - start.x, y: start.offsetY + move.clientY - start.y });
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const updateReview = (change: Partial<PrototypeReview>) => {
    setReviews((value) => ({ ...value, [current.id]: { ...currentReview, ...change } }));
  };

  const importLocalImage = async (createNewExam = false) => {
    if (createNewExam || !localCase) {
      setStandaloneCaseCreation(true);
      setCaseDialogOpen(true);
      notify("请先建立病例。病例创建完成后，可一次选择多张内镜图片。");
      return;
    }
    const operation = ++filePickerSequence.current;
    const boundCase = localCase;
    reportGenerationSequence.current += 1;
    fusionConfirmationSequence.current += 1;
    historicalReportSequence.current += 1;
    setReportGenerating(false);
    setFusionConfirming(false);
    setHistoricalReportLoadingId(null);
    const archived: ArchivedCaseMedia[] = [];
    try {
      const selected = await chooseLocalMediaBatch("endoscopy-image");
      if (operation !== filePickerSequence.current || !selected.length) return;
      const unique = [...new Map(selected.map((path) => [path.toLowerCase(), path])).values()].slice(0, 50);
      for (const sourcePath of unique) {
        if (operation !== filePickerSequence.current) return;
        const item = await archiveCaseMedia(boundCase.exam_id, sourcePath, "image");
        if (!archived.some((existing) => existing.sourceHash === item.sourceHash)) archived.push(item);
      }
      if (operation !== filePickerSequence.current || !archived.length) return;
      const archivedWithAssets = await Promise.all(archived.map(async (item) => ({
        ...item,
        assetUrl: await localMediaAssetUrl(item.sourcePath),
      })));
      const existingHashes = new Set([
        ...caseImages.map((item) => item.sourceHash.toLowerCase()),
        ...boundCase.image_analyses.map((record) => record.source_hash?.toLowerCase()).filter((value): value is string => Boolean(value)),
      ]);
      const newlyImported = archivedWithAssets.filter((item) => !existingHashes.has(item.sourceHash.toLowerCase()));
      setCaseImages((items) => [
        ...archivedWithAssets,
        ...items.filter((item) => !archived.some((added) => added.sourceHash === item.sourceHash)),
      ]);
      if (!newlyImported.length) {
        notify(archivedWithAssets.length === 1
          ? "该图片已存在于当前病例中，可直接从中央影像条打开，不会重复分析。"
          : "所选图片均已存在于当前病例中，本次未重复导入或分析。");
        return;
      }
      await loadLocalImage(newlyImported[0].sourcePath, operation, boundCase);
      notify(newlyImported.length === 1
        ? `图片已导入病例 ${boundCase.exam_id}，正在进行本地 AI 分析。`
        : `已向病例 ${boundCase.exam_id} 导入 ${newlyImported.length} 张新图片。当前先分析第 1 张，可在影像下方切换其余图片。`);
    } catch (error) {
      if (operation !== filePickerSequence.current) return;
      if (archived.length) {
        const retained = await Promise.all(archived.map(async (item) => ({
          ...item,
          assetUrl: await localMediaAssetUrl(item.sourcePath),
        }))).catch(() => []);
        if (retained.length) {
          setCaseImages((items) => [
            ...retained,
            ...items.filter((item) => !retained.some((added) => added.sourceHash === item.sourceHash)),
          ]);
        }
        notify(`已成功导入 ${archived.length} 张图片，后续文件导入失败；已保留成功部分，可稍后继续。`);
        return;
      }
      notify(error instanceof Error ? error.message : "无法打开本地图片。");
    }
  };

  const chooseBatchImages = async () => {
    if (batchAnalysisRunning) return;
    try {
      const selected = await chooseLocalMediaBatch("endoscopy-image");
      if (!selected.length) return;
      const unique = [...new Map(selected.map((path) => [path.toLowerCase(), path])).values()];
      const bounded = unique.slice(0, 200);
      batchAnalysisSequence.current += 1;
      batchCancelRequested.current = false;
      batchCurrentTaskId.current = null;
      setBatchAnalysisItems(bounded.map((sourcePath) => ({
        id: crypto.randomUUID(),
        sourcePath,
        label: sourcePath.split(/[\\/]/).pop() || "本地内镜图片",
        state: "queued",
        progress: 0,
        message: "等待本机分析。",
        result: null,
        error: null,
      })));
      setBatchAnalysisOpen(true);
      if (unique.length > bounded.length) notify(`本批已载入前 ${bounded.length} 张图片，其余图片未加入；请分批分析。`);
      else notify(`已载入 ${bounded.length} 张内镜图片，确认后开始批量分析。`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法选择批量内镜图片。");
    }
  };

  const chooseCalibrationImages = async () => {
    if (calibrationTask.running) return;
    try {
      const selected = await chooseLocalMediaBatch("endoscopy-image");
      if (!selected.length) return;
      const unique = [...new Map(selected.map((path) => [path.toLowerCase(), path])).values()];
      const bounded = unique.slice(0, 40);
      setCalibrationImagePaths(bounded);
      setCalibrationResult(null);
      setCalibrationTask({ running: false, progress: 0, message: "已更新棋盘格照片，等待开始标定。" });
      if (unique.length > bounded.length) notify(`标定一次最多使用 40 张照片，已保留前 ${bounded.length} 张。`);
      else notify(`已选择 ${bounded.length} 张棋盘格照片。至少需要 10 张清晰、分辨率一致的照片。`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法选择棋盘格标定照片。");
    }
  };

  const startCheckerboardCalibration = async () => {
    if (calibrationTask.running) return;
    if (calibrationImagePaths.length < 10) {
      notify("请至少选择 10 张清晰、分辨率一致的棋盘格照片。");
      return;
    }
    if (!calibrationForm.deviceLabel.trim()) {
      notify("请填写设备名称，便于后续为正确的内镜设备选择标定档案。");
      return;
    }
    if (serviceState !== "ready") {
      notify("本地分析服务尚未就绪，正在重新检查。");
      void checkLocalService();
      return;
    }
    const sequence = ++calibrationSequence.current;
    setCalibrationResult(null);
    setCalibrationTask({ running: true, progress: 3, message: "正在授权本次本机棋盘格照片。" });
    try {
      const grantIds: string[] = [];
      for (const [index, sourcePath] of calibrationImagePaths.entries()) {
        const grant = await grantSelectedMedia(sourcePath);
        if (sequence !== calibrationSequence.current) return;
        if (grant.media_kind !== "image") throw new Error("选择的标定资料不是图片，请重新选择棋盘格照片。");
        grantIds.push(grant.grant_id);
        setCalibrationTask({ running: true, progress: 4 + Math.round((index + 1) / calibrationImagePaths.length * 31), message: `正在授权标定照片 ${index + 1}/${calibrationImagePaths.length}。` });
      }
      const task = await api.startCheckerboardCalibration({
        source_grant_ids: grantIds,
        device_label: calibrationForm.deviceLabel.trim(),
        board_columns: calibrationForm.boardColumns,
        board_rows: calibrationForm.boardRows,
        square_size_mm: calibrationForm.squareSizeMm,
        field_of_view_degrees: calibrationForm.fieldOfViewDegrees,
        illumination_profile: calibrationForm.illuminationProfile.trim() || "unknown",
        optical_metadata_source: calibrationForm.opticalMetadataSource,
      });
      if (sequence !== calibrationSequence.current) return;
      setCalibrationTask({ running: true, progress: task.progress, message: task.message });
      const completed = await api.waitForTask(task.task_id, {
        onProgress: (currentTask) => {
          if (sequence !== calibrationSequence.current) return;
          setCalibrationTask({ running: currentTask.state === "queued" || currentTask.state === "running", progress: currentTask.progress, message: currentTask.message });
        },
      });
      if (sequence !== calibrationSequence.current) return;
      if (completed.state === "completed" && isCheckerboardCalibrationResult(completed.result)) {
        const result = completed.result;
        setCalibrationResult(result);
        setCalibrationProfiles((profiles) => [result.profile, ...profiles.filter((profile) => profile.profile_id !== result.profile.profile_id)]);
        setSelectedCalibrationProfileId(result.profile.profile_id);
        setCalibrationTask({ running: false, progress: 100, message: result.message });
        notify(result.validation_state === "validated"
          ? "设备档案已验证并设为当前档案。重新检查当前视频后，系统才会使用它进行去畸变和相对建图。"
          : "设备档案已保存为草稿，因质量校验未通过，不能用于视频空间建图。请补拍棋盘格照片后重试。");
        return;
      }
      setCalibrationTask({ running: false, progress: 100, message: completed.error?.message || completed.message || "设备标定未完成。" });
    } catch (error) {
      if (sequence !== calibrationSequence.current) return;
      setCalibrationTask({ running: false, progress: 100, message: error instanceof Error ? error.message : "设备标定未完成。" });
    }
  };

  const updateBatchAnalysisItem = (id: string, change: Partial<BatchAnalysisItem>) => {
    setBatchAnalysisItems((items) => items.map((item) => item.id === id ? { ...item, ...change } : item));
  };

  const runBatchAnalysis = async () => {
    if (batchAnalysisRunning || !batchAnalysisItems.some((item) => item.state !== "completed")) return;
    if (caseAnalysisBusy) {
      notify("当前单图或 OCR 任务尚未结束，请完成或取消后再启动批量分析。 ");
      return;
    }
    if (serviceState !== "ready") {
      notify("本地分析服务尚未就绪，正在重新检查。");
      void checkLocalService();
      return;
    }
    const sequence = ++batchAnalysisSequence.current;
    batchCancelRequested.current = false;
    setBatchAnalysisRunning(true);
    setBatchAnalysisItems((items) => items.map((item) => item.state === "completed" ? item : { ...item, state: "queued", progress: 0, message: "等待本机分析。", error: null }));
    try {
      for (const item of batchAnalysisItems) {
        if (sequence !== batchAnalysisSequence.current || batchCancelRequested.current) break;
        if (item.state === "completed") continue;
        updateBatchAnalysisItem(item.id, { state: "authorizing", progress: 5, message: "正在授权本次本地文件访问。", error: null });
        try {
          const grant = await grantSelectedMedia(item.sourcePath);
          if (sequence !== batchAnalysisSequence.current || batchCancelRequested.current) break;
          const task = await api.startImageAnalysis(grant.grant_id);
          if (sequence !== batchAnalysisSequence.current) break;
          batchCurrentTaskId.current = task.task_id;
          updateBatchAnalysisItem(item.id, { state: "running", progress: task.progress, message: task.message });
          const completed = await api.waitForTask(task.task_id, {
            onProgress: (currentTask) => {
              if (sequence !== batchAnalysisSequence.current) return;
              updateBatchAnalysisItem(item.id, { state: "running", progress: currentTask.progress, message: currentTask.message });
            },
          });
          if (sequence !== batchAnalysisSequence.current) break;
          batchCurrentTaskId.current = null;
          if (completed.state === "completed" && isImageAnalysis(completed.result)) {
            updateBatchAnalysisItem(item.id, { state: "completed", progress: 100, message: completed.message, result: completed.result, error: null });
          } else if (completed.state === "cancelled") {
            updateBatchAnalysisItem(item.id, { state: "cancelled", progress: 100, message: completed.message, result: null, error: null });
          } else {
            updateBatchAnalysisItem(item.id, { state: "failed", progress: 100, message: completed.message, result: null, error: completed.error?.message || "本地分析未返回有效结果。" });
          }
        } catch (error) {
          if (sequence !== batchAnalysisSequence.current) break;
          batchCurrentTaskId.current = null;
          updateBatchAnalysisItem(item.id, { state: batchCancelRequested.current ? "cancelled" : "failed", progress: 100, message: batchCancelRequested.current ? "批量任务已取消。" : "本地分析未完成。", result: null, error: batchCancelRequested.current ? null : error instanceof Error ? error.message : "本地分析服务发生未知错误。" });
        }
      }
    } finally {
      if (sequence === batchAnalysisSequence.current) {
        batchCurrentTaskId.current = null;
        setBatchAnalysisItems((items) => items.map((item) => batchCancelRequested.current && ["queued", "authorizing", "running"].includes(item.state) ? { ...item, state: "cancelled", progress: 100, message: "批量任务已取消。", error: null } : item));
        setBatchAnalysisRunning(false);
        notify(batchCancelRequested.current ? "已取消剩余批量任务，已完成结果仍可查看。" : "批量分析已结束；可点击已完成项目进入中央阅片区。 ");
      }
    }
  };

  const cancelBatchAnalysis = async () => {
    if (!batchAnalysisRunning) return;
    batchCancelRequested.current = true;
    const taskId = batchCurrentTaskId.current;
    if (taskId) {
      try { await api.cancelAnalysisTask(taskId); }
      catch { notify("已停止继续排队；当前模型调用结束后将丢弃其结果。 "); }
    }
  };

  const openBatchAnalysisResult = async (item: BatchAnalysisItem) => {
    if (!item.result || batchAnalysisRunning) return;
    const operation = ++filePickerSequence.current;
    const selection = ++caseSelectionSequence.current;
    abandonLocalTask();
    invalidateWorkspaceWrites();
    try {
      const assetUrl = await localMediaAssetUrl(item.sourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      setLocalPreview({ kind: "image", sourcePath: item.sourcePath, assetUrl, label: `${item.label} · 批量分析结果`, isPdf: false });
      setSelectedId("");
      setLocalCase(null);
      setGeneratedReport(null);
      setFusionConfirmation(null);
      setAnalysis({ state: "completed", progress: 100, message: "批量分析结果已载入。", result: item.result, error: null });
      setOcrAnalysis(initialOcrAnalysis);
      setCorrectedOcrText("");
      setLocalReviewForm(buildAiReviewPrefill(emptyReviewForm(), item.result, null, true));
      doctorEditedReviewFields.current.clear();
      setReviewFormBinding(null);
      setCaseForm({ examId: suggestedExamId(), patientId: "", examType: "消化内镜检查" });
      setFocusedFindingId(null);
      setOverlay(true);
      setPlaying(false);
      setTab("doctor");
      setBatchAnalysisOpen(false);
      resetViewer();
      notify("已载入该图片的批量分析结果；如需归档，请建立病例后重新执行一次分析。 ");
    } catch (error) {
      if (operation === filePickerSequence.current && selection === caseSelectionSequence.current) notify(error instanceof Error ? error.message : "无法打开批量分析结果。 ");
    }
  };

  const reauthorizeHistoricalImage = async () => {
    if (!localCase) return;
    const operation = ++filePickerSequence.current;
    const selection = caseSelectionSequence.current;
    try {
      const preferredHash = selectedCaseImageHash
        || localCase.image_analyses.at(-1)?.source_hash
        || "";
      const preferredImage = caseImages.find((item) => (
        preferredHash && item.sourceHash.toLowerCase() === preferredHash.toLowerCase()
      )) || caseImages[0];
      if (preferredImage) {
        await openCaseImage(preferredImage);
        setPresentationMode(false);
        notify("已从本地病例资料夹恢复所选原图及其对应的 AI 标注。");
        return;
      }
      const archived = await getArchivedCaseImage(localCase.exam_id);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      if (archived) {
        const assetUrl = await localMediaAssetUrl(archived.sourcePath);
        if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
        const matched = localCase.image_analyses.find((record) => (
          record.source_hash?.toLowerCase() === archived.sourceHash.toLowerCase()
        ));
        if (matched) {
          await openCaseImage({ ...archived, assetUrl });
          notify("已从本地病例资料夹恢复原图及其对应的 AI 标注。");
          return;
        }
        setLocalPreview({ kind: "history", sourcePath: archived.sourcePath, assetUrl, label: `${archived.fileName} · 本地病例原图`, isPdf: false });
        setPresentationMode(false);
        setOverlay(false);
        setAnalysis({ ...initialAnalysis, message: "已恢复原图，但未找到与该文件哈希一致的 AI 运行记录；未显示其他图片的标注。" });
        setLocalReviewForm(emptyReviewForm());
        setReviewFormBinding(null);
        doctorEditedReviewFields.current.clear();
        resetViewer();
        notify("已恢复原图；该图片没有可核对的对应 AI 标注，因此未显示标注层。");
        return;
      }
      if (!localCase.ai_analysis) {
        notify("该病例尚未归档可打开的原图。请将原图片重新导入当前病例；导入后会自动保存到病例资料夹。");
        return;
      }
      const sourcePath = await chooseLocalMedia("endoscopy-image");
      if (!sourcePath || operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const grant = await grantSelectedMedia(sourcePath);
      const verified = await api.reauthorizeHistoricalImage(localCase.exam_id, grant.grant_id);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current || verified.exam_id !== localCase.exam_id || !verified.verified) return;
      const archivedAfterVerification = await archiveCaseMedia(localCase.exam_id, sourcePath, "image");
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const assetUrl = await localMediaAssetUrl(archivedAfterVerification.sourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      setLocalPreview({ kind: "history", sourcePath: archivedAfterVerification.sourcePath, assetUrl, label: `${verified.file_name} · 已核对并归档的历史原图`, isPdf: false });
      setPresentationMode(false);
      setOverlay(true);
      resetViewer();
      notify("原始影像 SHA-256 与当前病例 AI 运行一致，已归档到本地病例资料夹并恢复阅片与标注显示。");
    } catch (error) {
      if (operation === filePickerSequence.current && selection === caseSelectionSequence.current) notify(error instanceof Error ? error.message : "原始影像核对失败。 ");
    }
  };

  const reauthorizeHistoricalVideo = async () => {
    if (!localCase) return;
    const operation = ++filePickerSequence.current;
    const selection = caseSelectionSequence.current;
    const targetExamId = localCase.exam_id;
    try {
      const archived = await getArchivedCaseVideo(targetExamId);
      const hasBoundVideoEvidence = Boolean(localCase.video_keyframe_reviews.length || localCase.reconstruction_records.length);
      if (!archived && !hasBoundVideoEvidence) {
        notify("该早期病例没有已归档原视频或可核对的视频记录，无法安全恢复。请重新导入视频并建立新病例。");
        return;
      }
      const sourcePath = archived?.sourcePath || await chooseLocalMedia("endoscopy-video");
      if (!sourcePath || operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const grant = await grantSelectedMedia(sourcePath);
      let restored: VideoInspection;
      let restoredReviewCount = 0;
      if (hasBoundVideoEvidence) {
        const verified = await api.reauthorizeHistoricalVideo(targetExamId, grant.grant_id, 8);
        if (verified.exam_id !== targetExamId || !verified.verified) return;
        restored = verified;
        restoredReviewCount = verified.restored_review_count;
      } else {
        restored = await api.inspectVideo(grant.grant_id, 8);
      }
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const stored = archived || await archiveCaseMedia(targetExamId, sourcePath, "video");
      const assetUrl = await localMediaAssetUrl(stored.sourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      setLocalPreview({ kind: "video", sourcePath: stored.sourcePath, assetUrl, label: `${restored.file_name} · 已归档历史视频`, isPdf: false });
      setPresentationMode(false);
      setVideoInspection(restored);
      setVideoState("loading");
      setVideoMessage(restored.notice);
      setVideoPositionMs(0);
      setVideoPlaybackReady(false);
      setSelectedVideoKeyframeId(restored.keyframes[0]?.keyframe_id || null);
      setOverlay(false);
      setTab("doctor");
      resetViewer();
      notify(archived
        ? `已从病例资料夹恢复原视频、时间轴和 ${restoredReviewCount} 条医生复核记录。`
        : `原视频 SHA-256 与病例绑定一致，已归档到病例资料夹并恢复 ${restoredReviewCount} 条医生复核记录。`);
    } catch (error) {
      if (operation === filePickerSequence.current && selection === caseSelectionSequence.current) notify(error instanceof Error ? error.message : "历史视频核对失败。 ");
    }
  };

  const restoreHistoricalReport = async () => {
    if (!localCase?.ocr_analysis) return;
    const operation = ++filePickerSequence.current;
    const selection = caseSelectionSequence.current;
    try {
      const archived = await getArchivedCaseReport(localCase.exam_id);
      if (!archived || operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) {
        notify("该早期病例没有已归档原始报告。OCR 文字和结构化结果仍可查看，也可从病例资料夹核对现有资料。");
        return;
      }
      const assetUrl = await localMediaAssetUrl(archived.sourcePath);
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      const isPdf = archived.fileName.toLocaleLowerCase().endsWith(".pdf");
      setLocalPreview({ kind: "history", sourcePath: archived.sourcePath, assetUrl, label: `${archived.fileName} · 本地病例原始报告`, isPdf });
      setPresentationMode(false);
      setOverlay(false);
      resetViewer();
      notify(isPdf ? "已从病例资料夹恢复原始 PDF 报告。" : "已从病例资料夹恢复原始报告图片。");
    } catch (error) {
      if (operation === filePickerSequence.current && selection === caseSelectionSequence.current) {
        notify(error instanceof Error ? error.message : "原始报告恢复失败。");
      }
    }
  };

  const restoreArchivedReconstruction = async (reconstructionId: string) => {
    if (!localCase || !videoInspection || sourceMode !== "video") {
      notify("请先重新授权并载入该病例原始检查视频，再恢复空间记录。");
      return;
    }
    try {
      const restored = await api.restoreHistoricalReconstruction(localCase.exam_id, videoInspection.video_session_id, reconstructionId);
      if (!isReconstructionResult(restored)) throw new Error("已归档空间记录格式无效，未予显示。");
      setReconstructionResult(restored);
      setReconstructionOpen(true);
      notify("已按同一原始视频恢复归档相对空间记录；请结合来源帧复核。");
    } catch (error) {
      notify(error instanceof Error ? error.message : "空间记录恢复失败。");
    }
  };

  const importLocalReport = async () => {
    if (!localCase) {
      setStandaloneCaseCreation(true);
      setCaseDialogOpen(true);
      notify("请先新建或选择一个病例，再导入检查报告。");
      return;
    }
    const operation = ++filePickerSequence.current;
    const boundCase = localCase;
    reportGenerationSequence.current += 1;
    fusionConfirmationSequence.current += 1;
    historicalReportSequence.current += 1;
    setReportGenerating(false);
    setFusionConfirming(false);
    setHistoricalReportLoadingId(null);
    try {
      const sourcePath = await chooseLocalMedia("report-document");
      if (operation !== filePickerSequence.current || !sourcePath) return;
      await loadLocalReport(sourcePath, operation, boundCase);
    } catch (error) {
      if (operation !== filePickerSequence.current) return;
      notify(error instanceof Error ? error.message : "无法打开本地检查报告。");
    }
  };

  const importLocalVideo = async () => {
    if (!localCase) {
      setStandaloneCaseCreation(true);
      setCaseDialogOpen(true);
      notify("请先新建或选择一个病例，再导入检查视频。");
      return;
    }
    const operation = ++filePickerSequence.current;
    const boundCase = localCase;
    reportGenerationSequence.current += 1;
    fusionConfirmationSequence.current += 1;
    historicalReportSequence.current += 1;
    setReportGenerating(false);
    setFusionConfirming(false);
    setHistoricalReportLoadingId(null);
    try {
      const sourcePath = await chooseLocalMedia("endoscopy-video");
      if (operation !== filePickerSequence.current || !sourcePath) return;
      await loadLocalVideo(sourcePath, operation, boundCase);
    } catch (error) {
      if (operation !== filePickerSequence.current) return;
      notify(error instanceof Error ? error.message : "无法打开本地检查视频。");
    }
  };

  const seekVideo = (milliseconds: number) => {
    if (!videoRef.current || !videoInspection) return;
    const next = Math.max(0, Math.min(videoInspection.duration_ms, milliseconds));
    videoRef.current.currentTime = next / 1000;
    setVideoPositionMs(next);
  };

  const toggleVideoPlayback = () => {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused) void video.play().catch(() => notify("当前视频无法开始播放，请检查编码支持。"));
    else video.pause();
  };

  const startLocalAnalysis = async (examIdOverride?: string | null) => {
    if (!localPreview || localPreview.kind !== "image") {
      notify("请先导入一张内镜图片。");
      return;
    }
    const temporaryOnly = examIdOverride === null;
    const targetExamId = temporaryOnly ? undefined : examIdOverride || localCase?.exam_id;
    if (!targetExamId && !temporaryOnly) {
      setPendingCaseAction(null);
      setStandaloneCaseCreation(true);
      setCaseDialogOpen(true);
      notify("请先建立病例，再导入并分析图片。");
      return;
    }
    if (serviceState !== "ready") {
      notify("本地分析服务尚未就绪，正在重新检查。");
      void checkLocalService();
      return;
    }
    abandonLocalTask();
    reportGenerationSequence.current += 1;
    fusionConfirmationSequence.current += 1;
    historicalReportSequence.current += 1;
    setReportGenerating(false);
    setFusionConfirming(false);
    const sequence = ++analysisSequence.current;
    const source = localPreview;
    setTemporaryImageSourcePath(null);
    setGeneratedReport(null);
    setHistoricalReportLoadingId(null);
    setFusionConfirmation(null);
    setFocusedFindingId(null);
    setAnalysis({ state: "preparing", progress: 5, message: "正在授权本次本地文件访问。", result: null, error: null });
    setOverlay(false);
    try {
      const archivedSource = targetExamId
        ? await archiveCaseMedia(targetExamId, source.sourcePath, "image")
        : null;
      const analysisSourcePath = archivedSource?.sourcePath || source.sourcePath;
      if (archivedSource) {
        const assetUrl = await localMediaAssetUrl(archivedSource.sourcePath);
        if (sequence !== analysisSequence.current) return;
        setLocalPreview({ ...source, sourcePath: archivedSource.sourcePath, assetUrl, label: `${archivedSource.fileName} · 已归档到当前病例` });
      }
      const grant = await grantSelectedMedia(analysisSourcePath);
      if (sequence !== analysisSequence.current) return;
      const task = await api.startImageAnalysis(grant.grant_id, targetExamId ? { examId: targetExamId } : {});
      if (sequence !== analysisSequence.current) {
        void api.cancelAnalysisTask(task.task_id).catch(() => undefined);
        return;
      }
      activeTaskId.current = task.task_id;
      activeTaskKind.current = "image";
      setAnalysis({ state: "running", progress: task.progress, message: task.message, result: null, error: null });
      const controller = new AbortController();
      pollingController.current = controller;
      const completed = await api.waitForTask(task.task_id, {
        signal: controller.signal,
        onProgress: (currentTask) => {
          if (sequence !== analysisSequence.current) return;
          setAnalysis((previous) => ({
            ...previous,
            state: currentTask.state === "queued" || currentTask.state === "running" ? "running" : previous.state,
            progress: currentTask.progress,
            message: currentTask.message,
          }));
        },
      });
      if (sequence !== analysisSequence.current) return;
      activeTaskId.current = null;
      activeTaskKind.current = null;
      pollingController.current = null;
      if (completed.state === "completed" && isImageAnalysis(completed.result)) {
        const imageResult = completed.result;
        const stored = Boolean(imageResult.persistence?.stored && imageResult.persistence.ai_run_id);
        const temporaryResult = temporaryOnly || !stored;
        setAnalysis({ state: "completed", progress: 100, message: completed.message, result: imageResult, error: null });
        setTemporaryImageSourcePath(temporaryResult ? source.sourcePath : null);
        if (stored) {
          setLocalCase((previous) => previous ? { ...previous, ai_analysis: imageResult } : previous);
          const persistedExamId = imageResult.persistence?.exam_id || localCase?.exam_id;
          if (persistedExamId) {
            void saveCaseResultSnapshot(persistedExamId, "ai-analysis", imageResult).catch(() => undefined);
            applyCaseStatus(persistedExamId, "pending_review");
            void api.getCase(persistedExamId).then((detail) => {
              setLocalCase((previous) => previous?.exam_id === detail.exam_id ? detail : previous);
              upsertCaseSummary(detail);
            }).catch(() => undefined);
          }
          void refreshCaseSummaries(undefined, true).catch(() => undefined);
          setLocalReviewForm((previous) => buildAiReviewPrefill(previous, imageResult, localCase?.ocr_analysis || null, true, doctorEditedReviewFields.current));
        } else {
          doctorEditedReviewFields.current.clear();
          setLocalReviewForm(emptyReviewForm());
          setReviewFormBinding(null);
        }
        setOverlay(true);
        setTab(temporaryResult ? "ai" : "report");
        if (temporaryResult) {
          notify("临时分析完成：可查看标注和复核建议；结果未写入病例库。");
          return;
        }
        notify(imageResult.status === "quality_insufficient"
          ? "当前图片质量不足，本次不可判读；请重新上传清晰、完整且无遮挡的内镜原图。"
          : imageResult.status === "no_clear_finding"
            ? "分析完成：当前图片未达到息肉或残渣模型提示阈值；不能据此排除其他病变。"
            : "分析完成：请在右侧查看息肉或残渣相关需复核发现。");
        return;
      }
      if (completed.state === "cancelled") {
        setAnalysis({ state: "cancelled", progress: 100, message: completed.message, result: null, error: null });
        return;
      }
      setAnalysis({ state: "failed", progress: 100, message: completed.message, result: null, error: completed.error?.message || "本地分析未返回有效结果。", errorCode: completed.error?.code || null });
    } catch (error) {
      if (sequence !== analysisSequence.current || isAbort(error)) return;
      activeTaskId.current = null;
      activeTaskKind.current = null;
      pollingController.current = null;
      const errorCode = error && typeof error === "object" && "code" in error && typeof error.code === "string" ? error.code : null;
      const errorMessage = errorCode === "INVALID_LOCAL_FILE"
        ? "所选图片的本地访问已失效，或文件在导入后发生了移动或变化。请重新选择图片，系统会继续写入当前病例。"
        : error instanceof Error ? error.message : "本地分析服务发生未知错误。";
      setAnalysis({ state: "failed", progress: 100, message: "本地分析未完成。", result: null, error: errorMessage, errorCode });
    }
  };

  const runLocalOcr = async (mode: OcrAnalysisMode, examIdOverride?: string) => {
    if (!localPreview || localPreview.kind !== "report") {
      notify("请先导入一份检查报告图片或 PDF。 ");
      return;
    }
    const correctedText = correctedOcrText.trim();
    if (mode === "reanalyze" && !correctedText) {
      notify("请先粘贴或填写非空报告文字，再根据修订文字分析。");
      return;
    }
    const targetExamId = examIdOverride || localCase?.exam_id;
    if (!targetExamId) {
      setPendingCaseAction(mode === "recognize" ? "ocr" : "ocr-reanalyze");
      setCaseDialogOpen(true);
      notify(mode === "recognize"
        ? "请先填写最少病例信息；建立后将自动继续本次报告 OCR。"
        : "请先填写最少病例信息；建立后将直接分析当前修订文字。");
      return;
    }
    if (serviceState !== "ready") {
      notify("本地分析服务尚未就绪，正在重新检查。");
      void checkLocalService();
      return;
    }
    abandonLocalTask();
    reportGenerationSequence.current += 1;
    fusionConfirmationSequence.current += 1;
    historicalReportSequence.current += 1;
    setReportGenerating(false);
    setFusionConfirming(false);
    const sequence = ++analysisSequence.current;
    const source = localPreview;
    setGeneratedReport(null);
    setHistoricalReportLoadingId(null);
    setFusionConfirmation(null);
    setFocusedFindingId(null);
    setOcrAnalysis({ state: "preparing", progress: 5, message: "正在授权本次本地报告访问。", result: null, error: null });
    try {
      const archivedSource = mode === "recognize"
        ? await archiveCaseMedia(targetExamId, source.sourcePath, "report")
        : null;
      const analysisSourcePath = archivedSource?.sourcePath || source.sourcePath;
      if (archivedSource) {
        const assetUrl = await localMediaAssetUrl(archivedSource.sourcePath);
        if (sequence !== analysisSequence.current) return;
        setLocalPreview({ ...source, sourcePath: archivedSource.sourcePath, assetUrl, label: `${archivedSource.fileName} · 已归档到当前病例` });
      }
      const grant = await grantSelectedMedia(analysisSourcePath);
      if (sequence !== analysisSequence.current) return;
      const task = mode === "recognize"
        ? await api.startOcrAnalysis(grant.grant_id, { mode: "recognize", examId: targetExamId })
        : await api.startOcrAnalysis(grant.grant_id, { mode: "reanalyze", examId: targetExamId, correctedText });
      if (sequence !== analysisSequence.current) {
        void api.cancelAnalysisTask(task.task_id).catch(() => undefined);
        return;
      }
      activeTaskId.current = task.task_id;
      activeTaskKind.current = "ocr";
      setOcrAnalysis({ state: "running", progress: task.progress, message: task.message, result: null, error: null });
      const controller = new AbortController();
      pollingController.current = controller;
      const completed = await api.waitForTask(task.task_id, {
        signal: controller.signal,
        onProgress: (currentTask) => {
          if (sequence !== analysisSequence.current) return;
          setOcrAnalysis((previous) => ({
            ...previous,
            state: currentTask.state === "queued" || currentTask.state === "running" ? "running" : previous.state,
            progress: currentTask.progress,
            message: currentTask.message,
          }));
        },
      });
      if (sequence !== analysisSequence.current) return;
      activeTaskId.current = null;
      activeTaskKind.current = null;
      pollingController.current = null;
      if (completed.state === "completed" && isOcrAnalysis(completed.result)) {
        const ocrResult = completed.result;
        setOcrAnalysis({ state: "completed", progress: 100, message: completed.message, result: ocrResult, error: null });
        setLocalCase((previous) => previous ? { ...previous, ocr_analysis: ocrResult } : previous);
        void saveCaseResultSnapshot(targetExamId, "ocr-analysis", ocrResult).catch(() => undefined);
        void refreshCaseSummaries(undefined, true).catch(() => undefined);
        setCorrectedOcrText(ocrResult.raw_text);
        setLocalReviewForm((previous) => buildAiReviewPrefill(previous, analysis.result || localCase?.ai_analysis || null, ocrResult, false, doctorEditedReviewFields.current));
        setTab("report");
        notify(mode === "recognize"
          ? "OCR 识别完成：结果来源为机器 OCR，请核对原文。"
          : "修订文字分析完成：结果来源为人工修订文字，不代表机器 OCR 输出。");
        return;
      }
      if (completed.state === "cancelled") {
        setOcrAnalysis({ state: "cancelled", progress: 100, message: completed.message, result: null, error: null });
        return;
      }
      setOcrAnalysis({ state: "failed", progress: 100, message: completed.message, result: null, error: completed.error?.message || "本机 OCR 未返回有效结果。" });
    } catch (error) {
      if (sequence !== analysisSequence.current || isAbort(error)) return;
      activeTaskId.current = null;
      activeTaskKind.current = null;
      pollingController.current = null;
      setOcrAnalysis({ state: "failed", progress: 100, message: "本机 OCR 未完成。", result: null, error: error instanceof Error ? error.message : "本地 OCR 服务发生未知错误。" });
    }
  };

  const startLocalOcr = async (examIdOverride?: string) => runLocalOcr("recognize", examIdOverride);
  const reanalyzeLocalOcr = async (examIdOverride?: string) => runLocalOcr("reanalyze", examIdOverride);

  useEffect(() => {
    if (!desktopRuntime || serviceState !== "ready" || !localPreview) return;
    if (competitionPrefill && !localCase) return;
    const key = `${localPreview.kind}:${localPreview.sourcePath}`;
    if (autoAnalysisSource.current === key) return;
    if (localPreview.kind === "image" && analysis.state === "idle") {
      autoAnalysisSource.current = key;
      void startLocalAnalysis();
    } else if (localPreview.kind === "report" && ocrAnalysis.state === "idle") {
      autoAnalysisSource.current = key;
      void startLocalOcr();
    }
  }, [analysis.state, competitionPrefill, desktopRuntime, localCase, localPreview, ocrAnalysis.state, serviceState]);

  const startVideoReconstruction = async () => {
    if (!videoInspection || videoState !== "ready") {
      notify("请先导入并完成本地读取一段连续内镜检查视频。单张图片不能生成三维结果。");
      return;
    }
    if (videoInspection.reconstruction_quality.state === "not_reconstructable") {
      notify(videoInspection.reconstruction_quality.message);
      return;
    }
    if (serviceState !== "ready") {
      notify("本地服务尚未就绪，请稍候后重试。 ");
      return;
    }
    abandonLocalTask();
    const sequence = ++analysisSequence.current;
    const targetExamId = localCase?.exam_id || null;
    setReconstructionResult(null);
    setReconstructionCancelRequested(false);
    reconstructionCancelRequestedRef.current = false;
    setReconstructionTask({ running: true, progress: 5, message: "正在授权本次连续视频相对空间地图。" });
    try {
      const task = await api.startReconstruction(videoInspection.video_session_id, {
        maxFrames: 36,
        examId: targetExamId || undefined,
      });
      if (sequence !== analysisSequence.current) return;
      activeTaskId.current = task.task_id;
      activeTaskKind.current = "reconstruction";
      setReconstructionTask({ running: true, progress: task.progress, message: task.message });
      if (reconstructionCancelRequestedRef.current) {
        const cancelled = await api.cancelAnalysisTask(task.task_id);
        if (sequence !== analysisSequence.current) return;
        if (cancelled.state === "cancelled") {
          activeTaskId.current = null;
          activeTaskKind.current = null;
          setReconstructionCancelRequested(false);
          reconstructionCancelRequestedRef.current = false;
          setReconstructionTask({ running: false, progress: 100, message: cancelled.message });
          return;
        }
      }
      const controller = new AbortController();
      pollingController.current = controller;
      const completed = await api.waitForTask(task.task_id, {
        signal: controller.signal,
        onProgress: (currentTask) => {
          if (sequence !== analysisSequence.current) return;
          setReconstructionTask({
            running: currentTask.state === "queued" || currentTask.state === "running",
            progress: currentTask.progress,
            message: currentTask.message,
          });
        },
      });
      if (sequence !== analysisSequence.current) return;
      activeTaskId.current = null;
      activeTaskKind.current = null;
      pollingController.current = null;
      if (completed.state === "completed" && isReconstructionResult(completed.result)) {
        setReconstructionResult(completed.result);
        setReconstructionCancelRequested(false);
        reconstructionCancelRequestedRef.current = false;
        setReconstructionTask({ running: false, progress: 100, message: completed.message });
        if (completed.result.persistence && targetExamId) {
          const refreshed = await api.getCase(targetExamId);
          if (sequence !== analysisSequence.current || refreshed.exam_id !== targetExamId) return;
          setLocalCase((previous) => previous?.exam_id === targetExamId ? refreshed : previous);
          setReportReconstructionId(completed.result.persistence.reconstruction_id);
          setReportReconstructionConfirmed(false);
        }
        notify(completed.result.persistence
          ? `已生成并归档相对稀疏点云记录 ${completed.result.persistence.reconstruction_id}。`
          : "已生成临时相对稀疏点云。它不包含毫米测量或诊断结论。");
        return;
      }
      setReconstructionCancelRequested(false);
      reconstructionCancelRequestedRef.current = false;
      setReconstructionTask({ running: false, progress: 100, message: completed.error?.message || completed.message || "未生成三维结果。" });
    } catch (error) {
      if (sequence !== analysisSequence.current || isAbort(error)) return;
      activeTaskId.current = null;
      activeTaskKind.current = null;
      pollingController.current = null;
      setReconstructionCancelRequested(false);
      reconstructionCancelRequestedRef.current = false;
      setReconstructionTask({ running: false, progress: 100, message: error instanceof Error ? error.message : "本地相对空间地图未完成。" });
    }
  };

  const cancelLocalTask = async () => {
    const taskId = activeTaskId.current;
    const taskKind = activeTaskKind.current;
    if (!taskId) {
      if (reconstructionTask.running) {
        reconstructionCancelRequestedRef.current = true;
        setReconstructionCancelRequested(true);
        setReconstructionTask((previous) => ({ ...previous, message: "已记录取消请求，正在等待本地任务进入可取消阶段。" }));
        return;
      }
      notify("任务尚未进入可取消阶段，请稍候或等待本次授权完成。");
      return;
    }
    const selection = caseSelectionSequence.current;
    analysisSequence.current += 1;
    pollingController.current?.abort();
    const cancellationController = new AbortController();
    pollingController.current = cancellationController;
    activeTaskId.current = null;
    activeTaskKind.current = null;
    if (taskKind === "reconstruction") {
      reconstructionCancelRequestedRef.current = true;
      setReconstructionCancelRequested(true);
      setReconstructionTask((previous) => ({ ...previous, running: true, message: "正在安全取消本地相对空间地图任务。" }));
    } else if (taskKind === "ocr") {
      setOcrAnalysis((previous) => ({ ...previous, state: "running", message: "正在安全取消本机 OCR 任务。" }));
    } else if (taskKind === "video") {
      setVideoAnalysis((previous) => ({ ...previous, state: "running", message: "正在停止后续视频采样；已完成结果将保留供复核。" }));
    } else {
      setAnalysis((previous) => ({ ...previous, state: "running", message: "正在安全取消本机分析任务。" }));
    }
    try {
      let cancelled = await api.cancelAnalysisTask(taskId);
      if (["queued", "running"].includes(cancelled.state)) {
        cancelled = await api.waitForTask(taskId, { signal: cancellationController.signal });
      }
      if (selection !== caseSelectionSequence.current) {
        if (pollingController.current === cancellationController) pollingController.current = null;
        return;
      }
      pollingController.current = null;
      if (cancelled.state === "cancelled") {
        if (taskKind === "reconstruction") {
          setReconstructionTask({ running: false, progress: 100, message: cancelled.message });
          setReconstructionCancelRequested(false);
          reconstructionCancelRequestedRef.current = false;
        }
        else if (taskKind === "ocr") setOcrAnalysis({ state: "cancelled", progress: 100, message: cancelled.message, result: null, error: null });
        else if (taskKind === "video") setVideoAnalysis({
          state: "cancelled",
          progress: 100,
          message: cancelled.message,
          result: isVideoAnalysis(cancelled.result) ? cancelled.result : videoAnalysis.result,
          error: null,
        });
        else setAnalysis({ state: "cancelled", progress: 100, message: cancelled.message, result: null, error: null });
        notify(taskKind === "reconstruction" ? "已取消本地相对空间地图；不会生成或保存空间记录。" : taskKind === "ocr" ? "已取消本机 OCR；其结果不会写入病例库。" : taskKind === "video" ? "已停止后续视频采样，已完成时间片仍可继续复核。" : "已取消本机分析任务；其结果不会写入病例库。");
        return;
      }
      if (cancelled.state === "completed" && isVideoAnalysis(cancelled.result)) {
        setVideoAnalysis({ state: "completed", progress: 100, message: cancelled.message, result: cancelled.result, error: null });
        setOverlay(true);
        notify("视频分析已经完成，结果已保留在当前病例工作区。");
        return;
      }
      if (cancelled.state === "completed" && isReconstructionResult(cancelled.result)) {
        setReconstructionResult(cancelled.result);
        setReconstructionTask({ running: false, progress: 100, message: cancelled.message });
        setReconstructionCancelRequested(false);
        reconstructionCancelRequestedRef.current = false;
        notify("重建已经完成，结果仅作为本地相对点云辅助浏览。 ");
        return;
      }
      if (cancelled.state === "completed" && isImageAnalysis(cancelled.result)) {
        const result = cancelled.result;
        setAnalysis({ state: "completed", progress: 100, message: cancelled.message, result, error: null });
        setLocalCase((previous) => previous && (!result.exam_id || previous.exam_id === result.exam_id) ? { ...previous, ai_analysis: result } : previous);
        const persistedExamId = result.persistence?.exam_id || result.exam_id || localCase?.exam_id;
        if (persistedExamId) applyCaseStatus(persistedExamId, "pending_review");
        void refreshCaseSummaries(undefined, true).catch(() => undefined);
        setLocalReviewForm((previous) => buildAiReviewPrefill(previous, result, localCase?.ocr_analysis || null, true, doctorEditedReviewFields.current));
        setGeneratedReport(null);
        setFusionConfirmation(null);
        setOverlay(true);
        setTab("doctor");
        notify("任务已完成并写入本机病例库，无法再取消。");
        return;
      }
      if (cancelled.state === "completed" && isOcrAnalysis(cancelled.result)) {
        const result = cancelled.result;
        setOcrAnalysis({ state: "completed", progress: 100, message: cancelled.message, result, error: null });
        setLocalCase((previous) => previous && (!result.persistence?.exam_id || previous.exam_id === result.persistence.exam_id) ? { ...previous, ocr_analysis: result } : previous);
        void refreshCaseSummaries(undefined, true).catch(() => undefined);
        setGeneratedReport(null);
        setFusionConfirmation(null);
        setCorrectedOcrText(result.raw_text);
        setLocalReviewForm((previous) => buildAiReviewPrefill(previous, analysis.result || localCase?.ai_analysis || null, result, false, doctorEditedReviewFields.current));
        setTab("doctor");
        notify("OCR 已完成并写入本机病例库，无法再取消。");
        return;
      }
      if (taskKind === "reconstruction") {
        setReconstructionTask({ running: false, progress: 100, message: cancelled.error?.message || "任务已结束，无法取消。" });
        setReconstructionCancelRequested(false);
        reconstructionCancelRequestedRef.current = false;
      }
      else if (taskKind === "ocr") setOcrAnalysis({ state: "failed", progress: 100, message: cancelled.message, result: null, error: cancelled.error?.message || "任务已结束，无法取消。" });
      else setAnalysis({ state: "failed", progress: 100, message: cancelled.message, result: null, error: cancelled.error?.message || "任务已结束，无法取消。" });
      notify("任务已结束，未执行取消操作。");
    } catch (error) {
      if (selection !== caseSelectionSequence.current || isAbort(error)) {
        if (pollingController.current === cancellationController) pollingController.current = null;
        return;
      }
      pollingController.current = null;
      const message = error instanceof Error ? error.message : "无法取消本机分析任务。";
      if (taskKind === "reconstruction") {
        setReconstructionTask({ running: false, progress: 100, message });
        setReconstructionCancelRequested(false);
        reconstructionCancelRequestedRef.current = false;
      }
      else if (taskKind === "ocr") setOcrAnalysis({ state: "failed", progress: 100, message: "取消状态确认失败。", result: null, error: message });
      else setAnalysis({ state: "failed", progress: 100, message: "取消状态确认失败。", result: null, error: message });
      notify(message);
    }
  };

  const createLocalCase = async () => {
    const sourcePreview = standaloneCaseCreation ? null : localPreview;
    if (!sourcePreview && !standaloneCaseCreation) return;
    if (caseCreateInFlight.current !== null) {
      notify("正在建立病例，请等待当前请求完成。");
      return;
    }
    if (sourcePreview?.kind === "video" && !videoInspection) {
      notify("请等待视频元数据和关键帧读取完成后再建立病例。 ");
      return;
    }
    const selection = caseSelectionSequence.current;
    const operation = ++caseCreateSequence.current;
    const queuedAction: PendingCaseAction = pendingCaseAction
      || (sourcePreview?.kind === "image" && analysis.state === "completed" ? "image" : null)
      || (sourcePreview?.kind === "report" && ocrAnalysis.state === "completed" ? "ocr" : null);
    if (!caseForm.examId.trim() || !caseForm.patientId.trim()) {
      notify("请填写检查编号和患者标识后再建立病例。");
      return;
    }
    if (serviceState !== "ready") {
      notify("本地服务尚未就绪，无法建立病例。");
      void checkLocalService();
      return;
    }
    caseCreateInFlight.current = operation;
    setCaseSaving(true);
    try {
      const created = await api.createCase({
        exam_id: caseForm.examId.trim(),
        patient_id: caseForm.patientId.trim(),
        exam_type: caseForm.examType.trim() || "消化内镜检查",
        exam_time: new Date().toISOString(),
        actor: "local-user",
        video_session_id: sourcePreview?.kind === "video" ? videoInspection?.video_session_id : undefined,
      });
      if (operation !== caseCreateSequence.current || selection !== caseSelectionSequence.current) return;
      if (sourcePreview?.kind === "video") {
        try {
          const archivedVideo = await archiveCaseMedia(created.exam_id, sourcePreview.sourcePath, "video");
          const archivedAssetUrl = await localMediaAssetUrl(archivedVideo.sourcePath);
          if (operation !== caseCreateSequence.current || selection !== caseSelectionSequence.current) return;
          setLocalPreview({
            kind: "video",
            sourcePath: archivedVideo.sourcePath,
            assetUrl: archivedAssetUrl,
            label: `${sourcePreview.label} · 病例原视频`,
            isPdf: false,
          });
        } catch (archiveError) {
          notify(`病例已建立，但原视频未能复制到病例资料夹：${archiveError instanceof Error ? archiveError.message : "请稍后重新授权原视频。"}`);
        }
      } else if (sourcePreview?.kind === "image") {
        const archivedImage = await archiveCaseMedia(created.exam_id, sourcePreview.sourcePath, "image");
        const archivedAssetUrl = await localMediaAssetUrl(archivedImage.sourcePath);
        if (operation !== caseCreateSequence.current || selection !== caseSelectionSequence.current) return;
        setLocalPreview({
          kind: "image",
          sourcePath: archivedImage.sourcePath,
          assetUrl: archivedAssetUrl,
          label: `${archivedImage.fileName} · 已导入当前病例`,
          isPdf: false,
        });
      }
      upsertCaseSummary(created);
      void refreshCaseSummaries(undefined, true).catch(() => undefined);
      setLocalCase(created);
      setSelectedId(created.exam_id);
      setGeneratedReport(null);
      setFusionConfirmation(null);
      setLocalReviewForm(emptyReviewForm());
      setReviewFormBinding(null);
      setCaseDialogOpen(false);
      setStandaloneCaseCreation(false);
      setPendingCaseAction(null);
      if (queuedAction === "image") {
        notify(`本地病例 ${created.exam_id} 已建立，正在自动继续图像分析。`);
        window.setTimeout(() => void startLocalAnalysis(created.exam_id), 0);
      } else if (queuedAction === "ocr") {
        notify(`本地病例 ${created.exam_id} 已建立，正在自动继续报告 OCR。`);
        window.setTimeout(() => void startLocalOcr(created.exam_id), 0);
      } else if (queuedAction === "ocr-reanalyze") {
        notify(`本地病例 ${created.exam_id} 已建立，正在自动分析人工修订文字。`);
        window.setTimeout(() => void reanalyzeLocalOcr(created.exam_id), 0);
      } else if (!sourcePreview) {
        setLocalPreview(null);
        setAnalysis({ ...initialAnalysis, message: "病例已建立，请从左下角导入本次检查图片、报告或视频。" });
        setOcrAnalysis(initialOcrAnalysis);
        setCaseScope("active");
        setTab("case");
        notify(`本地病例 ${created.exam_id} 已建立。下一步请点击“导入资料”。`);
      } else {
        notify(sourcePreview.kind === "video" ? "本地病例已建立。现在可以保存关键帧医生复核。" : "本地病例已建立，当前资料已绑定到该病例。 ");
      }
    } catch (error) {
      if (operation === caseCreateSequence.current && selection === caseSelectionSequence.current) notify(error instanceof Error ? error.message : "无法建立本地病例。");
    } finally {
      if (operation === caseCreateSequence.current && selection === caseSelectionSequence.current) {
        caseCreateInFlight.current = null;
        setCaseSaving(false);
      }
    }
  };

  const saveLocalReview = async () => {
    if (reviewSaveInFlight.current !== null) {
      notify("正在保存医生复核，请等待当前请求完成。");
      return;
    }
    if (!localCase || (!localAiRunId && !localOcrDocumentId && !localCase.video_keyframe_reviews.length)) {
      notify("请先建立本地病例，并完成一次已保存的图像分析、报告 OCR 或视频关键帧复核。");
      return;
    }
    const backendReview = localCase.review;
    const reviewLineageMatches = backendReview
      ? Boolean(
        reviewFormBinding
        && reviewFormBinding.reviewId === backendReview.review_id
        && reviewFormBinding.revision === backendReview.revision
        && reviewFormBinding.aiRunId === (backendReview.ai_run_id || null)
        && reviewFormBinding.ocrDocumentId === (backendReview.ocr_document_id || null)
        && (localAiRunId
          ? reviewFormBinding.aiRunId === localAiRunId
          : localOcrDocumentId
            ? !reviewFormBinding.aiRunId && reviewFormBinding.ocrDocumentId === localOcrDocumentId
            : !reviewFormBinding.aiRunId && !reviewFormBinding.ocrDocumentId && Boolean(localCase.video_keyframe_reviews.length))
      )
      : reviewFormBinding === null;
    if (!reviewLineageMatches) {
      const message = "病例库复核版本与当前可见表单不一致，已阻止保存。请从病例列表显式重新读取当前病例后再编辑。";
      setOperationError({ scope: "review", message });
      notify(message);
      return;
    }
    if (!localReviewForm.reviewedBy.trim() || !localReviewForm.conclusion.trim() || !localReviewForm.note.trim()) {
      notify("请填写复核医生、复核结论和复核依据后再保存。 ");
      return;
    }
    const selection = caseSelectionSequence.current;
    const operation = ++reviewSaveSequence.current;
    const editSequence = reviewEditSequence.current;
    const targetExamId = localCase.exam_id;
    reportGenerationSequence.current += 1;
    fusionConfirmationSequence.current += 1;
    historicalReportSequence.current += 1;
    setReportGenerating(false);
    setFusionConfirming(false);
    setHistoricalReportLoadingId(null);
    reviewSaveInFlight.current = operation;
    setOperationError(null);
    setReviewSaving(true);
    try {
      const externalAiDraftIds = [
        ...(localCase.review?.external_ai_draft_ids || []),
        ...(reportCloudAiDraft
          && adoptedCloudAiDraftId === reportCloudAiDraft.auditDraftId
          ? [reportCloudAiDraft.auditDraftId]
          : []),
      ].filter((value, index, values) => values.indexOf(value) === index);
      const saved = await api.saveDoctorReview(targetExamId, {
        decision: localReviewForm.decision,
        note: reportVisibleReviewText(localReviewForm.note),
        reviewed_by: localReviewForm.reviewedBy.trim(),
        ai_run_id: localAiRunId,
        ocr_document_id: localOcrDocumentId,
        previous_review_id: reviewFormBinding?.reviewId,
        conclusion: localReviewForm.conclusion.trim(),
        evidence: reportVisibleReviewText(localReviewForm.note),
        doctor_result: localReviewForm.doctorResult,
        recommendations: localReviewForm.recommendations.map((item) => item.trim()).filter(Boolean),
        disposition_advice: localReviewForm.dispositionAdvice.trim(),
        structured_lesions: localReviewForm.structuredLesions.map((lesion) => ({
          ...lesion,
          location: lesion.location.trim(),
          max_diameter: lesion.max_diameter.trim(),
          morphology_description: lesion.morphology_description.trim(),
          doctor_assessment: lesion.doctor_assessment.trim(),
          handling: lesion.handling.trim(),
        })),
        external_ai_draft_ids: externalAiDraftIds,
        training_candidate: imageTrainingCandidate,
      });
      if (operation === reviewSaveSequence.current && selection === caseSelectionSequence.current && saved.exam_id === targetExamId) {
        applyCaseStatus(targetExamId, "review_draft");
        void refreshCaseSummaries(undefined, true).then((refreshState) => {
          if (refreshState === "failed" && operation === reviewSaveSequence.current && selection === caseSelectionSequence.current) {
            notify("复核已保存，左侧状态已在当前页面更新；后台数据库核对暂时失败，可稍后重试读取。");
          }
        });
        let refreshedCase: LocalCaseDetail | null = null;
        if (imageTrainingCandidate) {
          try {
            refreshedCase = await api.getCase(targetExamId);
          } catch {
            notify("复核和训练候选已保存；候选列表暂未刷新，可重新打开当前病例查看。");
          }
        }
        setLocalCase((previous) => previous?.exam_id === targetExamId
          ? refreshedCase || { ...previous, review: saved }
          : previous);
        const formUnchanged = editSequence === reviewEditSequence.current;
        setReviewFormBinding(reviewToBinding(saved));
        setLocalReviewForm((previous) => ({ ...previous, stashed: formUnchanged }));
        setGeneratedReport(null);
        setImageTrainingCandidate(false);
        notify(formUnchanged
          ? `病例 ${targetExamId} 的医生复核草稿已保存（第 ${saved.revision} 版）${imageTrainingCandidate ? "，并进入待质控训练候选库" : ""}；AI 原始结果未被改写。`
          : `病例 ${targetExamId} 的旧表单内容已保存为第 ${saved.revision} 版；检测到后续修改，请再次保存当前内容。`);
      }
    } catch (error) {
      if (operation === reviewSaveSequence.current && selection === caseSelectionSequence.current) {
        const message = error instanceof Error ? error.message : "无法保存医生复核草稿。";
        setOperationError({ scope: "review", message });
        notify(message);
      }
    } finally {
      if (operation === reviewSaveSequence.current && selection === caseSelectionSequence.current) {
        reviewSaveInFlight.current = null;
        setReviewSaving(false);
      }
    }
  };

  const signLocalReview = async () => {
    setReviewSignOpen(false);
    if (reviewSigning || reviewSaveInFlight.current !== null) return;
    const review = localCase?.review;
    const sourceMatches = Boolean(review && (localAiRunId
      ? review.ai_run_id === localAiRunId
      : localOcrDocumentId
        ? !review.ai_run_id && review.ocr_document_id === localOcrDocumentId
        : !review.ai_run_id && !review.ocr_document_id && localCase?.video_keyframe_reviews.length));
    if (!localCase || !review || !sourceMatches || review.sign_status !== "draft") {
      notify("请先保存当前图像、OCR 或视频事实对应的医生复核草稿。");
      return;
    }
    if (!reviewSaved || !reviewFormBinding || review.review_id !== reviewFormBinding.reviewId || review.revision !== reviewFormBinding.revision) {
      notify("当前屏幕表单未与病例库中的复核草稿同步。请先保存当前表单，或显式重新读取病例后再确认。 ");
      return;
    }
    if (localReviewForm.decision === "pending") {
      notify("医生判断仍为“待确认”，不能完成本地确认。请先选择确认、排除、图像质量不足或需要更多资料。 ");
      return;
    }
    if (!isStructuredReviewComplete(localReviewForm)) {
      notify(localReviewForm.doctorResult === "not_documented"
        ? "请先明确医生结果：确认息肉、排除息肉或不确定。"
        : "确认或不确定息肉时，每个病灶均须完整填写部位、数量、最大径、形态和处置记录。");
      return;
    }
    const selection = caseSelectionSequence.current;
    const editSequence = reviewEditSequence.current;
    const targetExamId = localCase.exam_id;
    setOperationError(null);
    setReviewSigning(true);
    try {
      const signed = await api.signDoctorReview(targetExamId, localAiRunId, review.review_id, localReviewForm.reviewedBy.trim());
      if (selection === caseSelectionSequence.current && signed.exam_id === targetExamId && signed.sign_status === "signed") {
        applyCaseStatus(targetExamId, "completed");
        setLocalCase((previous) => previous?.exam_id === targetExamId ? { ...previous, review: signed } : previous);
        const formUnchanged = editSequence === reviewEditSequence.current;
        setReviewFormBinding(reviewToBinding(signed));
        setLocalReviewForm((previous) => ({ ...previous, reviewedBy: signed.reviewed_by || previous.reviewedBy, stashed: formUnchanged }));
        setGeneratedReport(null);
        void refreshCaseSummaries(undefined, true);
        notify(formUnchanged
          ? `医生复核已完成本地确认（第 ${signed.revision} 版）。现在可生成已确认报告。`
          : `第 ${signed.revision} 版已完成本地确认，但表单已有后续修改；当前内容必须另存新版本。`);
      }
    } catch (error) {
      if (selection === caseSelectionSequence.current) {
        const message = error instanceof Error ? error.message : "无法完成本地医生复核确认。";
        setOperationError({ scope: "review", message });
        notify(message);
      }
    } finally {
      if (selection === caseSelectionSequence.current) setReviewSigning(false);
    }
  };

  const saveVideoKeyframeReview = async () => {
    if (videoReviewSaveInFlight.current !== null) {
      notify("正在保存关键帧复核，请等待当前请求完成。");
      return;
    }
    const keyframe = videoInspection?.keyframes.find((item) => item.keyframe_id === selectedVideoKeyframeId);
    const segment = videoAnalysis.result?.segments.find((item) => item.segment_id === selectedVideoSegmentId);
    const videoAiRunId = videoAnalysis.result?.persistence?.video_ai_run_id;
    if (!localCase || !videoInspection || !videoAiRunId || (!keyframe && !segment)) {
      notify("请先建立本地病例并在时间轴选择一个关键帧或 AI 疑似片段。 ");
      return;
    }
    if (!videoReviewForm.reviewedBy.trim() || !videoReviewForm.note.trim()) {
      notify("请填写复核医生和关键帧复核说明后再保存。 ");
      return;
    }
    const selection = caseSelectionSequence.current;
    const operation = ++videoReviewSaveSequence.current;
    const targetExamId = localCase.exam_id;
    videoReviewSaveInFlight.current = operation;
    setOperationError(null);
    setVideoReviewSaving(true);
    try {
      const reviewInput = {
        video_session_id: videoInspection.video_session_id,
        video_ai_run_id: videoAiRunId,
        label: videoReviewForm.label,
        decision: videoReviewForm.decision,
        note: videoReviewForm.note.trim(),
        reviewed_by: videoReviewForm.reviewedBy.trim(),
        training_candidate: videoReviewForm.trainingCandidate,
      };
      const saved = segment
        ? await api.saveVideoSegmentReview(targetExamId, { ...reviewInput, segment_id: segment.segment_id })
        : await api.saveVideoKeyframeReview(targetExamId, { ...reviewInput, keyframe_id: keyframe!.keyframe_id });
      if (operation === videoReviewSaveSequence.current && selection === caseSelectionSequence.current) {
        const refreshed = await api.getCase(targetExamId);
        if (operation !== videoReviewSaveSequence.current || selection !== caseSelectionSequence.current) return;
        setLocalCase(refreshed);
        setVideoReviewForm((previous) => ({ ...previous, note: "", trainingCandidate: false }));
        notify(`第 ${saved.frame_index} 帧的医生复核已保存；${saved.training_candidate ? "已加入训练候选，但不会自动训练。" : "未加入训练候选。"}`);
      }
    } catch (error) {
      if (operation === videoReviewSaveSequence.current && selection === caseSelectionSequence.current) {
        const message = error instanceof Error ? error.message : "无法保存视频关键帧复核。";
        setOperationError({ scope: "video", message });
        notify(message);
      }
    } finally {
      if (operation === videoReviewSaveSequence.current && selection === caseSelectionSequence.current) {
        videoReviewSaveInFlight.current = null;
        setVideoReviewSaving(false);
      }
    }
  };

  const reviewTrainingCandidate = async (candidateId: string, qcStatus: "approved" | "rejected") => {
    if (!localCase || candidateQcBusyId || candidateExporting) return;
    if (!candidateQcForm.qcBy.trim() || !candidateQcForm.qcNote.trim()) {
      notify("请填写质控人员和质控依据。 ");
      return;
    }
    if (qcStatus === "approved" && !candidateQcForm.datasetVersion.trim()) {
      notify("批准候选时必须填写数据集版本。 ");
      return;
    }
    const selection = caseSelectionSequence.current;
    const targetExamId = localCase.exam_id;
    setCandidateQcBusyId(candidateId);
    try {
      const reviewed = await api.reviewTrainingCandidate(candidateId, {
        qcStatus,
        qcNote: candidateQcForm.qcNote.trim(),
        qcBy: candidateQcForm.qcBy.trim(),
        datasetVersion: qcStatus === "approved" ? candidateQcForm.datasetVersion.trim() : "",
      });
      if (selection !== caseSelectionSequence.current) return;
      setLocalCase((previous) => previous?.exam_id === targetExamId ? {
        ...previous,
        training_candidates: previous.training_candidates.map((candidate) => candidate.candidate_id === reviewed.candidate_id ? reviewed : candidate),
      } : previous);
      setCandidateQcForm((previous) => ({ ...previous, qcNote: "" }));
      notify(qcStatus === "approved" ? `训练候选已批准进入 ${reviewed.dataset_version}，不会自动训练。` : "训练候选已拒绝并保留审计记录。 ");
    } catch (error) {
      if (selection === caseSelectionSequence.current) notify(error instanceof Error ? error.message : "无法保存训练候选质控。 ");
    } finally {
      if (selection === caseSelectionSequence.current) setCandidateQcBusyId(null);
    }
  };

  const exportTrainingCandidates = async () => {
    if (!candidateQcForm.qcBy.trim() || !candidateQcForm.datasetVersion.trim() || candidateExporting) return;
    setCandidateExporting(true);
    try {
      const exported = await api.exportTrainingCandidates(candidateQcForm.datasetVersion.trim(), candidateQcForm.qcBy.trim());
      const bytes = decodeBase64(exported.content_base64);
      if (await sha256Hex(bytes) !== exported.content_sha256.toLowerCase()) {
        notify("候选清单完整性校验失败，已阻止下载。 ");
        return;
      }
      downloadBytes(bytes, exported.mime_type, exported.file_name);
      notify(`已导出 ${exported.candidate_count} 条已质控候选；清单不含患者影像，也不会触发训练。`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法导出训练候选清单。 ");
    } finally {
      setCandidateExporting(false);
    }
  };

  const generateLocalReport = async () => {
    const matchingReview = localCase?.review && (localAiRunId
      ? localCase.review.ai_run_id === localAiRunId
      : localOcrDocumentId
        ? !localCase.review.ai_run_id && localCase.review.ocr_document_id === localOcrDocumentId
        : !localCase.review.ai_run_id && !localCase.review.ocr_document_id && localCase.video_keyframe_reviews.length)
      ? localCase.review
      : null;
    if (!localCase || (!localAiRunId && !localOcrDocumentId && !localCase.video_keyframe_reviews.length) || !matchingReview) {
      notify("请先保存当前图像、OCR 或视频事实对应的医生复核草稿。");
      return;
    }
    if (!reviewSaved || matchingReview.sign_status !== "signed" || localReviewForm.decision === "pending" || !isStructuredReviewComplete(localReviewForm)) {
      notify("当前复核内容尚未重新保存并完成本地确认，已阻止使用旧复核版本生成报告。 ");
      return;
    }
    const selection = caseSelectionSequence.current;
    const targetExamId = localCase.exam_id;
    const targetAiRunId = localAiRunId;
    const targetReviewId = matchingReview.review_id;
    const targetFormat = reportFormat;
    const targetOcrDocumentId = localOcrDocumentId;
    const targetReconstructionId = reportReconstructionId || undefined;
    const targetExternalAiDraftId = visibleCloudAiAssistDraft?.auditDraftId
      || matchingReview.external_ai_draft_ids.at(-1);
    if (targetReconstructionId && !reportReconstructionConfirmed) {
      notify("已选择空间记录，请由医生确认它与本报告属于同一次检查后再生成报告。");
      return;
    }
    const matchingFusion = targetAiRunId && targetOcrDocumentId
      && fusionConfirmation?.exam_id === targetExamId
      && fusionConfirmation.ai_run_id === targetAiRunId
      && fusionConfirmation.ocr_document_id === targetOcrDocumentId
      ? fusionConfirmation
      : null;
    if (targetAiRunId && targetOcrDocumentId && !matchingFusion) {
      notify("当前病例同时存在图像 AI 与 OCR 报告，请先确认二者属于同一次检查。 ");
      return;
    }
    if (caseAnalysisBusy) {
      notify("当前病例仍有分析任务正在运行，请等待完成或取消后再生成报告。 ");
      return;
    }
    if (cloudAiServiceConfigured && cloudAiAssistReady && !visibleCloudAiAssistDraft && cloudAiRejectedContextId !== currentCloudAiContextId) {
      prepareCloudAiAssist();
      notify("正在直接调用已配置的 AI 生成病例专属建议。完成后可继续生成独立报告。 ");
      return;
    }
    const operation = ++reportGenerationSequence.current;
    setOperationError(null);
    historicalReportSequence.current += 1;
    setHistoricalReportLoadingId(null);
    setReportGenerating(true);
    try {
      const report = await api.generateReport(
        targetExamId,
        targetAiRunId,
        targetReviewId,
        targetFormat,
        targetOcrDocumentId
          ? { ocrDocumentId: targetOcrDocumentId, confirmationId: matchingFusion?.confirmation_id }
          : undefined,
        targetReconstructionId ? { id: targetReconstructionId, confirmed: reportReconstructionConfirmed } : undefined,
        targetExternalAiDraftId,
      );
      const responseMatchesRequest = report.exam_id === targetExamId
        && report.ai_run_id === targetAiRunId
        && report.review_id === targetReviewId
        && report.format === targetFormat
        && (report.ocr_document_id ?? null) === targetOcrDocumentId
        && (report.fusion_confirmation_id ?? null) === (matchingFusion?.confirmation_id ?? null)
        && (report.reconstruction_id ?? null) === (targetReconstructionId ?? null)
        && (report.external_ai_draft_id ?? null) === (targetExternalAiDraftId ?? null);
      if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current && responseMatchesRequest) {
        setGeneratedReport(report);
        setReportWorkspaceOpen(true);
        void api.getCase(targetExamId).then((detail) => {
          if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current && detail.exam_id === targetExamId) setLocalCase(detail);
        }).catch(() => { if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current) notify("报告已生成，但历史报告清单暂未刷新。"); });
        notify(`病例 ${targetExamId} 的本地复核报告已生成并写入审计记录。`);
      } else if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current) {
        notify("报告响应与当前病例、AI运行、复核版本或导出格式不一致，已阻止展示和下载。 ");
      }
    } catch (error) {
      if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current) {
        const message = error instanceof Error ? error.message : "无法生成本地复核报告。";
        setOperationError({ scope: "report", message });
        notify(message);
      }
    } finally {
      if (operation === reportGenerationSequence.current && selection === caseSelectionSequence.current) setReportGenerating(false);
    }
  };

  const confirmCurrentFusion = async () => {
    const matchingReview = localCase?.review?.ai_run_id === localAiRunId ? localCase.review : null;
    if (!localCase || !localAiRunId || !localOcrDocumentId || !matchingReview) {
      notify("请先完成并保存当前病例的图像 AI、OCR 和医生复核草稿。 ");
      return;
    }
    const confirmedBy = matchingReview.reviewed_by?.trim() || localReviewForm.reviewedBy.trim();
    if (!confirmedBy) {
      notify("图文关联必须记录确认医生，请先填写并保存复核医生。 ");
      return;
    }
    const selection = caseSelectionSequence.current;
    const operation = ++fusionConfirmationSequence.current;
    const targetExamId = localCase.exam_id;
    const targetAiRunId = localAiRunId;
    const targetOcrDocumentId = localOcrDocumentId;
    setOperationError(null);
    setFusionConfirming(true);
    try {
      const confirmation = await api.confirmFusion(targetExamId, targetAiRunId, targetOcrDocumentId, confirmedBy);
      const matches = confirmation.exam_id === targetExamId
        && confirmation.ai_run_id === targetAiRunId
        && confirmation.ocr_document_id === targetOcrDocumentId;
      if (operation === fusionConfirmationSequence.current && selection === caseSelectionSequence.current && matches) {
        setFusionConfirmation(confirmation);
        setGeneratedReport(null);
        notify("当前图像 AI 与 OCR 报告已完成显式关联确认。 ");
      } else if (operation === fusionConfirmationSequence.current && selection === caseSelectionSequence.current) {
        notify("图文关联响应与当前病例资料不一致，已阻止使用。 ");
      }
    } catch (error) {
      if (operation === fusionConfirmationSequence.current && selection === caseSelectionSequence.current) {
        const message = error instanceof Error ? error.message : "无法确认当前图像与 OCR 报告的关联。";
        setOperationError({ scope: "fusion", message });
        notify(message);
      }
    } finally {
      if (operation === fusionConfirmationSequence.current && selection === caseSelectionSequence.current) setFusionConfirming(false);
    }
  };

  const downloadGeneratedReport = async () => {
    if (!generatedReport) return;
    try {
      if (desktopRuntime) {
        const saved = await saveAndOpenReport(generatedReport);
        notify(saved.opened
          ? "报告已保存、归档到当前病例资料夹并打开。"
          : "报告已保存并归档到当前病例资料夹。");
      } else {
        await downloadReportInBrowser(generatedReport);
        notify("已提交报告下载，请在系统下载位置查看。");
      }
    } catch (error) {
      notify(error instanceof Error ? error.message : "报告无法保存或打开，请重新生成。");
    }
  };

  const downloadReviewDraft = async () => {
    if (!draftReportHtml) {
      notify("请先完成一次图像分析或报告 OCR，系统会自动整理待复核草稿。");
      return;
    }
    const fileName = `待医生复核_${displayedExamId.replace(/[^a-zA-Z0-9_-]/g, "_") || "报告"}.html`;
    try {
      if (desktopRuntime) {
        const saved = await saveAndOpenReviewDraft(localCase?.exam_id ?? null, fileName, draftReportHtml);
        notify(saved.opened
          ? "待复核草稿已保存并打开。医生确认前请勿作为正式医学文书使用。"
          : "待复核草稿已保存到 Windows 下载目录。");
        return;
      }
      const url = URL.createObjectURL(new Blob([draftReportHtml], { type: "text/html;charset=utf-8" }));
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = fileName;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      notify("待复核报告草稿已下载。医生确认前请勿作为正式医学文书使用。");
    } catch (error) {
      notify(error instanceof Error ? error.message : "待复核草稿无法保存，请稍后重试。");
    }
  };

  const openHistoricalReport = async (summary: HistoricalReportSummary) => {
    if (!localCase) return;
    const selection = caseSelectionSequence.current;
    const operation = ++historicalReportSequence.current;
    const targetExamId = localCase.exam_id;
    setHistoricalReportLoadingId(summary.report_id);
    try {
      const report = await api.getReport(summary.report_id);
      const matches = report.report_id === summary.report_id
        && report.exam_id === targetExamId
        && report.format === summary.format;
      if (operation === historicalReportSequence.current && selection === caseSelectionSequence.current && matches) {
        setGeneratedReport(report);
        setReportFormat(report.format);
        setReportWorkspaceOpen(true);
        notify(`已在独立阅览页打开历史报告第 ${summary.revision} 版。`);
      } else if (operation === historicalReportSequence.current && selection === caseSelectionSequence.current) {
        notify("历史报告响应与当前病例或所选记录不一致，已阻止打开。 ");
      }
    } catch (error) {
      if (operation === historicalReportSequence.current && selection === caseSelectionSequence.current) notify(error instanceof Error ? error.message : "无法读取历史报告。 ");
    } finally {
      if (operation === historicalReportSequence.current && selection === caseSelectionSequence.current) setHistoricalReportLoadingId(null);
    }
  };

  const selectSidebarCase = async (id: string) => {
    if (cloudAiAssistBusy) {
      notify("云端建议稿正在生成或记录引用，请完成后再切换病例。");
      return;
    }
    const selection = ++caseSelectionSequence.current;
    abandonLocalTask();
    invalidateWorkspaceWrites();
    reportGenerationSequence.current += 1;
    fusionConfirmationSequence.current += 1;
    historicalReportSequence.current += 1;
    filePickerSequence.current += 1;
    setReportGenerating(false);
    setFusionConfirming(false);
    setGeneratedReport(null);
    setHistoricalReportLoadingId(null);
    setFusionConfirmation(null);
    setFocusedFindingId(null);
    setSelectedId(id);
    setCompetitionPrefill(null);
    setTab("ai");
    setRightCollapsed(false);
    setCaseDetailState("loading");
    setCaseDetailMessage(`正在读取病例 ${id} 的 AI、OCR、复核和报告记录。`);
    setLocalPreview(null);
    setTemporaryImageSourcePath(null);
    setPlaying(false);
    setVideoInspection(null);
    setVideoAnalysis(initialVideoAnalysis);
    setReconstructionResult(null);
    setReconstructionTask({ running: false, progress: 0, message: "" });
    setVideoState("idle");
    setVideoMessage("");
    setVideoPositionMs(0);
    setVideoPlaybackReady(false);
    setVideoPlaybackRate(1);
    setSelectedVideoKeyframeId(null);
    setLocalCase(null);
    doctorEditedReviewFields.current.clear();
    setAnalysis(initialAnalysis);
    setOcrAnalysis(initialOcrAnalysis);
    setCorrectedOcrText("");
    setLocalReviewForm(emptyReviewForm());
    setReviewFormBinding(null);
    setFrame(0);
    setOverlay(false);
    setPresentationMode(true);
    resetViewer();
    if (!desktopRuntime) {
      setCaseDetailState("ready");
      setCaseDetailMessage("预置病例已载入。");
      notify(`已切换至 ${id} 的预置资料状态。`);
      return;
    }
    try {
      const detail = await api.getCase(id);
      if (selection !== caseSelectionSequence.current || detail.exam_id !== id) return;
      const restoredPrefill = competitionPrefillForExamId(detail.exam_id);
      setCompetitionPrefill(restoredPrefill);
      setLocalCase(detail);
      setCaseDetailState("ready");
      setCaseDetailMessage(`病例 ${detail.exam_id} 已载入。`);
      const hasSavedCaseMaterial = Boolean(
        detail.ai_analysis ||
        detail.video_analysis ||
        detail.ocr_analysis ||
        detail.review ||
        detail.video_keyframe_reviews.length ||
        detail.training_candidates.length,
      );
      setLocalPreview(hasSavedCaseMaterial
        ? { kind: "history", sourcePath: "", assetUrl: "", label: `历史病例 ${detail.exam_id}`, isPdf: false }
        : null);
      setAnalysis(detail.ai_analysis ? { state: "completed", progress: 100, message: "已读取病例库中的 AI 原始结果。", result: detail.ai_analysis, error: null } : { ...initialAnalysis, message: "该历史病例尚无已完成的 AI 结果。" });
      setVideoAnalysis(detail.video_analysis
        ? { state: "completed", progress: 100, message: "已读取病例库中的视频 AI 结果。", result: detail.video_analysis, error: null }
        : { ...initialVideoAnalysis, message: "该历史病例尚无已保存的视频 AI 结果。" });
      setOcrAnalysis(detail.ocr_analysis ? { state: "completed", progress: 100, message: "已读取病例库中的 OCR 结果。", result: detail.ocr_analysis, error: null } : { ...initialOcrAnalysis, message: "该历史病例尚无已完成的 OCR 结果。" });
      setCorrectedOcrText(detail.ocr_analysis?.raw_text || "");
      setLocalReviewForm(detail.review ? reviewToForm(detail.review) : restoredPrefill ? competitionPrefillReviewToForm(restoredPrefill) : emptyReviewForm());
      setReviewFormBinding(reviewToBinding(detail.review));
      doctorEditedReviewFields.current = new Set(detail.review ? ["decision", "note", "reviewedBy", "conclusion", "doctorResult", "recommendations", "dispositionAdvice", "structuredLesions"] : []);
      setHistoryResultView(detail.ai_analysis ? "ai" : detail.video_analysis ? "video" : detail.ocr_analysis ? "ocr" : "ai");
      setTab(detail.ai_analysis || detail.video_analysis || detail.ocr_analysis ? "ai" : "case");
      notify(`已读取本地历史病例 ${detail.exam_id}。`);
    } catch (error) {
      if (selection !== caseSelectionSequence.current) return;
      setLocalPreview(null);
      setLocalCase(null);
      const message = error instanceof Error ? error.message : "无法读取本地历史病例。";
      setCaseDetailState("failed");
      setCaseDetailMessage(message);
      notify(`${message} 可在右侧重试。`);
    }
  };

  const requestCaseSelection = (id: string) => {
    if (id === selectedId) return;
    if (hasUnsavedReviewChanges) {
      setPendingWorkspaceAction({ kind: "case", caseId: id });
      return;
    }
    void selectSidebarCase(id);
  };

  const requestImportCenter = () => {
    if (!localCase) {
      openStandaloneCaseDialog();
      notify("请先建立病例。创建完成后即可向同一病例导入多张图片、报告或视频。");
      return;
    }
    if (hasUnsavedReviewChanges) {
      setPendingWorkspaceAction({ kind: "import" });
      return;
    }
    setImportCenterOpen(true);
  };

  const openStandaloneCaseDialog = () => {
    setStandaloneCaseCreation(true);
    setPendingCaseAction(null);
    setCaseForm({ examId: suggestedExamId(), patientId: "", examType: "消化内镜检查" });
    setCaseDialogOpen(true);
  };

  const requestNewCase = () => {
    if (hasUnsavedReviewChanges) {
      setPendingWorkspaceAction({ kind: "new-case" });
      return;
    }
    openStandaloneCaseDialog();
  };

  const requestArchiveCase = (examId: string) => {
    if (!desktopRuntime) {
      notify("病例归档仅在 Windows 本地病例库中可用。");
      return;
    }
    if (examId === selectedId && (caseAnalysisBusy || cloudAiAssistBusy)) {
      notify("当前病例仍在分析或生成建议，请完成或取消任务后再归档。");
      return;
    }
    if (examId === selectedId && hasUnsavedReviewChanges) {
      notify("当前病例有未保存的医生复核修改，请先保存或放弃修改后再归档。");
      return;
    }
    setPendingArchiveCaseId(examId);
  };

  const confirmArchiveCase = async () => {
    const examId = pendingArchiveCaseId;
    if (!examId || caseArchiveBusy) return;
    setCaseArchiveBusy(true);
    try {
      const detail = await api.setCaseWorkspaceArchived(examId, true);
      upsertCaseSummary(detail);
      if (selectedId === examId) {
        caseSelectionSequence.current += 1;
        abandonLocalTask();
        invalidateWorkspaceWrites();
        setSelectedId("");
        setLocalCase(null);
        setLocalPreview(null);
        setTemporaryImageSourcePath(null);
        setGeneratedReport(null);
        setFusionConfirmation(null);
        setLocalReviewForm(emptyReviewForm());
        setReviewFormBinding(null);
        setAnalysis(initialAnalysis);
        setOcrAnalysis(initialOcrAnalysis);
        setVideoAnalysis(initialVideoAnalysis);
        setCorrectedOcrText("");
        setTab("ai");
      }
      setCaseScope("active");
      setStatusFilter("全部");
      setPendingArchiveCaseId(null);
      notify(`病例 ${examId} 已归档并从当前工作隐藏，可在“本地历史”中恢复。`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "病例归档失败，请稍后重试。");
    } finally {
      setCaseArchiveBusy(false);
    }
  };

  const restoreArchivedCase = async (examId: string) => {
    if (!desktopRuntime || caseArchiveBusy) return;
    setCaseArchiveBusy(true);
    try {
      const detail = await api.setCaseWorkspaceArchived(examId, false);
      upsertCaseSummary(detail);
      setCaseScope("active");
      setStatusFilter("全部");
      notify(`病例 ${examId} 已恢复到当前工作。`);
      await selectSidebarCase(examId);
    } catch (error) {
      notify(error instanceof Error ? error.message : "病例恢复失败，请稍后重试。");
    } finally {
      setCaseArchiveBusy(false);
    }
  };

  const openCaseImage = async (item: CaseImageItem) => {
    if (!localCase || item.mediaKind !== "image") return;
    const operation = ++filePickerSequence.current;
    const selection = ++caseSelectionSequence.current;
    abandonLocalTask();
    invalidateWorkspaceWrites();
    try {
      const matched = localCase.image_analyses.find((record) => (
        record.source_hash?.toLowerCase() === item.sourceHash.toLowerCase()
      ));
      if (operation !== filePickerSequence.current || selection !== caseSelectionSequence.current) return;
      setSelectedCaseImageHash(item.sourceHash);
      setLocalPreview({
        kind: "image",
        sourcePath: item.sourcePath,
        assetUrl: item.assetUrl,
        label: `${item.fileName} · 当前病例第 ${Math.max(1, caseImages.findIndex((image) => image.sourceHash === item.sourceHash) + 1)} 张`,
        isPdf: false,
      });
      setTemporaryImageSourcePath(null);
      setPresentationMode(false);
      setCompetitionPrefill(null);
      setGeneratedReport(null);
      setFusionConfirmation(null);
      setFocusedFindingId(null);
      setOverlay(Boolean(matched?.analysis.findings.some((finding) => finding.box)));
      setAnalysis(matched
        ? { state: "completed", progress: 100, message: "已载入该图片在本地病例库中的 AI 分析记录。", result: matched.analysis, error: null }
        : { ...initialAnalysis, message: "该图片已归档到当前病例，正在准备首次本地 AI 分析。" });
      const matchedReview = matched?.review || null;
      setLocalReviewForm(matchedReview
        ? reviewToForm(matchedReview)
        : buildAiReviewPrefill(emptyReviewForm(), matched?.analysis || null, localCase.ocr_analysis || null, true));
      setReviewFormBinding(reviewToBinding(matchedReview));
      doctorEditedReviewFields.current = new Set(matchedReview ? ["decision", "note", "reviewedBy", "conclusion", "doctorResult", "recommendations", "dispositionAdvice", "structuredLesions"] : []);
      autoAnalysisSource.current = matched ? `image:${item.sourcePath}` : "";
      setTab("ai");
      resetViewer();
      notify(matched
        ? `已切换到 ${item.fileName}，并恢复该图片的 AI 标注。`
        : `已切换到 ${item.fileName}，正在使用当前病例编号进行首次分析。`);
    } catch (error) {
      if (operation === filePickerSequence.current && selection === caseSelectionSequence.current) {
        notify(error instanceof Error ? error.message : "无法打开该病例图片。");
      }
    }
  };

  const finishCurrentCase = () => {
    if (!localCase) {
      notify("当前没有打开的本地病例。");
      return;
    }
    setFinishCaseOpen(true);
  };

  const continueCurrentCaseReview = () => {
    setFinishCaseOpen(false);
    setRightCollapsed(false);
    setCompactAnalysisOpen(true);
    setTab(!localAiRunId && !localOcrDocumentId ? "ai" : "doctor");
    notify(!localAiRunId && !localOcrDocumentId
      ? "请先导入并分析一份资料，完成后再进入医生复核。"
      : "已打开医生复核页，请按缺项清单补全、保存并完成本地确认。");
  };

  const confirmFinishCurrentCase = () => {
    if (!localCase) {
      setFinishCaseOpen(false);
      return;
    }
    if (localCase.status !== "completed" || localCase.review?.sign_status !== "signed") {
      continueCurrentCaseReview();
      return;
    }
    const finishedExamId = localCase.exam_id;
    setFinishCaseOpen(false);
    caseSelectionSequence.current += 1;
    abandonLocalTask();
    setSelectedId("");
    setLocalCase(null);
    setLocalPreview(null);
    setGeneratedReport(null);
    setFusionConfirmation(null);
    setLocalReviewForm(emptyReviewForm());
    setReviewFormBinding(null);
    setAnalysis(initialAnalysis);
    setOcrAnalysis(initialOcrAnalysis);
    setCorrectedOcrText("");
    setCaseScope("active");
    setStatusFilter("全部");
    setTab("ai");
    notify(`病例 ${finishedExamId} 已结束并保存在“本地历史”。`);
  };

  const discardReviewChangesAndContinue = () => {
    const action = pendingWorkspaceAction;
    setPendingWorkspaceAction(null);
    setReviewSignOpen(false);
    setGeneratedReport(null);
    setLocalReviewForm(reviewToForm(localCase?.review));
    setReviewFormBinding(reviewToBinding(localCase?.review));
    if (!action) return;
    if (action.kind === "case") {
      void selectSidebarCase(action.caseId);
      return;
    }
    if (action.kind === "new-case") {
      openStandaloneCaseDialog();
      return;
    }
    setImportCenterOpen(true);
  };

  useEffect(() => {
    competitionNarrativeSequence.current += 1;
    setCompetitionNarrativeVariant("comprehensive");
    setCompetitionNarrativeProgress(null);
  }, [competitionPrefill?.casePackage.caseId]);

  const switchCompetitionNarrativeVariant = async (variant: CompetitionNarrativeVariant) => {
    if (!competitionPrefill || variant === competitionNarrativeVariant || competitionNarrativeProgress) return;
    const operation = ++competitionNarrativeSequence.current;
    const sourceCaseId = competitionPrefill.casePackage.caseId;
    setCompetitionNarrativeProgress({ progress: 18, message: "正在读取当前病例的结构化证据。" });
    await waitForUiCommit();
    if (operation !== competitionNarrativeSequence.current) return;

    const nextPrefill = buildCompetitionCasePanelPrefill(competitionPrefill.casePackage, variant);
    setCompetitionNarrativeProgress({ progress: 58, message: "正在按所选方案重组检查所见、结论与建议。" });
    await waitForUiCommit();
    if (operation !== competitionNarrativeSequence.current || sourceCaseId !== competitionPrefill.casePackage.caseId) return;

    if (!nextPrefill.report.findings.length || !nextPrefill.report.impression.length || !nextPrefill.sourceEvidenceId) {
      setCompetitionNarrativeProgress(null);
      notify("当前病例缺少可追溯的报告证据，未切换预置方案。");
      return;
    }
    setCompetitionNarrativeProgress({ progress: 82, message: "正在校验来源约束与未知字段。" });
    await waitForUiCommit();
    if (operation !== competitionNarrativeSequence.current) return;

    setCompetitionPrefill(nextPrefill);
    setCompetitionNarrativeVariant(variant);
    if (
      displayedReviewStatus !== "signed"
      && !localReviewForm.stashed
      && doctorEditedReviewFields.current.size === 0
    ) {
      setLocalReviewForm(competitionPrefillReviewToForm(nextPrefill));
    }
    setCompetitionNarrativeProgress({
      progress: 100,
      message: variant === "focused" ? "重点版已载入。" : "完整复核版已载入。",
    });
    await waitForUiCommit(140);
    if (operation === competitionNarrativeSequence.current) setCompetitionNarrativeProgress(null);
    notify(variant === "focused"
      ? "已切换为本地预置重点版；没有调用外网，医生已编辑内容不会被覆盖。"
      : "已切换为本地预置完整复核版；没有调用外网，医生已编辑内容不会被覆盖。");
  };

  const resolvedLeft = leftCollapsed ? 58 : leftWidth;
  const resolvedRight = rightCollapsed ? 58 : rightWidth;
  const historyAnalysis = <div className="space-y-3">
    <div className="grid grid-cols-3 gap-1 rounded-workstation border border-line bg-panel p-1">
      <Button size="compact" variant={historyResultView === "ai" ? "default" : "ghost"} onClick={() => setHistoryResultView("ai")}>图像 AI</Button>
      <Button size="compact" variant={historyResultView === "video" ? "default" : "ghost"} onClick={() => setHistoryResultView("video")}>视频 AI</Button>
      <Button size="compact" variant={historyResultView === "ocr" ? "default" : "ghost"} onClick={() => setHistoryResultView("ocr")}>报告 OCR</Button>
    </div>
    {historyResultView === "ocr"
      ? <OcrFindings readOnly serviceState={serviceState} serviceMessage={serviceMessage} analysis={ocrAnalysis} correctedText={correctedOcrText} onCorrectedText={setCorrectedOcrText} onCheckService={() => void checkLocalService()} onOpenLogs={() => void openLocalLogs()} onRecognize={() => undefined} onReanalyze={() => undefined} onCancel={() => undefined} />
      : historyResultView === "video"
        ? <VideoAnalysisPanel analysis={videoAnalysis} inspection={null} message="已从本地病例库恢复视频 AI 结果。打开已导入原视频后可按时间定位复核。" onCancel={() => undefined} onOpenSpatial={() => undefined} onSelectSegment={(timestampMs) => notify(`疑似片段位于 ${formatVideoTimestamp(timestampMs)}，请先打开已导入原视频后定位复核。`)} />
        : <AiFindings findings={visualFindings} sourceMode="local" readOnly serviceState={serviceState} serviceMessage={serviceMessage} analysis={analysis} onCheckService={() => void checkLocalService()} onOpenLogs={() => void openLocalLogs()} onStart={() => undefined} onCancel={() => undefined} notify={notify} />}
  </div>;
  const competitionAiSummary = competitionPrefill ? <section className="rounded-workstation border border-ai/30 bg-ai/5 p-3">
    <div className="flex items-center justify-between gap-3">
      <div><p className="text-sm font-semibold text-ink">病例资料辅助预整理</p><p className="mt-1 text-xs text-ai">{competitionPrefill.casePackage.title}</p></div>
      <span className="shrink-0 rounded-workstation border border-review/35 px-2 py-1 text-[10px] text-review">待本地分析与医生核对</span>
    </div>
    <p className="mt-3 text-xs leading-5 text-ink">{competitionPrefill.ai.headline}</p>
    <p className="mt-2 text-xs leading-5 text-muted">{competitionPrefill.ai.summary}</p>
    {competitionPrefill.ai.findings.length ? <div className="mt-3 space-y-2 border-t border-line pt-3">
      <p className="text-[11px] font-semibold text-ink">结构化发现</p>
      {competitionPrefill.ai.findings.map((finding, index) => <div key={finding.findingId} className="rounded-workstation border border-line bg-panel/70 p-2.5 text-xs leading-5">
        <div className="flex items-start justify-between gap-2"><span className="font-medium text-ink">发现 {index + 1} · {finding.label}</span><span className="shrink-0 text-review">{finding.location}</span></div>
        <p className="mt-1 text-muted">{finding.evidence.join("；") || "依据来自同一已审核病例包，待医生查看原始资料复核。"}</p>
        <p className="mt-1 text-[10px] text-subtle">证据级别：{finding.evidenceGrade === "expert_annotation" ? "专家标注" : finding.evidenceGrade === "official_dataset_label" ? "公开数据集官方标签" : "病例包文字证据"}；不强填未知尺寸、形态或病理。</p>
      </div>)}
    </div> : <p className="mt-3 rounded-workstation border border-line bg-panel/70 p-2 text-xs leading-5 text-muted">该病例包没有可验证的结构化病灶，不会为了展示强行补写尺寸、形态或病理。</p>}
    {competitionPrefill.ai.riskRationale.map((item) => <p key={item} className="mt-2 text-[11px] leading-4 text-muted">依据：{item}</p>)}
    <p className="mt-3 border-t border-line pt-3 text-[10px] leading-4 text-subtle">同一病例包已预填 AI发现、医生复核草稿、病例信息、报告草稿和对应3D；本地模型/OCR完成后继续补充，不覆盖医生记录。</p>
  </section> : null;
  const competitionReportSummary = competitionPrefill ? <section className="mb-3 rounded-workstation border border-ai/30 bg-ai/5 p-3" data-competition-report-prefill>
    <div className="flex items-start justify-between gap-3"><div><p className="text-sm font-semibold text-ink">{competitionPrefill.report.title}</p><p className="mt-1 text-xs text-ai">{competitionPrefill.casePackage.title}</p></div><span className="shrink-0 rounded-workstation border border-review/35 px-2 py-1 text-[10px] text-review">AI草稿 · 待医生确认</span></div>
    <div className="mt-3 rounded-workstation border border-line bg-panel/75 p-2.5" data-competition-narrative-switcher>
      <div className="flex items-center justify-between gap-3">
        <div><p className="text-xs font-medium text-ink">病例文本方案</p><p className="mt-0.5 text-[10px] leading-4 text-subtle">两套内容均由当前病例的本地证据生成，不代表云端 API 返回。</p></div>
        <span className="shrink-0 rounded-workstation border border-ai/30 px-2 py-0.5 text-[10px] text-ai">本地预置 · 可追溯</span>
      </div>
      <div className="mt-2 grid grid-cols-2 gap-2">
        <Button size="compact" variant={competitionNarrativeVariant === "focused" ? "default" : "quiet"} disabled={Boolean(competitionNarrativeProgress)} onClick={() => void switchCompetitionNarrativeVariant("focused")}>方案 A · 重点版</Button>
        <Button size="compact" variant={competitionNarrativeVariant === "comprehensive" ? "default" : "quiet"} disabled={Boolean(competitionNarrativeProgress)} onClick={() => void switchCompetitionNarrativeVariant("comprehensive")}>方案 B · 完整版</Button>
      </div>
      {competitionNarrativeProgress ? <div className="mt-2" role="status" aria-live="polite">
        <div className="flex items-center justify-between gap-2 text-[10px] text-ai"><span>{competitionNarrativeProgress.message}</span><span>{competitionNarrativeProgress.progress}%</span></div>
        <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-panel-float"><div className="h-full rounded-full bg-ai transition-[width] duration-200" style={{ width: `${competitionNarrativeProgress.progress}%` }} /></div>
      </div> : null}
    </div>
    <div className="mt-3 space-y-3 text-xs leading-5">
      <div><p className="font-medium text-ink">检查所见</p>{competitionPrefill.report.findings.map((item) => <p key={item} className="mt-1 border-l-2 border-ai/50 pl-2 text-muted">{item}</p>)}</div>
      <div><p className="font-medium text-ink">初步印象</p>{competitionPrefill.report.impression.map((item) => <p key={item} className="mt-1 text-muted">{item}</p>)}</div>
      <div><p className="font-medium text-ink">复核与随访建议</p>{competitionPrefill.report.recommendations.map((item) => <p key={item} className="mt-1 text-muted">· {item}</p>)}<p className="mt-1 text-muted">· {competitionPrefill.report.dispositionAdvice}</p></div>
      {competitionPrefill.report.informationGaps.length ? <div className="rounded-workstation border border-review/30 bg-review/5 p-2"><p className="font-medium text-review">仍需补充</p>{competitionPrefill.report.informationGaps.map((item) => <p key={item} className="mt-1 text-muted">· {item}</p>)}</div> : null}
    </div>
    <p className="mt-3 border-t border-line pt-3 text-[10px] leading-4 text-subtle">{competitionPrefill.report.notice}</p>
  </section> : null;
  const analysisContent = desktopRuntime && !localPreview
    ? caseDetailState === "loading"
      ? <LoadingState title="正在读取病例详情" detail={caseDetailMessage} />
      : caseDetailState === "failed" && selectedId
        ? <ErrorState title="病例详情读取失败" detail={caseDetailMessage} retryLabel="重新读取病例" onRetry={() => void selectSidebarCase(selectedId)} />
        : localCase
          ? <EmptyState title="病例已建立，等待导入资料" detail={`当前病例 ${localCase.exam_id} 尚未导入检查资料。点击左下角“导入检查资料”，选择内镜图片、检查报告或视频即可继续。`} />
          : <EmptyState title="请选择病例或导入资料" detail="左侧显示本机 SQLite 病例。选择历史病例可查看已保存结果，导入内镜图片或检查报告可开始新的本地分析。" />
    : sourceMode === "report"
      ? <div className="space-y-3">{competitionAiSummary}<OcrFindings serviceState={serviceState} serviceMessage={serviceMessage} analysis={ocrAnalysis} correctedText={correctedOcrText} onCorrectedText={setCorrectedOcrText} onCheckService={() => void checkLocalService()} onOpenLogs={() => void openLocalLogs()} onRecognize={() => void startLocalOcr()} onReanalyze={() => void reanalyzeLocalOcr()} onCancel={() => void cancelLocalTask()} /></div>
      : sourceMode === "history"
        ? historyAnalysis
        : sourceMode === "video"
          ? <div className="space-y-3">{competitionAiSummary}<VideoAnalysisPanel analysis={videoAnalysis} inspection={videoInspection} message={videoMessage} onCancel={() => void cancelLocalTask()} onOpenSpatial={() => setReconstructionOpen(true)} onSelectSegment={(timestampMs, segmentId) => { const segment = videoAnalysis.result?.segments.find((item) => item.segment_id === segmentId); setSelectedVideoSegmentId(segmentId); setSelectedVideoKeyframeId(null); if (segment) setVideoReviewForm((value) => ({ ...value, label: segment.label === "疑似息肉区域" ? "suspected_polyp" : "residue_or_occlusion" })); seekVideo(timestampMs); setTab("doctor"); }} /></div>
        : <div className="space-y-3">{competitionAiSummary}<AiFindings findings={visualFindings} sourceMode={sourceMode === "prototype" ? "prototype" : "local"} serviceState={serviceState} serviceMessage={serviceMessage} analysis={analysis} onCheckService={() => void checkLocalService()} onOpenLogs={() => void openLocalLogs()} onStart={() => void startLocalAnalysis()} onReselect={() => void importLocalImage(false)} onStartTemporary={() => void startLocalAnalysis(null)} onCancel={() => void cancelLocalTask()} onLocateFinding={locateFinding} notify={notify} />{sourceMode === "image" && visualImage ? <section className="rounded-workstation border border-ai/25 bg-ai/5 p-3"><p className="text-sm font-semibold text-ink">单图 AI 内腔三维示意</p><p className="mt-1 text-xs leading-5 text-muted">用当前内镜图像作内壁纹理，将模型候选框映射到相对腔壁位置。可拖动旋转观察，也可切回原图定位；它用于展示和候选点复核，不是患者真实三维结构或毫米测量。</p><Button className="mt-3 w-full" size="compact" variant="quiet" onClick={() => setImageSpatialOpen(true)}>打开单图内腔示意</Button></section> : null}</div>;
  const selectedVideoKeyframe = videoInspection?.keyframes.find((item) => item.keyframe_id === selectedVideoKeyframeId) || null;
  const selectedVideoSegment = videoAnalysis.result?.segments.find((item) => item.segment_id === selectedVideoSegmentId) || null;
  const candidatePanel = localCase && (sourceMode === "video" || localCase.video_keyframe_reviews.length > 0) ? <>
    <TrainingCandidatePanel candidates={localCase.training_candidates || []} qcBy={candidateQcForm.qcBy} qcNote={candidateQcForm.qcNote} datasetVersion={candidateQcForm.datasetVersion} busyCandidateId={candidateQcBusyId} exporting={candidateExporting} disabled={serviceState !== "ready"} onQcBy={(qcBy) => setCandidateQcForm((value) => ({ ...value, qcBy }))} onQcNote={(qcNote) => setCandidateQcForm((value) => ({ ...value, qcNote }))} onDatasetVersion={(datasetVersion) => setCandidateQcForm((value) => ({ ...value, datasetVersion }))} onReview={(candidateId, status) => void reviewTrainingCandidate(candidateId, status)} onExport={() => void exportTrainingCandidates()} />
    {sourceMode === "video" && (localCase.video_keyframe_reviews.length > 0 || competitionPrefill) ? <><DoctorReviewPanel decision={localReviewForm.decision} note={localReviewForm.note} reviewedBy={localReviewForm.reviewedBy} conclusion={localReviewForm.conclusion} doctorResult={localReviewForm.doctorResult} recommendations={localReviewForm.recommendations} dispositionAdvice={localReviewForm.dispositionAdvice} structuredLesions={localReviewForm.structuredLesions} saving={reviewSaving} disabled={serviceState !== "ready" || reviewSigning || caseAnalysisBusy || Boolean(competitionPrefill && !localAiRunId)} readOnly={displayedReviewStatus === "signed"} canPrefill={false} aiPrefilled={Boolean(competitionPrefill)} paidAiEnabled={false} aiGenerationBusy={false} onPrefill={() => notify("视频病例请依据已保存关键帧填写病例级医生结论。")} onDecision={(decision) => markReviewDirty("decision", decision as ReviewDecision)} onNote={(note) => markReviewDirty("note", note)} onReviewedBy={(reviewedBy) => markReviewDirty("reviewedBy", reviewedBy)} onConclusion={(conclusion) => markReviewDirty("conclusion", conclusion)} onDoctorResult={(doctorResult) => markReviewDirty("doctorResult", doctorResult)} onRecommendations={(recommendations) => markReviewDirty("recommendations", recommendations)} onDispositionAdvice={(dispositionAdvice) => markReviewDirty("dispositionAdvice", dispositionAdvice)} onStructuredLesions={(structuredLesions) => markReviewDirty("structuredLesions", structuredLesions)} onSave={() => void saveLocalReview()} notify={notify} />{competitionPrefill && !localAiRunId ? <p className="mt-3 rounded-workstation border border-review/30 bg-review/5 p-2 text-xs leading-5 text-review">视频病例草稿已展示；完成本地关键帧分析并形成可追溯运行记录后方可保存医生复核。</p> : null}</> : null}
  </> : null;
  const reportReconstructionRecord = localCase?.reconstruction_records.find((record) => record.reconstruction_id === reportReconstructionId) || null;
  const historicalVideoAvailable = sourceMode === "history"
    && Boolean(localCase && (localCase.video_keyframe_reviews.length || localCase.reconstruction_records.length));
  const historicalReportAvailable = sourceMode === "history"
    && Boolean(localCase?.ocr_analysis && !localCase.ai_analysis && !historicalVideoAvailable);
  const restoreHistoricalSource = sourceMode === "history"
    ? historicalVideoAvailable
      ? () => void reauthorizeHistoricalVideo()
      : localCase?.ai_analysis
        ? () => void reauthorizeHistoricalImage()
        : historicalReportAvailable
          ? () => void restoreHistoricalReport()
        : localCase
          ? () => void reauthorizeHistoricalImage()
          : undefined
    : undefined;
  const historicalSourceLabel = historicalVideoAvailable ? "原视频" : historicalReportAvailable ? "原报告" : "原图";
  const reviewSyncWarning = (reviewFormBinding || localCase?.review) && !reviewSourceMatchesCurrent
    ? <div role="alert" className="mb-3 rounded-workstation border border-critical/35 bg-critical/5 p-3 text-xs leading-5 text-critical">病例库中已有不同的复核版本。当前屏幕表单保持原内容，但已阻止保存和本地确认；请从病例列表显式重新读取。</div>
    : null;
  const doctorContent = sourceMode === "video"
    ? <><VideoKeyframeReviewPanel keyframe={selectedVideoKeyframe} segment={selectedVideoSegment} label={videoReviewForm.label} decision={videoReviewForm.decision} note={videoReviewForm.note} reviewedBy={videoReviewForm.reviewedBy} trainingCandidate={videoReviewForm.trainingCandidate} saving={videoReviewSaving} disabled={serviceState !== "ready"} caseBound={Boolean(localCase)} reviews={localCase?.video_keyframe_reviews || []} onLabel={(label) => setVideoReviewForm((value) => ({ ...value, label }))} onDecision={(decision) => setVideoReviewForm((value) => ({ ...value, decision }))} onNote={(note) => setVideoReviewForm((value) => ({ ...value, note }))} onReviewedBy={(reviewedBy) => setVideoReviewForm((value) => ({ ...value, reviewedBy }))} onTrainingCandidate={(trainingCandidate) => setVideoReviewForm((value) => ({ ...value, trainingCandidate }))} onCreateCase={() => setCaseDialogOpen(true)} onSave={() => void saveVideoKeyframeReview()} />{candidatePanel}</>
    : sourceMode === "history" && (localCase?.video_keyframe_reviews.length || localCase?.reconstruction_records.length)
      ? <><VideoKeyframeReviewHistory reviews={localCase.video_keyframe_reviews} />{candidatePanel}</>
      : localSource
        ? (isTemporaryImageAnalysis
          ? <EmptyState title="临时分析未写入病例" detail="为避免把已归档影像错误关联到当前患者，本次只展示模型标注和复核建议。请从左侧病例列表打开原病例，或导入新的影像后再保存医生复核。" />
          : !localCase || (!localAiRunId && !localOcrDocumentId && !competitionPrefill)
          ? <EmptyState title="尚不能保存医生复核" detail="请先建立本地病例，再完成一次写入病例库的图像分析或报告 OCR。" />
          : <><DoctorReviewPanel decision={localReviewForm.decision} note={localReviewForm.note} reviewedBy={localReviewForm.reviewedBy} conclusion={localReviewForm.conclusion} doctorResult={localReviewForm.doctorResult} recommendations={localReviewForm.recommendations} dispositionAdvice={localReviewForm.dispositionAdvice} structuredLesions={localReviewForm.structuredLesions} trainingCandidate={imageTrainingCandidate} saving={reviewSaving} disabled={serviceState !== "ready" || reviewSigning || caseAnalysisBusy || Boolean(competitionPrefill && !localAiRunId && !localOcrDocumentId)} readOnly={displayedReviewStatus === "signed"} canPrefill={Boolean(localAiRunId && (analysis.result || localCase?.ai_analysis))} aiPrefilled={Boolean(competitionPrefill) || isAiPrefilledText(localReviewForm.conclusion) || isAiPrefilledText(localReviewForm.note)} paidAiEnabled={cloudAiServiceConfigured} aiGenerationBusy={cloudAiAssistBusy || cloudAiDraftRestoring} aiGenerationProgress={cloudAiAssistProgress?.progress} aiGenerationMessage={cloudAiAssistProgress?.message} aiGenerationResult={visibleCloudAiAssistDraft ? cloudAiDraftForPresentation(visibleCloudAiAssistDraft.content) : undefined} aiGenerationSource={visibleCloudAiAssistDraft ? `${visibleCloudAiAssistDraft.provider} · ${visibleCloudAiAssistDraft.model}` : undefined} aiGenerationCacheHit={Boolean(visibleCloudAiAssistDraft?.cacheHit)} aiGenerationError={cloudAiAssistError || undefined} aiGenerationAdopted={Boolean(adoptedCloudAiAssistDraft)} onPrefill={generatePaidAiReviewDraft} onDecision={(decision) => markReviewDirty("decision", decision as ReviewDecision)} onNote={(note) => markReviewDirty("note", note)} onReviewedBy={(reviewedBy) => markReviewDirty("reviewedBy", reviewedBy)} onConclusion={(conclusion) => markReviewDirty("conclusion", conclusion)} onDoctorResult={(doctorResult) => markReviewDirty("doctorResult", doctorResult)} onRecommendations={(recommendations) => markReviewDirty("recommendations", recommendations)} onDispositionAdvice={(dispositionAdvice) => markReviewDirty("dispositionAdvice", dispositionAdvice)} onStructuredLesions={(structuredLesions) => markReviewDirty("structuredLesions", structuredLesions)} onTrainingCandidate={localAiRunId ? setImageTrainingCandidate : undefined} onSave={() => void saveLocalReview()} notify={notify} />{competitionPrefill && !localAiRunId && !localOcrDocumentId ? <p className="mt-3 rounded-workstation border border-review/30 bg-review/5 p-2 text-xs leading-5 text-review">病例包草稿已完整展示，但在本地模型或 OCR 形成可追溯运行记录前不能保存为医生复核记录。</p> : null}</>)
        : <DoctorReviewPanel decision={currentReview.decision} note={currentReview.note} reviewedBy={currentReview.reviewedBy} conclusion={currentReview.conclusion} doctorResult={currentReview.doctorResult} recommendations={currentReview.recommendations} dispositionAdvice={currentReview.dispositionAdvice} structuredLesions={currentReview.structuredLesions} onDecision={(decision) => updateReview({ decision: decision as ReviewDecision, stashed: false })} onNote={(note) => updateReview({ note, stashed: false })} onReviewedBy={(reviewedBy) => updateReview({ reviewedBy, stashed: false })} onConclusion={(conclusion) => updateReview({ conclusion, stashed: false })} onDoctorResult={(doctorResult) => updateReview({ doctorResult, stashed: false })} onRecommendations={(recommendations) => updateReview({ recommendations, stashed: false })} onDispositionAdvice={(dispositionAdvice) => updateReview({ dispositionAdvice, stashed: false })} onStructuredLesions={(structuredLesions) => updateReview({ structuredLesions, stashed: false })} onSave={() => { updateReview({ stashed: true }); notify("辅助复核草稿仅保留在当前会话，未覆盖 AI 原始结果。"); }} notify={notify} />;

  return <WorkstationShell>
    <TopContextBar patient={displayedPatient} examId={displayedExamId} reviewer={localReviewForm.reviewedBy || localCase?.review?.reviewed_by || ""} serviceState={serviceState} cloudState={cloudAiConnectionState} onImport={requestImportCenter} onAssistant={() => setMedicalAssistantOpen(true)} onGuide={() => setGuideOpen(true)} onSettings={() => setSettingsOpen(true)} />
    <section className="workstation-grid" style={{ gridTemplateColumns: `${resolvedLeft}px 5px minmax(0, 1fr) 5px ${resolvedRight}px` }}>
      <ResizablePanel className="border-r border-line bg-panel-muted">
        <CaseSidebar
          collapsed={leftCollapsed}
          cases={filteredCases}
          selectedId={selectedId}
          filter={search}
          status={statusFilter}
          scope={caseScope}
          sourceLabel={desktopRuntime ? "本地 SQLite 病例" : "预置病例用于界面检查"}
          loadState={caseListState}
          loadMessage={caseListMessage}
          onFilter={setSearch}
          onStatus={setStatusFilter}
          onScope={(scope) => { setCaseScope(scope); setStatusFilter("全部"); }}
          onSelect={requestCaseSelection}
          onArchive={requestArchiveCase}
          onRestore={(examId) => void restoreArchivedCase(examId)}
          onRetry={() => { if (serviceState === "ready") void refreshCaseSummaries(); else void checkLocalService(); }}
           onCollapse={() => setLeftCollapsed((value) => !value)}
          onNewCase={requestNewCase}
          onFinishCurrent={finishCurrentCase}
          currentCaseCompleted={localCase?.status === "completed" && localCase.review?.sign_status === "signed"}
          onOpenImport={requestImportCenter}
        />
      </ResizablePanel>
      <div className="panel-divider" role="separator" aria-label="调整病例面板宽度" aria-orientation="vertical" aria-valuemin={MIN_LEFT_WIDTH} aria-valuemax={MAX_LEFT_WIDTH} aria-valuenow={leftWidth} tabIndex={leftCollapsed ? -1 : 0} title="拖动或使用左右方向键调整病例面板宽度" onPointerDown={startPanelResize("left")} onKeyDown={resizePanelWithKeyboard("left")} />
      <section className="flex min-w-0 flex-col bg-canvas">
        <ViewerToolbar overlay={overlay} presentationMode={presentationMode} zoom={zoom} sourceMode={sourceMode} hasSource={!desktopRuntime || Boolean(localPreview?.assetUrl)} hasImageFindings={visualFindings.some((finding) => finding.box !== null)} hasThreeDimensionalSource={Boolean(competitionImageUrl)} localAnalysisState={localAnalysisState} onOverlay={() => setOverlay((value) => !value)} onPresentationMode={() => setPresentationMode((value) => !value)} onZoom={resetViewer} onThreeDimensional={() => { if (sourceMode === "video") setReconstructionOpen(true); else if ((sourceMode === "prototype" || sourceMode === "image" || sourceMode === "history" || (sourceMode === "report" && competitionImageUrl)) && visualImage) setImageSpatialOpen(true); }} onFullscreen={() => void toggleFullscreen()} onOpenAnalysis={() => { setRightCollapsed(false); setCompactAnalysisOpen(true); }} onRestoreHistoricalImage={restoreHistoricalSource} historicalSourceLabel={historicalSourceLabel} />
        {desktopRuntime && localCase && caseImages.length > 0 ? <div className="flex items-center gap-2 border-b border-line bg-panel-muted px-3 py-2" data-case-image-strip>
          <div className="min-w-0 flex-1 overflow-x-auto">
            <div className="flex w-max items-center gap-2">
              <span className="sticky left-0 z-10 bg-panel-muted pr-1 text-[11px] text-muted">病例影像 {caseImages.length} 张</span>
              {caseImages.map((item, index) => {
                const analyzed = localCase.image_analyses.some((record) => record.source_hash?.toLowerCase() === item.sourceHash.toLowerCase());
                const selected = selectedCaseImageHash === item.sourceHash;
                return <button key={item.sourceHash} type="button" title={`打开第 ${index + 1} 张：${item.fileName}`} onClick={() => void openCaseImage(item)} className={`group flex h-12 w-20 shrink-0 items-center gap-1.5 rounded-workstation border px-1.5 text-left transition-workstation ${selected ? "border-ai bg-ai/10" : "border-line bg-canvas hover:border-ai/55"}`}>
                  <img src={item.assetUrl} alt="" className="h-8 w-9 shrink-0 rounded-[3px] object-cover" />
                  <span className="min-w-0"><span className="block text-[10px] font-medium text-ink">图 {index + 1}</span><span className={`block text-[9px] ${analyzed ? "text-confirmed" : "text-review"}`}>{analyzed ? "已分析" : "待分析"}</span></span>
                </button>;
              })}
            </div>
          </div>
          <Button size="compact" variant="quiet" title="继续向当前病例导入图片" onClick={() => void importLocalImage(false)}>添加图片</Button>
        </div> : null}
        {desktopRuntime && !localPreview && caseDetailState === "loading" ? <div role="status" className="flex items-center justify-between border-b border-ai/25 bg-ai/5 px-3 py-2 text-xs text-ai"><span>{caseDetailMessage || "正在读取病例详情。"}</span><span>请稍候</span></div> : null}
        {desktopRuntime && !localPreview && caseDetailState === "failed" && selectedId ? <div role="alert" className="flex items-center justify-between gap-3 border-b border-critical/30 bg-critical/5 px-3 py-2 text-xs text-critical"><span className="truncate">病例详情读取失败：{caseDetailMessage}</span><Button size="compact" variant="quiet" onClick={() => void selectSidebarCase(selectedId)}>重新读取病例</Button></div> : null}
        <MedicalViewer viewerRef={viewerRef} videoRef={videoRef} overlay={overlay} presentationMode={presentationMode} zoom={zoom} offset={imageOffset} image={visualImage} imageLabel={visualLabel} findings={visualFindings} focusedFindingId={focusedFindingId} sourceMode={sourceMode} hasSource={!desktopRuntime || Boolean(localPreview?.assetUrl)} caseReady={desktopRuntime && Boolean(localCase)} currentExamId={localCase?.exam_id || ""} localAnalysisState={localAnalysisState} isPdf={localPreview?.isPdf} dragActive={dragActive} onVideoReady={() => setVideoPlaybackReady(true)} onVideoError={() => { setVideoPlaybackReady(false); setVideoState("failed"); setVideoMessage("WebView2 无法播放该视频编码，请转换为 H.264 MP4 或受支持的 WebM 后重试。"); }} onVideoTime={setVideoPositionMs} onVideoPlay={() => setPlaying(true)} onVideoPause={() => setPlaying(false)} onRestoreHistoricalImage={restoreHistoricalSource} historicalSourceLabel={historicalSourceLabel} onStartWorkflow={requestImportCenter} onPointerDown={startPan} onFit={() => resetViewer()} onOverlay={() => setOverlay((value) => !value)} onFullscreen={() => void toggleFullscreen()} />
      </section>
      <div className="panel-divider" role="separator" aria-label="调整分析面板宽度" aria-orientation="vertical" aria-valuemin={MIN_RIGHT_WIDTH} aria-valuemax={MAX_RIGHT_WIDTH} aria-valuenow={rightWidth} tabIndex={rightCollapsed ? -1 : 0} title="拖动或使用左右方向键调整分析面板宽度" onPointerDown={startPanelResize("right")} onKeyDown={resizePanelWithKeyboard("right")} />
      <ResizablePanel className={`border-l border-line bg-panel-muted${compactAnalysisOpen ? " compact-analysis-open" : ""}`}>
        {rightCollapsed ? <div className="flex h-full flex-col items-center gap-3 py-3"><Button size="icon" variant="ghost" title="展开分析面板" onClick={() => setRightCollapsed(false)}><PanelRightClose className="rotate-180" size={18} /></Button><Sparkles className="text-ai" size={17} /></div> : <AnalysisPanel tab={tab} onTab={setTab} onCollapse={() => { setCompactAnalysisOpen(false); setRightCollapsed(true); }}>
          {operationError ? <div role="alert" className="mx-3 mt-3 flex items-start gap-2 rounded-workstation border border-critical/35 bg-critical/5 p-3 text-xs leading-5 text-critical"><span className="min-w-0 flex-1">{operationError.scope === "review" ? "医生复核未保存" : operationError.scope === "report" ? "报告未生成" : operationError.scope === "fusion" ? "图文关联未确认" : "关键帧复核未保存"}：{operationError.message}</span><Button size="compact" variant="ghost" title="关闭错误提示" onClick={() => setOperationError(null)}>关闭</Button></div> : null}
          {tab === "ai" && analysisContent}
          {tab === "doctor" && <>{reviewSyncWarning}{doctorContent}</>}
          {tab === "case" && <><CaseInfo patient={displayedPatient} examId={displayedExamId} exam={competitionPrefill?.caseInfo.examType || (localSource ? localCase?.exam_type || (sourceMode === "report" ? "本地检查报告（未绑定）" : sourceMode === "video" ? "本地内镜检查视频（仅阅片）" : sourceMode === "image" ? "本地内镜图片（未绑定）" : "请选择本地病例") : current.exam)} date={competitionPrefill?.caseInfo.examDate || (localSource ? localCase?.exam_date || "未建立病例" : current.date)} localPreview={localSource} caseReady={desktopRuntime && Boolean(localCase)} sourceKind={sourceMode === "prototype" ? undefined : sourceMode} reconstructionMessage={sourceMode === "video" ? reconstructionMessage : undefined} integrityNotices={localCase?.integrity_notices} onCreateCase={() => setCaseDialogOpen(true)} onOpenReconstruction={sourceMode === "video" ? () => setReconstructionOpen(true) : undefined} onOpenCaseMedia={desktopRuntime && localCase ? () => void openCaseMediaDirectory(localCase.exam_id).catch((error) => notify(error instanceof Error ? error.message : "无法打开病例资料夹。")) : undefined} />{competitionPrefill ? <section className="mt-3 rounded-workstation border border-line bg-panel p-3 text-xs leading-5"><p className="font-semibold text-ink">病例包来源与完整性</p><p className="mt-2 text-muted">科室：{competitionPrefill.caseInfo.department}</p><p className="text-muted">资料类型：{competitionPrefill.caseInfo.primaryMediaKind === "video" ? "连续视频" : competitionPrefill.caseInfo.primaryMediaKind === "report" ? "检查报告" : "内镜图片"}；配套资料 {competitionPrefill.caseInfo.mediaCount} 组</p><p className="text-muted">来源：{competitionPrefill.caseInfo.sourceTitles.join("；")}</p><p className="mt-2 text-[10px] text-subtle">仅展示来源资料实际提供的信息；年龄、性别、尺寸、病理等未知字段保持“未提供”。</p></section> : null}</>}
    {tab === "report" && <>
      <section data-spatial-review-access className="mb-3 rounded-workstation border border-line bg-panel p-3">
        <div className="flex items-start gap-3"><span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-workstation border border-ai/35 bg-ai/10 text-ai"><Box size={16} /></span><div className="min-w-0 flex-1"><p className="text-sm font-semibold text-ink">空间复核边界</p><p className="mt-1 text-xs leading-5 text-muted">{sourceMode === "image" ? "单张内镜图可展示基于当前影像纹理与候选位置的可旋转内腔三维示意，便于展示与候选点复核；它不是真实患者三维结构，不提供毫米测量、体积或手术定位。连续视频、稳定视差与设备标定通过后，才可进入可追溯的相对空间建图流程。" : sourceMode === "video" ? "当前连续视频会先完成清晰度、反光、运动和连续匹配检查；通过后仅生成非计量相对空间地图，不提供毫米测量、病灶体积或诊断结论。" : sourceMode === "report" && competitionImageUrl ? "当前报告通过不可变病例标识关联到同一病例的专家标注图像与相对曲面场景。三维来自配套影像而不是报告文字推测，不提供毫米测量、病灶深度或手术定位。" : "报告、OCR 和历史文字资料可提供解剖部位文字定位，但不能单独生成三维结构。"}</p></div>{sourceMode === "image" || (sourceMode === "report" && competitionImageUrl) ? <Button size="compact" variant="quiet" disabled={!visualImage} onClick={() => setImageSpatialOpen(true)}>查看内腔示意</Button> : sourceMode === "video" ? <Button size="compact" variant="quiet" onClick={() => setReconstructionOpen(true)}>查看质量状态</Button> : <span className="shrink-0 rounded-workstation border border-line px-2 py-1 text-[11px] text-subtle">需配套影像</span>}</div>
      </section>
      {competitionReportSummary}
      {localCase?.reconstruction_records.length ? <section className="mb-3 rounded-workstation border border-ai/30 bg-ai/5 p-3" aria-label="报告空间记录选择">
        <div className="flex items-start justify-between gap-3"><div className="min-w-0"><p className="text-sm font-semibold text-ink">报告空间记录</p><p className="mt-1 text-xs leading-5 text-muted">空间记录不会自动写入报告。仅在医生确认它与当前图像 AI、OCR 和复核结论属于同一次检查后，才会附上来源与质量说明。</p></div><span className="shrink-0 rounded-workstation border border-review/30 px-2 py-1 text-[11px] text-review">需医生确认</span></div>
        <label className="mt-3 block text-xs font-medium text-ink">选择已归档的相对空间记录<select className="mt-2 h-9 w-full rounded-workstation border border-line bg-panel px-2 text-xs text-ink outline-none focus:border-ai" value={reportReconstructionId} onChange={(event) => { setReportReconstructionId(event.target.value); setReportReconstructionConfirmed(false); }}><option value="">本报告不附加空间记录</option>{localCase.reconstruction_records.map((record) => <option key={record.reconstruction_id} value={record.reconstruction_id}>{record.quality_state === "relative_map_candidate" ? "相对建图候选" : "仅相对空间"} · {record.quality_score.toFixed(1)} 分 · {new Date(record.created_at).toLocaleString()}</option>)}</select></label>
        {reportReconstructionRecord ? <><div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2 border-t border-line/80 pt-3 text-xs"><div><span className="block text-subtle">质量门</span><span className="mt-0.5 block text-ink">{reportReconstructionRecord.quality_score.toFixed(1)} / 100</span></div><div><span className="block text-subtle">设备标定</span><span className="mt-0.5 block text-ink">{reportReconstructionRecord.calibration_used ? "已使用" : "未使用"}</span></div><div><span className="block text-subtle">视频窗口</span><span className="mt-0.5 block text-ink">{(reportReconstructionRecord.source_window_start_ms / 1000).toFixed(1)}–{(reportReconstructionRecord.source_window_end_ms / 1000).toFixed(1)} 秒</span></div><div><span className="block text-subtle">有效帧 / 匹配</span><span className="mt-0.5 block text-ink">{reportReconstructionRecord.valid_frames}/{reportReconstructionRecord.checked_frames} 帧 · {reportReconstructionRecord.accepted_pairs} 对</span></div></div><p className="mt-3 truncate border-t border-line/80 pt-3 font-mono text-[10px] text-subtle" title={reportReconstructionRecord.video_source_hash}>视频来源 SHA-256：{reportReconstructionRecord.video_source_hash}</p><Button className="mt-3 w-full" size="compact" variant="quiet" disabled={sourceMode !== "video" || !videoInspection} onClick={() => void restoreArchivedReconstruction(reportReconstructionRecord.reconstruction_id)}>恢复已授权视频的空间记录</Button><label className="mt-3 flex items-start gap-2 rounded-workstation border border-review/30 bg-review/5 p-2.5 text-xs leading-5 text-review"><input className="mt-0.5" type="checkbox" checked={reportReconstructionConfirmed} onChange={(event) => setReportReconstructionConfirmed(event.target.checked)} /><span>我确认这条空间记录与当前报告属于同一次检查。它仅为非计量相对点云，不能用于毫米测量、病灶体积或手术定位。</span></label></> : null}
      </section> : null}
      {isTemporaryImageAnalysis ? <EmptyState title="临时分析不生成病例报告" detail="这张图片已在其他病例中归档。为避免跨患者写入，本次只能查看 AI 标注和复核建议；请打开原病例或导入新的影像后再生成正式复核报告。" /> : <ReportPreview html={generatedReport?.preview_html || draftReportHtml} status={generatedReport?.report_status || "draft"} generatedAt={generatedReport?.generated_at || (draftReportHtml ? "自动整理，待医生复核" : undefined)} onOpen={() => setReportWorkspaceOpen(true)} />}
      <ReportEditor
        canGenerate={reportCanGenerate}
        decision={localReviewForm.decision}
        decisionReady={localReviewForm.decision !== "pending"}
        structuredReviewComplete={structuredReviewComplete}
        serviceReady={serviceState === "ready"}
        analysisBusy={caseAnalysisBusy}
        generating={reportGenerating}
        saving={reviewSaving}
        signing={reviewSigning}
        format={reportFormat}
        hasReport={!isTemporaryImageAnalysis && Boolean(generatedReport)}
        hasDraft={!isTemporaryImageAnalysis && Boolean(draftReportHtml)}
        reports={isTemporaryImageAnalysis ? [] : localCase?.reports || []}
        historicalReportLoadingId={historicalReportLoadingId}
        hasImageAiRun={Boolean(localAiRunId)}
        hasOcrDocument={Boolean(localOcrDocumentId)}
        fusionConfirmed={currentFusionConfirmed}
        fusionSummary={currentFusionConfirmed ? fusionConfirmation?.fusion_summary : undefined}
        fusionConfirming={fusionConfirming}
        reviewStatus={displayedReviewStatus}
        reviewRevision={reviewFormBinding?.revision}
        reviewSaved={reviewSaved}
        reviewSynchronized={reviewSourceMatchesCurrent}
        hasReviewSource={Boolean(reviewFormBinding || localCase?.review)}
        reviewedBy={localReviewForm.reviewedBy}
        conclusion={localReviewForm.conclusion}
        evidence={localReviewForm.note}
        doctorResult={localReviewForm.doctorResult}
        recommendations={localReviewForm.recommendations}
        dispositionAdvice={localReviewForm.dispositionAdvice}
        structuredLesions={localReviewForm.structuredLesions}
        aiAssistEnabled={cloudAiServiceConfigured}
        aiAssistReady={cloudAiAssistReady}
        aiAssistBusy={cloudAiAssistBusy}
        aiAssistRestoring={cloudAiDraftRestoring}
        aiAssistProgress={cloudAiAssistProgress}
        aiAssistDraft={reportCloudAiDraft ? cloudAiDraftForPresentation(reportCloudAiDraft.content) : ""}
        aiAssistSource={reportCloudAiDraft ? `${reportCloudAiDraft.provider} · ${reportCloudAiDraft.model}` : undefined}
        aiAssistRequestId={reportCloudAiDraft?.requestId || reportCloudAiDraft?.auditDraftId}
        aiAssistAdopted={Boolean(adoptedCloudAiAssistDraft)}
        aiAssistMessage={cloudAiAssistMessage}
        aiAssistError={cloudAiAssistError}
        aiAssistWarnings={reportCloudAiDraft?.validationWarnings || []}
        aiAssistContextChanged={Boolean(reportCloudAiDraft?.contextChanged)}
        onDecision={(decision) => markReviewDirty("decision", decision as ReviewDecision)}
        onReviewedBy={(reviewedBy) => markReviewDirty("reviewedBy", reviewedBy)}
        onConclusion={(conclusion) => markReviewDirty("conclusion", conclusion)}
        onEvidence={(note) => markReviewDirty("note", note)}
        onDoctorResult={(doctorResult) => markReviewDirty("doctorResult", doctorResult)}
        onRecommendations={(recommendations) => markReviewDirty("recommendations", recommendations)}
        onDispositionAdvice={(dispositionAdvice) => markReviewDirty("dispositionAdvice", dispositionAdvice)}
        onStructuredLesions={(structuredLesions) => markReviewDirty("structuredLesions", structuredLesions)}
        onAiAssist={prepareCloudAiAssist}
        onApplyAiDraft={applyCloudAiDraftToReview}
        onRejectAiDraft={() => void rejectCloudAiDraft()}
        onSaveReview={() => void saveLocalReview()}
        onSignReview={() => { if (reviewCanSign) setReviewSignOpen(true); }}
        onConfirmFusion={() => void confirmCurrentFusion()}
        onOpenHistoricalReport={(report) => void openHistoricalReport(report)}
        onFormat={(value) => { reportGenerationSequence.current += 1; fusionConfirmationSequence.current += 1; historicalReportSequence.current += 1; setReportGenerating(false); setFusionConfirming(false); setHistoricalReportLoadingId(null); setReportFormat(value); setGeneratedReport(null); }}
        onGenerate={() => void generateLocalReport()}
        onDownload={() => void downloadGeneratedReport()}
        onDownloadDraft={downloadReviewDraft}
        onOpenReview={() => setTab("doctor")}
      />
    </>}
        </AnalysisPanel>}
      </ResizablePanel>
    </section>
    <VideoTimeline frame={frame} image={visualImage} playing={playing} onFrame={setFrame} onPlaying={sourceMode === "video" ? toggleVideoPlayback : () => setPlaying((value) => !value)} sourceMode={sourceMode} hasSource={!desktopRuntime || Boolean(localPreview?.assetUrl)} presentationMode={presentationMode} video={videoInspection} videoState={videoState} videoMessage={videoMessage} videoAnalysis={videoAnalysis.result} videoAnalysisState={videoAnalysis.state} videoAnalysisProgress={videoAnalysis.progress} positionMs={videoPositionMs} playbackRate={videoPlaybackRate} selectedKeyframeId={selectedVideoKeyframeId} onVideoSeek={seekVideo} onVideoPlaybackRate={setVideoPlaybackRate} onVideoKeyframeSelect={(keyframeId) => { setSelectedVideoKeyframeId(keyframeId); setSelectedVideoSegmentId(null); setTab("doctor"); }} onVideoSegmentSelect={(segmentId) => { const segment = videoAnalysis.result?.segments.find((item) => item.segment_id === segmentId); if (segment) { setSelectedVideoSegmentId(segmentId); setSelectedVideoKeyframeId(null); setVideoReviewForm((value) => ({ ...value, label: segment.label === "疑似息肉区域" ? "suspected_polyp" : "residue_or_occlusion" })); seekVideo(segment.representative_timestamp_ms); setTab("doctor"); } }} />
    <ReportWorkspace
      open={reportWorkspaceOpen}
      html={generatedReport?.preview_html || draftReportHtml || ""}
      examId={displayedExamId}
      status={generatedReport?.report_status || "draft"}
      generatedAt={generatedReport?.generated_at || (draftReportHtml ? "自动整理，待医生复核" : undefined)}
      downloadLabel={generatedReport ? "保存并打开报告" : "下载待复核草稿"}
      onDownload={generatedReport ? () => void downloadGeneratedReport() : downloadReviewDraft}
      onClose={() => setReportWorkspaceOpen(false)}
    />
    {toast && <Toast message={toast} onDismiss={() => setToast("")} />}
    <CaseBindingDialog open={caseDialogOpen} standalone={standaloneCaseCreation} saving={caseSaving} serviceReady={serviceState === "ready"} pendingAction={pendingCaseAction} form={caseForm} onChange={(change) => setCaseForm((value) => ({ ...value, ...change }))} onCancel={() => { setPendingCaseAction(null); setStandaloneCaseCreation(false); setCaseDialogOpen(false); }} onConfirm={() => void createLocalCase()} />
    <ImportCenterDialog open={importCenterOpen} imageActionLabel={localCase ? "导入图片到当前病例" : "导入内镜图片"} videoActionLabel={sourceMode === "history" && Boolean(localCase && (localCase.video_keyframe_reviews.length || localCase.reconstruction_records.length)) ? "重新授权检查视频" : localCase ? "导入视频到当前病例" : "导入检查视频"} reportActionLabel={localCase ? "导入报告到当前病例" : "识别检查报告"} caseBindingLabel={localCase?.exam_id} onSingleImage={() => importLocalImage(false)} onRestoreImage={sourceMode === "history" && localCase?.ai_analysis ? reauthorizeHistoricalImage : undefined} onBatchImages={() => { setBatchAnalysisMode("analysis"); setBatchAnalysisOpen(true); return batchAnalysisItems.length ? undefined : chooseBatchImages(); }} onLearningImages={() => { setBatchAnalysisMode("learning"); setBatchAnalysisOpen(true); return batchAnalysisItems.length ? undefined : chooseBatchImages(); }} onVideo={() => sourceMode === "history" && localCase && (localCase.video_keyframe_reviews.length || localCase.reconstruction_records.length) ? reauthorizeHistoricalVideo() : importLocalVideo()} onReport={importLocalReport} onClose={() => setImportCenterOpen(false)} />
    <ProductGuideDialog open={guideOpen} onClose={() => setGuideOpen(false)} onOpenSettings={() => { setGuideOpen(false); setSettingsOpen(true); }} />
    <MedicalAssistantChatDialog
      open={medicalAssistantOpen}
      configured={cloudAiServiceConfigured}
      providerLabel={cloudAiProviderOptions.find((option) => option.id === cloudAiProvider)?.label || "智能服务"}
      model={cloudAiModel}
      caseScopeId={localCase?.exam_id || null}
      caseScopeLabel={localCase ? `${localCase.exam_type || "消化内镜检查"}病例（脱敏）` : "通用医学问答"}
      deidentifiedCaseContext={localCase && localAiRunId ? buildCurrentMedicalAssistantContext(localReviewForm) : ""}
      onSend={(messages: MedicalAssistantChatMessage[], requestId: string): Promise<MedicalAssistantChatResult> => chatWithMedicalAssistant({
        provider: cloudAiProvider,
        apiKey: cloudAiApiKey,
        model: cloudAiModel,
        endpoint: cloudAiEndpoint || undefined,
        messages,
        requestId,
      })}
      onCancel={cancelMedicalAssistantChat}
      onReadLocalDocument={readLocalDocumentForAssistant}
      onAppendToReport={appendMedicalAssistantToReport}
      onOpenSettings={() => { setMedicalAssistantOpen(false); setSettingsOpen(true); }}
      onClose={() => setMedicalAssistantOpen(false)}
    />
    <SettingsDialog open={settingsOpen} provider={cloudAiProvider} apiKey={cloudAiApiKey} model={cloudAiModel} endpoint={cloudAiEndpoint} connectionState={cloudAiConnectionState} connectionMessage={cloudAiConnectionMessage} credentialStored={cloudAiCredentialStored} credentialBusy={cloudAiCredentialBusy} onProvider={(value) => { const next = cloudAiProviderOptions.find((item) => item.id === value); cloudAiConnectionSequence.current += 1; cloudAiCredentialSequence.current += 1; setCloudAiProvider(value); setCloudAiApiKey(""); setCloudAiCredentialStored(false); setCloudAiModel(next?.models[0] || ""); setCloudAiEndpoint(""); setCloudAiConnectionState("idle"); setCloudAiConnectionMessage("服务商已更改，正在检查已保存的凭据。"); }} onApiKey={(value) => { cloudAiConnectionSequence.current += 1; setCloudAiApiKey(value); setCloudAiConnectionState("idle"); setCloudAiConnectionMessage("API Key 已更改，请重新测试连接。"); }} onModel={(value) => { cloudAiConnectionSequence.current += 1; setCloudAiModel(value); setCloudAiConnectionState("idle"); setCloudAiConnectionMessage("模型已更改，请重新测试连接。"); }} onEndpoint={(value) => { cloudAiConnectionSequence.current += 1; setCloudAiEndpoint(value); setCloudAiConnectionState("idle"); setCloudAiConnectionMessage("服务地址已更改，请重新测试连接。"); }} onSaveCredential={() => void saveCurrentCloudAiCredential()} onDeleteCredential={() => void deleteCurrentCloudAiCredential()} onTest={() => void testCloudAi()} onClose={() => setSettingsOpen(false)} />
    <BatchAnalysisDialog open={batchAnalysisOpen} mode={batchAnalysisMode} items={batchAnalysisItems} running={batchAnalysisRunning} serviceReady={serviceState === "ready"} workspaceBusy={caseAnalysisBusy} onChoose={() => void chooseBatchImages()} onStart={() => void runBatchAnalysis()} onCancel={() => void cancelBatchAnalysis()} onOpenResult={(item) => void openBatchAnalysisResult(item)} onClose={() => setBatchAnalysisOpen(false)} />
    <FinishCaseDialog open={finishCaseOpen} caseId={localCase?.exam_id || "未选择病例"} ready={finishCaseReady} blockers={finishCaseBlockers} onContinue={continueCurrentCaseReview} onFinish={confirmFinishCurrentCase} onCancel={() => setFinishCaseOpen(false)} />
    <ConfirmDialog open={Boolean(pendingArchiveCaseId)} title="归档并隐藏病例" detail="归档后病例将从“当前工作”隐藏，但 SQLite 记录、原始资料、AI 结果、医生复核和报告仍保存在本机。之后可在“本地历史”中右键恢复。" confirmLabel={caseArchiveBusy ? "正在归档" : "归档并隐藏"} onCancel={() => { if (!caseArchiveBusy) setPendingArchiveCaseId(null); }} onConfirm={() => void confirmArchiveCase()} />
    <ConfirmDialog open={Boolean(pendingWorkspaceAction)} title="存在未保存的医生复核修改" detail={pendingWorkspaceAction?.kind === "case" ? "切换病例将放弃当前屏幕中尚未保存的医生复核文字。已保存的历史版本不会被删除。" : pendingWorkspaceAction?.kind === "new-case" ? "新建病例将离开当前工作区并放弃尚未保存的复核文字。已保存版本不会被删除。" : "继续导入资料将放弃当前屏幕中尚未保存的医生复核文字。已保存的历史版本不会被删除。"} confirmLabel="放弃修改并继续" onCancel={() => setPendingWorkspaceAction(null)} onConfirm={discardReviewChangesAndContinue} />
    <ConfirmDialog open={reviewSignOpen} title="确认医生复核" detail="确认后将新增不可覆盖的本地医生复核版本。该操作不等同于医院身份服务电子签名；如文字仍需修改，请先返回编辑并保存草稿。" confirmLabel="确认并锁定本版" onCancel={() => setReviewSignOpen(false)} onConfirm={() => void signLocalReview()} />
    {reconstructionOpen ? <Suspense fallback={<div className="dialog-backdrop fixed inset-0 z-40 flex items-center justify-center p-4"><LoadingState title="正在载入空间地图查看器" detail="仅在打开连续视频的相对空间地图时加载本地渲染组件。" /></div>}><ReconstructionDialog open videoReady={sourceMode === "video" && videoState === "ready" && Boolean(videoInspection)} video={videoInspection} capabilityMessage={reconstructionMessage} quality={videoInspection?.reconstruction_quality || null} calibration={videoInspection?.calibration || null} calibrationProfiles={calibrationProfiles} selectedCalibrationProfileId={selectedCalibrationProfileId} result={reconstructionResult} running={reconstructionTask.running} cancelRequested={reconstructionCancelRequested} progress={reconstructionTask.progress} message={reconstructionTask.message} onStart={() => void startVideoReconstruction()} onCancel={() => void cancelLocalTask()} onOpenCalibration={() => setCalibrationWizardOpen(true)} onSelectCalibration={(profileId) => { setSelectedCalibrationProfileId(profileId); setReconstructionResult(null); }} onReinspectVideo={() => void reinspectCurrentVideoWithCalibration()} onSeekSourceFrame={(milliseconds) => { seekVideo(milliseconds); setReconstructionOpen(false); setTab("doctor"); notify(`已回到原始视频 ${Math.round(milliseconds / 1000)} 秒处，请结合影像复核。`); }} onClose={() => setReconstructionOpen(false)} /></Suspense> : null}
    {imageSpatialOpen && visualImage ? <Suspense fallback={<div className="dialog-backdrop fixed inset-0 z-40 flex items-center justify-center p-4"><LoadingState title="正在载入单图内腔示意" detail="首次打开时加载本地三维渲染组件，不会上传当前影像。" /></div>}><ImageDepthPreviewDialog open image={visualImage} sourcePath={sourceMode === "report" ? undefined : localPreview?.sourcePath || temporaryImageSourcePath || undefined} imageLabel={`${competitionPrefill?.casePackage.title || localPreview?.label || displayedPatient} ${competitionPrefill?.casePackage.media.flatMap((media) => media.uuids)[0] || ""}`} findings={visualFindings} onClose={() => setImageSpatialOpen(false)} /></Suspense> : null}
    <CalibrationWizard open={calibrationWizardOpen} imageCount={calibrationImagePaths.length} form={calibrationForm} running={calibrationTask.running} progress={calibrationTask.progress} message={calibrationTask.message} result={calibrationResult} onForm={(change) => { setCalibrationForm((form) => ({ ...form, ...change })); setCalibrationResult(null); }} onPick={() => void chooseCalibrationImages()} onStart={() => void startCheckerboardCalibration()} onClose={() => setCalibrationWizardOpen(false)} />
  </WorkstationShell>;
}

function VideoAnalysisPanel({ analysis, inspection, message, onCancel, onOpenSpatial, onSelectSegment }: {
  analysis: VideoAnalysisView;
  inspection: VideoInspection | null;
  message: string;
  onCancel: () => void;
  onOpenSpatial: () => void;
  onSelectSegment: (timestampMs: number, segmentId: string) => void;
}) {
  const running = analysis.state === "preparing" || analysis.state === "running";
  const result = analysis.result;
  const duration = result?.duration_ms || inspection?.duration_ms || 0;
  const coverage = duration > 0 ? Math.min(100, Math.round((result?.analyzed_until_ms || 0) / duration * 100)) : 0;
  const statusLabel = analysis.state === "completed"
    ? "识别完成"
    : analysis.state === "cancelled"
      ? "分析未完整完成"
      : analysis.state === "failed"
        ? "识别暂不可用"
        : running
          ? "正在识别后续画面"
          : "等待启动";

  return <section className="rounded-workstation border border-line bg-panel p-3" aria-label="视频AI随播识别">
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0"><p className="text-sm font-semibold text-ink">视频三模型随播识别</p><p className="mt-1 text-xs leading-5 text-muted">{analysis.message || message || "导入视频后将自动开始后台分析，播放无需等待。"}</p></div>
      <span className={`shrink-0 rounded-workstation border px-2 py-1 text-[11px] ${analysis.state === "failed" ? "border-critical/35 text-critical" : analysis.state === "completed" ? "border-success/35 text-success" : "border-ai/35 text-ai"}`}>{statusLabel}</span>
    </div>
    <div className="mt-3 h-1.5 overflow-hidden rounded-sm bg-canvas"><div className="h-full bg-ai transition-[width] duration-150" style={{ width: `${Math.max(0, Math.min(100, analysis.progress))}%` }} /></div>
    <div className="mt-3 grid grid-cols-3 gap-2 text-xs">
      <div className="rounded-workstation border border-line bg-panel-muted p-2"><span className="block text-subtle">分析帧</span><strong className="mt-1 block text-ink">{result?.sampled_frame_count || 0} / {result?.total_sample_frames || "—"}</strong></div>
      <div className="rounded-workstation border border-line bg-panel-muted p-2"><span className="block text-subtle">覆盖时长</span><strong className="mt-1 block text-ink">{coverage}%</strong></div>
      <div className="rounded-workstation border border-line bg-panel-muted p-2"><span className="block text-subtle">疑似片段</span><strong className="mt-1 block text-ink">{result?.segments.length || 0}</strong></div>
    </div>
    {result?.segments.length ? <div className="mt-3 space-y-2">
      <p className="text-xs font-medium text-ink">待医生复核时间片</p>
      {result.segments.map((segment) => <button key={segment.segment_id} type="button" className="flex w-full items-center justify-between gap-3 rounded-workstation border border-line bg-panel-muted px-3 py-2 text-left transition-colors duration-150 hover:border-ai/45 hover:bg-panel-float" onClick={() => onSelectSegment(segment.representative_timestamp_ms, segment.segment_id)}>
        <span className="min-w-0"><span className="block truncate text-xs font-medium text-ink">{segment.label}</span><span className="mt-0.5 block text-[11px] text-muted">{formatVideoTimestamp(segment.start_ms)}–{formatVideoTimestamp(segment.end_ms)} · {segment.frame_count} 帧证据</span></span>
        <span className={`shrink-0 text-xs font-semibold ${segment.risk_level === "high" ? "text-critical" : segment.risk_level === "review" ? "text-review" : "text-ai"}`}>{Math.round(segment.confidence * 100)}%</span>
      </button>)}
    </div> : <p className="mt-3 rounded-workstation border border-line bg-panel-muted px-3 py-2 text-xs leading-5 text-muted">{running ? "AI 正在分析后续画面；尚未到达的时间点不会显示过期框。" : analysis.state === "completed" ? "未发现达到当前模型阈值的疑似片段，仍建议医生通览原视频复核。" : "等待视频分析结果。"}</p>}
    {analysis.error ? <p className="mt-3 rounded-workstation border border-critical/30 bg-critical/5 px-3 py-2 text-xs leading-5 text-critical">{analysis.error}</p> : null}
    <div className="mt-3 grid grid-cols-2 gap-2">
      <Button size="compact" variant="quiet" disabled={!inspection} onClick={onOpenSpatial}>打开相对空间地图</Button>
      <Button size="compact" variant="ghost" disabled={!running} onClick={onCancel}>停止后续分析</Button>
    </div>
    <p className="mt-3 text-[10px] leading-4 text-subtle">AI结果仅供医生复核参考，不作为独立诊断结论。</p>
  </section>;
}

function formatVideoTimestamp(milliseconds: number): string {
  const totalSeconds = Math.max(0, Math.floor(milliseconds / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

function isImageAnalysis(value: unknown): value is ImageAnalysis {
  return typeof value === "object" && value !== null && Array.isArray((value as ImageAnalysis).findings) && typeof (value as ImageAnalysis).status === "string";
}

function isOcrAnalysis(value: unknown): value is OcrAnalysis {
  return typeof value === "object" && value !== null && typeof (value as OcrAnalysis).raw_text === "string" && typeof (value as OcrAnalysis).structured === "object";
}

function isVideoAnalysis(value: unknown): value is VideoAnalysis {
  return typeof value === "object" && value !== null
    && typeof (value as VideoAnalysis).exam_id === "string"
    && typeof (value as VideoAnalysis).video_session_id === "string"
    && typeof (value as VideoAnalysis).source_fingerprint === "string"
    && Array.isArray((value as VideoAnalysis).frames)
    && Array.isArray((value as VideoAnalysis).segments);
}

function isCheckerboardCalibrationResult(value: unknown): value is CheckerboardCalibrationResult {
  return typeof value === "object" && value !== null
    && typeof (value as CheckerboardCalibrationResult).input_count === "number"
    && typeof (value as CheckerboardCalibrationResult).accepted_count === "number"
    && typeof (value as CheckerboardCalibrationResult).rms_reprojection_error_px === "number"
    && typeof (value as CheckerboardCalibrationResult).profile?.profile_id === "string";
}

function isReconstructionResult(value: unknown): value is ReconstructionResult {
  return typeof value === "object" && value !== null
    && (value as ReconstructionResult).state === "completed"
    && Array.isArray((value as ReconstructionResult).points)
    && typeof (value as ReconstructionResult).point_count === "number";
}

function decodeBase64(value: string): Uint8Array {
  const binary = window.atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const digest = await window.crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
}

function downloadBytes(bytes: Uint8Array, mimeType: string, fileName: string): void {
  const url = URL.createObjectURL(new Blob([bytes], { type: mimeType }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = fileName;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function suggestedExamId(): string {
  const date = new Date().toISOString().slice(0, 10).replaceAll("-", "");
  const suffix = typeof crypto?.randomUUID === "function" ? crypto.randomUUID().slice(0, 6).toUpperCase() : Math.random().toString(36).slice(2, 8).toUpperCase();
  return `LOCAL-${date}-${suffix}`;
}

function CaseBindingDialog({ open, standalone = false, saving, serviceReady, pendingAction, form, onChange, onCancel, onConfirm }: { open: boolean; standalone?: boolean; saving: boolean; serviceReady: boolean; pendingAction: PendingCaseAction; form: { examId: string; patientId: string; examType: string }; onChange: (change: Partial<{ examId: string; patientId: string; examType: string }>) => void; onCancel: () => void; onConfirm: () => void }) {
  if (!open) return null;
  const continuation = standalone ? "先建立空病例，完成后点击左下角“导入资料”添加图片、报告或视频。" : pendingAction === "image" ? "建立后将自动继续当前图像分析，不需要再次点击。" : pendingAction === "ocr" ? "建立后将自动继续当前报告 OCR，不需要再次点击。" : pendingAction === "ocr-reanalyze" ? "建立后将直接分析当前人工修订文字，不要求此前 OCR 成功。" : "建立后，当前导入资料将绑定到该病例。";
  return <div className="dialog-backdrop fixed inset-0 z-40 flex items-center justify-center p-4"><section role="dialog" aria-modal="true" aria-labelledby="case-dialog-title" className="w-full max-w-md rounded-workstation border border-line-strong bg-panel p-5"><h2 id="case-dialog-title" className="text-base font-semibold">建立本地病例</h2><p className="mt-2 text-sm leading-6 text-muted">仅用于本机 SQLite 归档。请填写最少必要信息；AI 不会从图片或文件名推测患者身份。</p><p className="mt-3 rounded-workstation border border-ai/30 bg-ai/5 px-3 py-2 text-xs leading-5 text-ai">{continuation}</p>{!serviceReady ? <p className="mt-3 rounded-workstation border border-review/35 bg-review/5 px-3 py-2 text-xs text-review">本地服务未连接，暂时不能建立或写入病例。</p> : null}<label className="mt-4 block text-xs text-muted">检查编号<input autoFocus value={form.examId} disabled={!serviceReady || saving} onChange={(event) => onChange({ examId: event.target.value })} className="mt-1 h-10 w-full rounded-workstation border border-line bg-panel-float px-3 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50" /></label><label className="mt-3 block text-xs text-muted">患者标识<input value={form.patientId} disabled={!serviceReady || saving} onChange={(event) => onChange({ patientId: event.target.value })} placeholder="例如：门诊号或脱敏标识" className="mt-1 h-10 w-full rounded-workstation border border-line bg-panel-float px-3 text-sm text-ink outline-none placeholder:text-subtle disabled:cursor-not-allowed disabled:opacity-50" /></label><label className="mt-3 block text-xs text-muted">检查类型<input value={form.examType} disabled={!serviceReady || saving} onChange={(event) => onChange({ examType: event.target.value })} className="mt-1 h-10 w-full rounded-workstation border border-line bg-panel-float px-3 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50" /></label><div className="mt-5 flex justify-end gap-2"><Button variant="ghost" disabled={saving} onClick={onCancel}>取消</Button><Button disabled={!serviceReady || saving} onClick={onConfirm}>{saving ? "正在建立" : pendingAction ? "建立并继续" : "建立病例"}</Button></div></section></div>;
}

export default App;
