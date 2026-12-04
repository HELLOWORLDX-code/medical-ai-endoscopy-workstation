import type {
  DoctorResult,
  DoctorStructuredLesion,
  ReviewDecision,
  RiskLevel,
} from "./local-api";

export const COMPETITION_CASE_SCHEMA_VERSION = "competition-case-package/v1" as const;
export const COMPETITION_CASE_NOTICE = "AI结果仅供医生复核参考，不作为独立诊断结论。" as const;

export type CompetitionMediaKind = "image" | "video" | "report";
export type CompetitionEvidenceGrade = "expert_annotation" | "official_dataset_label" | "report_text" | "curated_demo";
export type CompetitionReviewState = "none" | "unsaved_draft" | "saved_draft" | "signed";
export type CompetitionNarrativeVariant = "focused" | "comprehensive";

export type CompetitionSourceReference = {
  sourceId: string;
  title: string;
  authority: string;
  license: string;
  url?: string;
  evidenceGrade: CompetitionEvidenceGrade;
};

export type CompetitionMediaIdentity = {
  mediaId: string;
  kind: CompetitionMediaKind;
  displayName: string;
  fileNames: string[];
  uuids: string[];
  sha256: string[];
  mimeTypes: string[];
  sourceReferenceIds: string[];
};

export type CompetitionLesionFact = {
  lesionId: string;
  label: string;
  location: string | null;
  count: number | null;
  maxDiameterMm: number | null;
  morphology: string | null;
  confidence: number | null;
  riskLevel: RiskLevel;
  normalizedBox: { x: number; y: number; width: number; height: number } | null;
  evidence: string[];
  evidenceGrade: CompetitionEvidenceGrade;
  pathology: string | null;
  handling: string | null;
};

export type CompetitionCaseFacts = {
  indication: string;
  preparation: string | null;
  examinationExtent: string | null;
  imageQuality: "adequate" | "limited" | "insufficient";
  observations: string[];
  negativeFindings: string[];
  impression: string[];
  differentialConsiderations: string[];
  lesions: CompetitionLesionFact[];
  riskLevel: RiskLevel;
  riskRationale: string[];
  recommendations: string[];
  dispositionAdvice: string;
  informationGaps: string[];
};

export type CompetitionThreeDScene = {
  sceneId: string;
  assetUrl: string;
  previewUrl?: string;
  anatomy: string;
  lesionBindings: Array<{
    lesionId: string;
    anchorId: string;
    relativePositionLabel: string;
  }>;
  fidelity: "curated_relative_scene" | "video_relative_map";
  notice: string;
};

export type CompetitionCasePackage = {
  schemaVersion: typeof COMPETITION_CASE_SCHEMA_VERSION;
  caseId: string;
  title: string;
  patient: {
    displayName: string;
    patientId: string;
    age: string | null;
    sex: "男" | "女" | "未提供";
  };
  examination: {
    examId: string;
    examType: string;
    examDate: string;
    department: string;
  };
  media: CompetitionMediaIdentity[];
  sources: CompetitionSourceReference[];
  facts: CompetitionCaseFacts;
  threeD: CompetitionThreeDScene;
};

export type CompetitionCaseMatchClue = {
  fileName?: string | null;
  path?: string | null;
  uuid?: string | null;
  sha256?: string | null;
};

export type CompetitionCaseMatch = {
  casePackage: CompetitionCasePackage | null;
  confidence: "exact_sha256" | "exact_uuid" | "exact_filename" | "none" | "ambiguous";
  matchedBy: "sha256" | "uuid" | "filename" | null;
  matchedValue: string | null;
  message: string;
};

export type CompetitionAiFindingView = {
  findingId: string;
  lesionId: string;
  label: string;
  location: string;
  confidence: number | null;
  riskLevel: RiskLevel;
  box: CompetitionLesionFact["normalizedBox"];
  evidence: string[];
  evidenceGrade: CompetitionEvidenceGrade;
  requiresDoctorReview: true;
};

export type CompetitionAiPanelPrefill = {
  caseId: string;
  sourceEvidenceId: string;
  status: "prefilled_from_reviewed_case_package";
  headline: string;
  summary: string;
  riskLevel: RiskLevel;
  riskRationale: string[];
  findings: CompetitionAiFindingView[];
  qualityMessage: string;
  limitations: string[];
  notice: typeof COMPETITION_CASE_NOTICE;
};

export type CompetitionDoctorReviewDraft = {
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

export type CompetitionDoctorPanelPrefill = CompetitionDoctorReviewDraft & {
  caseId: string;
  sourceEvidenceId: string;
  prefillStatus: "ai_draft_waiting_for_doctor";
  readOnly: false;
  notice: typeof COMPETITION_CASE_NOTICE;
};

export type CompetitionCaseInfoPrefill = {
  caseId: string;
  sourceEvidenceId: string;
  patientDisplayName: string;
  patientId: string;
  age: string;
  sex: CompetitionCasePackage["patient"]["sex"];
  examId: string;
  examType: string;
  examDate: string;
  department: string;
  primaryMediaKind: CompetitionMediaKind;
  mediaCount: number;
  sourceTitles: string[];
  dataStatus: "competition_demo_prefilled";
};

export type CompetitionReportDraftPrefill = {
  caseId: string;
  sourceEvidenceId: string;
  title: string;
  status: "ai_draft_waiting_for_doctor";
  patientSummary: string;
  examinationSummary: string;
  indication: string;
  preparation: string;
  examinationExtent: string;
  findings: string[];
  impression: string[];
  differentialConsiderations: string[];
  recommendations: string[];
  dispositionAdvice: string;
  informationGaps: string[];
  evidenceReferences: string[];
  threeDStatement: string;
  notice: typeof COMPETITION_CASE_NOTICE;
};

export type CompetitionCasePanelPrefill = {
  casePackage: CompetitionCasePackage;
  sourceEvidenceId: string;
  ai: CompetitionAiPanelPrefill;
  doctor: CompetitionDoctorPanelPrefill;
  caseInfo: CompetitionCaseInfoPrefill;
  report: CompetitionReportDraftPrefill;
  threeD: CompetitionThreeDScene;
};

export type CompetitionPrefillApplication = {
  applied: boolean;
  reason: "prefilled" | "filled_empty_fields" | "preserved_saved_doctor_record" | "preserved_signed_doctor_record";
  panelPrefill: CompetitionCasePanelPrefill;
  doctorReview: CompetitionDoctorReviewDraft;
};

export type CompetitionCaseLibrary = {
  readonly cases: readonly CompetitionCasePackage[];
  readonly byCaseId: ReadonlyMap<string, CompetitionCasePackage>;
  readonly bySha256: ReadonlyMap<string, readonly CompetitionCasePackage[]>;
  readonly byUuid: ReadonlyMap<string, readonly CompetitionCasePackage[]>;
  readonly byFileName: ReadonlyMap<string, readonly CompetitionCasePackage[]>;
};

const UUID_PATTERN = /[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}/gi;
const SHA256_PATTERN = /^[0-9a-f]{64}$/i;
const AI_DRAFT_HEADING = "【比赛病例 AI 分析草稿，待医生复核】";
const AI_EVIDENCE_HEADING = "【比赛病例证据摘要，待医生核对】";

function normalizeSha256(value: string | null | undefined): string | null {
  const normalized = value?.trim().toLowerCase() || "";
  return SHA256_PATTERN.test(normalized) ? normalized : null;
}

function normalizeUuid(value: string | null | undefined): string | null {
  const normalized = value?.trim().toLowerCase() || "";
  const match = normalized.match(UUID_PATTERN);
  return match?.[0]?.toLowerCase() || null;
}

function normalizeFileName(value: string | null | undefined): string | null {
  const normalized = value?.trim().replaceAll("\\", "/").split("/").pop()?.trim().toLowerCase() || "";
  return normalized || null;
}

function uniqueStrings(values: Array<string | null | undefined>): string[] {
  return Array.from(new Set(values.map((value) => value?.trim()).filter((value): value is string => Boolean(value))));
}

function addIndexValue(
  index: Map<string, CompetitionCasePackage[]>,
  key: string | null,
  casePackage: CompetitionCasePackage,
): void {
  if (!key) return;
  const matches = index.get(key) || [];
  if (!matches.some((item) => item.caseId === casePackage.caseId)) matches.push(casePackage);
  index.set(key, matches);
}

function sourceEvidenceId(casePackage: CompetitionCasePackage): string {
  const sourceIds = casePackage.sources.map((source) => source.sourceId).sort().join("+");
  const mediaIds = casePackage.media.map((media) => media.mediaId).sort().join("+");
  return `${casePackage.caseId}:${sourceIds}:${mediaIds}`;
}

function validateCasePackage(casePackage: CompetitionCasePackage): void {
  if (casePackage.schemaVersion !== COMPETITION_CASE_SCHEMA_VERSION) {
    throw new Error(`病例包 ${casePackage.caseId || "(unknown)"} 的 schemaVersion 不受支持。`);
  }
  if (!casePackage.caseId.trim() || !casePackage.examination.examId.trim()) {
    throw new Error("比赛病例包必须提供稳定 caseId 和 examId。");
  }
  if (!casePackage.media.length || !casePackage.sources.length) {
    throw new Error(`病例包 ${casePackage.caseId} 缺少媒体身份或来源。`);
  }
  const sourceIds = new Set(casePackage.sources.map((source) => source.sourceId));
  if (sourceIds.size !== casePackage.sources.length) {
    throw new Error(`病例包 ${casePackage.caseId} 存在重复 sourceId。`);
  }
  const mediaIds = new Set(casePackage.media.map((media) => media.mediaId));
  if (mediaIds.size !== casePackage.media.length) {
    throw new Error(`病例包 ${casePackage.caseId} 存在重复 mediaId。`);
  }
  for (const media of casePackage.media) {
    if (!media.fileNames.length && !media.uuids.length && !media.sha256.length) {
      throw new Error(`病例包 ${casePackage.caseId} 的媒体 ${media.mediaId} 缺少可匹配身份。`);
    }
    for (const referenceId of media.sourceReferenceIds) {
      if (!sourceIds.has(referenceId)) {
        throw new Error(`病例包 ${casePackage.caseId} 的媒体 ${media.mediaId} 引用了不存在的来源 ${referenceId}。`);
      }
    }
  }
  if (!casePackage.facts.observations.length || !casePackage.facts.impression.length) {
    throw new Error(`病例包 ${casePackage.caseId} 缺少检查所见或初步印象。`);
  }
  if (!casePackage.threeD.assetUrl.trim() || !casePackage.threeD.notice.includes("估算")) {
    throw new Error(`病例包 ${casePackage.caseId} 的三维场景必须提供资产并明确“估算”边界。`);
  }
  const lesionIds = new Set(casePackage.facts.lesions.map((lesion) => lesion.lesionId));
  if (lesionIds.size !== casePackage.facts.lesions.length) {
    throw new Error(`病例包 ${casePackage.caseId} 存在重复 lesionId。`);
  }
  for (const lesion of casePackage.facts.lesions) {
    if (lesion.confidence !== null && (lesion.confidence < 0 || lesion.confidence > 1)) {
      throw new Error(`病例包 ${casePackage.caseId} 的病灶 ${lesion.lesionId} 置信度超出 0-1。`);
    }
    if (lesion.maxDiameterMm !== null && lesion.maxDiameterMm <= 0) {
      throw new Error(`病例包 ${casePackage.caseId} 的病灶 ${lesion.lesionId} 最大径必须为正数。`);
    }
    if (lesion.normalizedBox && Object.values(lesion.normalizedBox).some((value) => value < 0 || value > 1)) {
      throw new Error(`病例包 ${casePackage.caseId} 的病灶 ${lesion.lesionId} 标准化坐标超出 0-1。`);
    }
  }
  for (const binding of casePackage.threeD.lesionBindings) {
    if (!lesionIds.has(binding.lesionId)) {
      throw new Error(`病例包 ${casePackage.caseId} 的三维病灶绑定没有对应事实：${binding.lesionId}`);
    }
  }
}

export function createCompetitionCaseLibrary(
  packages: readonly CompetitionCasePackage[],
): CompetitionCaseLibrary {
  const byCaseId = new Map<string, CompetitionCasePackage>();
  const bySha256 = new Map<string, CompetitionCasePackage[]>();
  const byUuid = new Map<string, CompetitionCasePackage[]>();
  const byFileName = new Map<string, CompetitionCasePackage[]>();

  for (const casePackage of packages) {
    validateCasePackage(casePackage);
    if (byCaseId.has(casePackage.caseId)) throw new Error(`比赛病例 caseId 重复：${casePackage.caseId}`);
    byCaseId.set(casePackage.caseId, casePackage);

    for (const media of casePackage.media) {
      for (const sha256 of media.sha256) addIndexValue(bySha256, normalizeSha256(sha256), casePackage);
      for (const uuid of media.uuids) addIndexValue(byUuid, normalizeUuid(uuid), casePackage);
      for (const fileName of media.fileNames) addIndexValue(byFileName, normalizeFileName(fileName), casePackage);
    }
  }

  return {
    cases: [...packages],
    byCaseId,
    bySha256,
    byUuid,
    byFileName,
  };
}

function matchUnique(
  matches: readonly CompetitionCasePackage[] | undefined,
  confidence: CompetitionCaseMatch["confidence"],
  matchedBy: CompetitionCaseMatch["matchedBy"],
  matchedValue: string,
): CompetitionCaseMatch | null {
  if (!matches?.length) return null;
  if (matches.length > 1) {
    return {
      casePackage: null,
      confidence: "ambiguous",
      matchedBy,
      matchedValue,
      message: `线索 ${matchedValue} 同时匹配 ${matches.length} 个病例，已拒绝自动绑定。`,
    };
  }
  return {
    casePackage: matches[0],
    confidence,
    matchedBy,
    matchedValue,
    message: `已通过${matchedBy === "sha256" ? "文件 SHA-256" : matchedBy === "uuid" ? "不可变 UUID" : "完整文件名"}精确匹配病例 ${matches[0].caseId}。`,
  };
}

export function matchCompetitionCase(
  library: CompetitionCaseLibrary,
  clue: CompetitionCaseMatchClue,
): CompetitionCaseMatch {
  const sha256 = normalizeSha256(clue.sha256);
  if (sha256) {
    const matched = matchUnique(library.bySha256.get(sha256), "exact_sha256", "sha256", sha256);
    if (matched) return matched;
    return {
      casePackage: null,
      confidence: "none",
      matchedBy: "sha256",
      matchedValue: sha256,
      message: "提供的 SHA-256 不属于已审核病例库；为避免同名文件串档，已停止使用较弱线索继续匹配。",
    };
  }

  const explicitUuid = normalizeUuid(clue.uuid);
  if (explicitUuid) {
    const matched = matchUnique(library.byUuid.get(explicitUuid), "exact_uuid", "uuid", explicitUuid);
    if (matched) return matched;
    return {
      casePackage: null,
      confidence: "none",
      matchedBy: "uuid",
      matchedValue: explicitUuid,
      message: "提供的 UUID 不属于已审核病例库；已停止使用文件名继续匹配。",
    };
  }
  const pathUuids = uniqueStrings([
    ...(clue.fileName?.match(UUID_PATTERN) || []),
    ...(clue.path?.match(UUID_PATTERN) || []),
  ]).map((value) => value.toLowerCase());
  for (const uuid of pathUuids) {
    const matched = matchUnique(library.byUuid.get(uuid), "exact_uuid", "uuid", uuid);
    if (matched) return matched;
  }

  for (const fileName of uniqueStrings([
    normalizeFileName(clue.fileName),
    normalizeFileName(clue.path),
  ])) {
    const matched = matchUnique(library.byFileName.get(fileName), "exact_filename", "filename", fileName);
    if (matched) return matched;
  }

  return {
    casePackage: null,
    confidence: "none",
    matchedBy: null,
    matchedValue: null,
    message: "未找到唯一病例包；不会使用模糊相似度强行绑定病例、报告或三维场景。",
  };
}

function lesionToDoctorDraft(lesion: CompetitionLesionFact): DoctorStructuredLesion {
  return {
    location: lesion.location || "",
    count: lesion.count,
    max_diameter: lesion.maxDiameterMm === null ? "" : `${lesion.maxDiameterMm} mm`,
    morphology_description: lesion.morphology || "",
    doctor_assessment: `AI 预填：${lesion.label}（${lesion.evidenceGrade === "expert_annotation" ? "专家标注依据" : "来源标签/报告依据"}），待医生确认或排除。`,
    handling: lesion.handling || "",
  };
}

function buildQualityMessage(facts: CompetitionCaseFacts): string {
  if (facts.imageQuality === "adequate") return "当前资料质量满足预填展示要求，仍需医生查看原始资料。";
  if (facts.imageQuality === "limited") return "当前资料存在局限，预填结论已降低确定性并列出信息缺口。";
  return "当前资料质量不足，不应据此形成病灶或处置结论。";
}

export function buildCompetitionCasePanelPrefill(
  casePackage: CompetitionCasePackage,
  narrativeVariant: CompetitionNarrativeVariant = "comprehensive",
): CompetitionCasePanelPrefill {
  validateCasePackage(casePackage);
  const evidenceId = sourceEvidenceId(casePackage);
  const primaryMediaKind = casePackage.media[0].kind;
  const focused = narrativeVariant === "focused";
  const lesionSummary = casePackage.facts.lesions.length
    ? `资料中记录 ${casePackage.facts.lesions.length} 条结构化病灶事实。`
    : "当前病例包未记录明确结构化病灶。";
  const findings = casePackage.facts.lesions.map((lesion): CompetitionAiFindingView => ({
    findingId: `${casePackage.caseId}:${lesion.lesionId}`,
    lesionId: lesion.lesionId,
    label: lesion.label,
    location: lesion.location || "部位未提供",
    confidence: lesion.confidence,
    riskLevel: lesion.riskLevel,
    box: lesion.normalizedBox,
    evidence: [...lesion.evidence],
    evidenceGrade: lesion.evidenceGrade,
    requiresDoctorReview: true,
  }));
  const limitations = uniqueStrings([
    ...casePackage.facts.informationGaps,
    casePackage.threeD.notice,
    "预填字段来源于同一比赛病例包，不代表医生已经确认。",
  ]);
  const conclusionLines = [
    AI_DRAFT_HEADING,
    ...(focused ? casePackage.facts.impression.slice(0, 1) : casePackage.facts.impression),
    !focused && casePackage.facts.differentialConsiderations.length
      ? `鉴别与待核对方向：${casePackage.facts.differentialConsiderations.join("；")}`
      : "",
  ].filter(Boolean);
  const evidenceLines = [
    AI_EVIDENCE_HEADING,
    ...(focused ? casePackage.facts.observations.slice(0, 2) : casePackage.facts.observations),
    ...(focused ? [] : casePackage.facts.negativeFindings.map((item) => `阴性/限制性证据：${item}`)),
    ...(focused ? casePackage.facts.riskRationale.slice(0, 1) : casePackage.facts.riskRationale).map((item) => `风险依据：${item}`),
    `事实源：${casePackage.sources.map((source) => `${source.authority}《${source.title}》`).join("；")}`,
  ];

  const ai: CompetitionAiPanelPrefill = {
    caseId: casePackage.caseId,
    sourceEvidenceId: evidenceId,
    status: "prefilled_from_reviewed_case_package",
    headline: casePackage.facts.impression[0] || "等待医生复核",
    summary: focused
      ? `${casePackage.title}。${lesionSummary} 当前仅展示最关键的复核结论。`
      : `${casePackage.title}。${lesionSummary} ${buildQualityMessage(casePackage.facts)} 已展开证据、限制与后续复核事项。`,
    riskLevel: casePackage.facts.riskLevel,
    riskRationale: [...casePackage.facts.riskRationale],
    findings,
    qualityMessage: buildQualityMessage(casePackage.facts),
    limitations,
    notice: COMPETITION_CASE_NOTICE,
  };

  const doctor: CompetitionDoctorPanelPrefill = {
    caseId: casePackage.caseId,
    sourceEvidenceId: evidenceId,
    prefillStatus: "ai_draft_waiting_for_doctor",
    readOnly: false,
    decision: "pending",
    note: evidenceLines.join("\n"),
    reviewedBy: "",
    conclusion: conclusionLines.join("\n"),
    doctorResult: "not_documented",
    recommendations: focused ? casePackage.facts.recommendations.slice(0, 3) : [...casePackage.facts.recommendations],
    dispositionAdvice: casePackage.facts.dispositionAdvice,
    structuredLesions: casePackage.facts.lesions.map(lesionToDoctorDraft),
    stashed: false,
    notice: COMPETITION_CASE_NOTICE,
  };

  const caseInfo: CompetitionCaseInfoPrefill = {
    caseId: casePackage.caseId,
    sourceEvidenceId: evidenceId,
    patientDisplayName: casePackage.patient.displayName,
    patientId: casePackage.patient.patientId,
    age: casePackage.patient.age || "未提供",
    sex: casePackage.patient.sex,
    examId: casePackage.examination.examId,
    examType: casePackage.examination.examType,
    examDate: casePackage.examination.examDate,
    department: casePackage.examination.department,
    primaryMediaKind,
    mediaCount: casePackage.media.length,
    sourceTitles: casePackage.sources.map((source) => source.title),
    dataStatus: "competition_demo_prefilled",
  };

  const report: CompetitionReportDraftPrefill = {
    caseId: casePackage.caseId,
    sourceEvidenceId: evidenceId,
    title: `${casePackage.examination.examType} AI 辅助复核报告草稿${focused ? "（重点版）" : "（完整复核版）"}`,
    status: "ai_draft_waiting_for_doctor",
    patientSummary: `${casePackage.patient.displayName}；${casePackage.patient.sex}；${casePackage.patient.age || "年龄未提供"}`,
    examinationSummary: `${casePackage.examination.examId}；${casePackage.examination.examDate}；${casePackage.examination.department}`,
    indication: casePackage.facts.indication,
    preparation: casePackage.facts.preparation || "未提供",
    examinationExtent: casePackage.facts.examinationExtent || "未提供",
    findings: [
      ...(focused ? casePackage.facts.observations.slice(0, 3) : casePackage.facts.observations),
      ...(focused ? [] : casePackage.facts.negativeFindings.map((item) => `未见/未证实：${item}`)),
    ],
    impression: focused ? casePackage.facts.impression.slice(0, 2) : [...casePackage.facts.impression],
    differentialConsiderations: focused ? casePackage.facts.differentialConsiderations.slice(0, 1) : [...casePackage.facts.differentialConsiderations],
    recommendations: focused ? casePackage.facts.recommendations.slice(0, 3) : [...casePackage.facts.recommendations],
    dispositionAdvice: casePackage.facts.dispositionAdvice,
    informationGaps: focused ? casePackage.facts.informationGaps.slice(0, 3) : [...casePackage.facts.informationGaps],
    evidenceReferences: casePackage.sources.map((source) => (
      `${source.authority}｜${source.title}｜${source.evidenceGrade}｜${source.license}`
    )),
    threeDStatement: `${casePackage.threeD.anatomy}：${casePackage.threeD.notice}`,
    notice: COMPETITION_CASE_NOTICE,
  };

  return {
    casePackage,
    sourceEvidenceId: evidenceId,
    ai,
    doctor,
    caseInfo,
    report,
    threeD: casePackage.threeD,
  };
}

function copyDoctorReview(review: CompetitionDoctorReviewDraft): CompetitionDoctorReviewDraft {
  return {
    ...review,
    recommendations: [...review.recommendations],
    structuredLesions: review.structuredLesions.map((lesion) => ({ ...lesion })),
  };
}

function fieldCanBeFilled(
  field: keyof CompetitionDoctorReviewDraft,
  doctorEditedFields: ReadonlySet<keyof CompetitionDoctorReviewDraft>,
): boolean {
  return !doctorEditedFields.has(field);
}

export function applyCompetitionCasePrefill(input: {
  casePackage: CompetitionCasePackage;
  currentReview: CompetitionDoctorReviewDraft;
  reviewState: CompetitionReviewState;
  doctorEditedFields?: ReadonlySet<keyof CompetitionDoctorReviewDraft>;
}): CompetitionPrefillApplication {
  const panelPrefill = buildCompetitionCasePanelPrefill(input.casePackage);
  const current = copyDoctorReview(input.currentReview);

  if (input.reviewState === "signed") {
    return {
      applied: false,
      reason: "preserved_signed_doctor_record",
      panelPrefill,
      doctorReview: current,
    };
  }
  if (input.reviewState === "saved_draft") {
    return {
      applied: false,
      reason: "preserved_saved_doctor_record",
      panelPrefill,
      doctorReview: current,
    };
  }

  const edited = input.doctorEditedFields || new Set<keyof CompetitionDoctorReviewDraft>();
  const suggested = panelPrefill.doctor;
  const emptyRecommendations = !current.recommendations.some((item) => item.trim());
  const emptyLesions = current.structuredLesions.length === 0;
  const merged: CompetitionDoctorReviewDraft = {
    decision: current.decision,
    reviewedBy: current.reviewedBy,
    doctorResult: current.doctorResult,
    stashed: current.stashed,
    conclusion: fieldCanBeFilled("conclusion", edited) && !current.conclusion.trim()
      ? suggested.conclusion
      : current.conclusion,
    note: fieldCanBeFilled("note", edited) && !current.note.trim()
      ? suggested.note
      : current.note,
    recommendations: fieldCanBeFilled("recommendations", edited) && emptyRecommendations
      ? [...suggested.recommendations]
      : [...current.recommendations],
    dispositionAdvice: fieldCanBeFilled("dispositionAdvice", edited) && !current.dispositionAdvice.trim()
      ? suggested.dispositionAdvice
      : current.dispositionAdvice,
    structuredLesions: fieldCanBeFilled("structuredLesions", edited) && emptyLesions
      ? suggested.structuredLesions.map((lesion) => ({ ...lesion }))
      : current.structuredLesions.map((lesion) => ({ ...lesion })),
  };

  return {
    applied: true,
    reason: input.reviewState === "none" ? "prefilled" : "filled_empty_fields",
    panelPrefill,
    doctorReview: merged,
  };
}
