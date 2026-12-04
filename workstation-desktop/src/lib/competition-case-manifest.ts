import rawLibrary from "../data/competition-case-library.json";
import rawLesionBoxes from "../data/competition-lesion-boxes.json";
import {
  COMPETITION_CASE_SCHEMA_VERSION,
  createCompetitionCaseLibrary,
  type CompetitionCasePackage,
  type CompetitionEvidenceGrade,
} from "./competition-case-library";
import type { RiskLevel } from "./local-api";

type RawLibrary = {
  cases: RawCase[];
};

type NormalizedBox = { x: number; y: number; width: number; height: number };
const lesionBoxes = rawLesionBoxes as Record<string, NormalizedBox>;

type RawCase = {
  case_id: string;
  match_token: string;
  display_name: string;
  media: {
    kind: "image" | "video";
    file_name: string;
    sha256: string;
    source_dataset: string;
    source_license: string;
  };
  evidence: {
    source_facts: Array<{ fact_id: string; statement: string; source: string }>;
    unknown_fields: Array<{ label: string; reason: string }>;
  };
  tabs: {
    ai_findings: {
      summary: string;
      candidate_assessment: string;
      review_priority: string;
      limitations: string[];
    };
    doctor_review: {
      conclusion_draft: string;
      structured_lesions: Array<{
        lesion_id: string;
        site: string;
        count: number;
        size_mm: string;
        morphology: string;
        pathology: string;
        status: string;
      }>;
      review_focus: string[];
    };
    case_information: {
      patient_display: string;
      exam_id: string;
      exam_type: string;
      exam_date: string;
      source_dataset: string;
    };
    report_draft: {
      findings: string;
      impression: string;
      recommendations: string[];
      information_gaps: string[];
      report_image: { file_name: string; sha256: string; accepted_sha256?: string[] };
      report_pdf: { file_name: string; sha256: string; accepted_sha256?: string[] };
    };
  };
  spatial_preview: {
    mapping_id: string;
    mapping_ref: string;
    mapping_type: string;
    mode_label: string;
    notice: string;
  };
  disclaimer: string;
};

const normalizedRisk = (reviewPriority: string): RiskLevel => (
  reviewPriority.includes("高") ? "review" : "low"
);

const evidenceGrade = (rawCase: RawCase): CompetitionEvidenceGrade => (
  rawCase.media.kind === "image" ? "expert_annotation" : "official_dataset_label"
);

const sourceFactValue = (statements: string[], prefix: string): string | null => {
  const statement = statements.find((item) => item.startsWith(prefix));
  return statement ? statement.slice(prefix.length).trim() : null;
};

const uniqueText = (items: Array<string | null | undefined>, limit = 8): string[] => (
  Array.from(new Set(items.map((item) => item?.trim()).filter((item): item is string => Boolean(item)))).slice(0, limit)
);

const buildCaseSpecificRecommendations = (rawCase: RawCase, sourceStatements: string[]): string[] => {
  if (rawCase.media.kind === "image") {
    const location = sourceFactValue(sourceStatements, "专家掩膜定位：");
    const morphology = sourceFactValue(sourceStatements, "轮廓特征：");
    const areaText = sourceFactValue(sourceStatements, "二维视野面积占比：");
    const areaRatio = Number.parseFloat(areaText?.match(/[\d.]+/)?.[0] || "");
    const scaleAdvice = Number.isFinite(areaRatio) && areaRatio >= 20
      ? `该候选在当前二维视野中占比${areaText}，建议优先核对完整边界、基底及是否因近景取景放大；该比例不能换算为毫米尺寸。`
      : Number.isFinite(areaRatio) && areaRatio <= 5
        ? `该候选在当前二维视野中占比${areaText}，建议结合相邻帧或不同视角确认其持续存在，并排除反光、泡沫和局部皱襞。`
        : areaText
          ? `该候选在当前二维视野中占比${areaText}，建议核对相邻帧中的形态稳定性；该比例不代表实际直径。`
          : null;
    return uniqueText([
      location && morphology
        ? `重点复核${location}的${morphology}：确认隆起边界、表面结构及与周围皱襞的连续关系。`
        : rawCase.tabs.doctor_review.review_focus[0],
      scaleAdvice,
      rawCase.tabs.ai_findings.review_priority === "较高"
        ? "本例进入优先复核队列；如原始检查含白光、NBI/染色或多角度图像，应并列对照后再记录病灶性质。"
        : "本例按常规优先级复核；若候选在相邻帧中消失或随视角改变，应考虑假性隆起并记录排除依据。",
      "如医生确认存在病灶，请补录实际解剖部位、可靠标尺测量、处理情况及可获得的病理结果。",
    ]);
  }

  const summary = rawCase.tabs.ai_findings.summary.trim();
  const assessment = rawCase.tabs.ai_findings.candidate_assessment;
  const isPolyp = /息肉/.test(`${summary}${assessment}`);
  const hasBleedingClue = /血性|血红素|出血|血凝块/.test(`${summary}${rawCase.tabs.report_draft.information_gaps.join("")}`);
  const isJunction = /Z线|结合部/.test(`${summary}${assessment}`);
  const isRetroflexion = /倒镜|贲门|胃底/.test(`${summary}${assessment}`);
  const isCecum = /盲肠|回盲瓣|阑尾开口/.test(`${summary}${assessment}`);

  if (isPolyp) {
    const countText = sourceFactValue(sourceStatements, "官方标签病灶计数：");
    return uniqueText([
      `${summary}请在完整视频时间轴中为${countText || "各"}处候选分别建立关键帧和定位记录，避免把同一病灶的重复视角重复计数。`,
      "逐一核对候选在连续帧中的持续性、表面结构、基底和与皱襞的关系，并补录实际肠段及可靠毫米测量。",
      "如有NBI/染色、切除前后画面或病理资料，应与对应病灶一一关联；当前官方类别本身不代表病理诊断或完整切除。",
    ]);
  }
  if (hasBleedingClue) {
    return uniqueText([
      `${summary}建议逐帧确认液体颜色变化、是否存在新鲜渗血、血凝块及可定位的黏膜破损。`,
      "复核冲洗或吸引前后画面，区分陈旧血性液体、食物残渣和活动性出血；记录可疑来源及对应时间点。",
      "若完整视频提示持续活动性出血或患者存在呕血、黑便、循环不稳等情况，应按临床急症流程及时处置。",
    ]);
  }
  if (isJunction) {
    return uniqueText([
      `${summary}复核时应确认膈肌裂孔、胃黏膜皱襞近端和鳞柱交界的位置关系，并记录观察是否充分。`,
      "结合连续进退镜画面核对Z线形态及黏膜连续性；单一类别标签不能直接判定反流性改变或Barrett食管。",
      "如见异常黏膜，应由医生补录范围、表面/血管形态及必要取材位置。",
    ]);
  }
  if (isRetroflexion) {
    return uniqueText([
      `${summary}复核倒镜建立、旋转扫查和退镜过程，确认贲门、胃底及近端胃体均有连续可读画面。`,
      "重点排查倒镜盲区、过近取景、黏液遮挡和反光；对可疑区域保留正镜与倒镜对照关键帧。",
      "当前资料仅描述观察视角，不据此推断病灶阴性；完整检查结论仍由医生形成。",
    ]);
  }
  if (isCecum) {
    return uniqueText([
      `${summary}建议在连续视频中确认回盲瓣、阑尾开口和盲肠皱襞等解剖标志，并记录到达证据。`,
      "核对盲肠各壁及回盲瓣周围是否完成清晰扫查，记录残渣、泡沫或快速镜头造成的观察盲区。",
      "到达盲肠不等于完整阴性检查，仍需结合全程退镜观察和医生复核结论。",
    ]);
  }
  return uniqueText([
    `${summary}请按视频时间轴逐段核对观察范围、画面连续性和图像质量。`,
    "对任何可疑区域保留前后连续关键帧，并由医生补录部位、形态和处置记录。",
    "官方类别仅用于资料复核导航，不替代完整内镜观察结论。",
  ]);
};

const buildCaseInformationGaps = (rawCase: RawCase): string[] => {
  if (rawCase.media.kind === "image") {
    return [
      "当前单图未提供具体解剖肠段与可校准的毫米标尺。",
      "未提供与该候选一一对应的处理记录及病理结果。",
    ];
  }
  return uniqueText(rawCase.tabs.report_draft.information_gaps.filter((item) => (
    !/患者症状和既往史未提供|病理结果未提供/.test(item)
  )), 3);
};

const buildDispositionAdvice = (rawCase: RawCase): string => {
  if (rawCase.media.kind === "video" && /血性|血红素|出血/.test(rawCase.tabs.ai_findings.summary)) {
    return "先由医生完成出血线索与来源复核；如确认持续活动性出血或伴急性危险信号，按消化道出血流程处置。";
  }
  if (/息肉/.test(rawCase.tabs.ai_findings.candidate_assessment)) {
    return "医生确认病灶后，再结合实际部位、可靠尺寸、形态、切除记录及病理结果决定复查或后续处理。";
  }
  return "完成全程资料复核并记录观察充分性后，由医生形成最终检查结论和随访安排。";
};

const packageFromRawCase = (rawCase: RawCase): CompetitionCasePackage => {
  const sourceId = `source:${rawCase.match_token}`;
  const sourceGrade = evidenceGrade(rawCase);
  const riskLevel = normalizedRisk(rawCase.tabs.ai_findings.review_priority);
  const sourceStatements = rawCase.evidence.source_facts.map((fact) => fact.statement);
  const reportFileNames = [
    rawCase.tabs.report_draft.report_image.file_name,
    rawCase.tabs.report_draft.report_pdf.file_name,
  ];
  const reportHashes = uniqueText([
    rawCase.tabs.report_draft.report_image.sha256,
    ...(rawCase.tabs.report_draft.report_image.accepted_sha256 || []),
    rawCase.tabs.report_draft.report_pdf.sha256,
    ...(rawCase.tabs.report_draft.report_pdf.accepted_sha256 || []),
  ]).map((sha256) => sha256.toLowerCase());

  return {
    schemaVersion: COMPETITION_CASE_SCHEMA_VERSION,
    caseId: rawCase.case_id,
    title: rawCase.display_name,
    patient: {
      displayName: rawCase.tabs.case_information.patient_display,
      patientId: rawCase.case_id,
      age: null,
      sex: "未提供",
    },
    examination: {
      examId: rawCase.tabs.case_information.exam_id,
      examType: rawCase.tabs.case_information.exam_type,
      examDate: rawCase.tabs.case_information.exam_date,
      department: "消化内镜中心（资料查看）",
    },
    media: [
      {
        mediaId: `primary:${rawCase.match_token}`,
        kind: rawCase.media.kind,
        displayName: rawCase.media.file_name,
        fileNames: [rawCase.media.file_name],
        uuids: [rawCase.match_token],
        sha256: [rawCase.media.sha256.toLowerCase()],
        mimeTypes: rawCase.media.kind === "image" ? ["image/jpeg"] : ["video/mp4"],
        sourceReferenceIds: [sourceId],
      },
      {
        mediaId: `report:${rawCase.match_token}`,
        kind: "report",
        displayName: `${rawCase.display_name}配套报告`,
        fileNames: reportFileNames,
        uuids: [rawCase.match_token],
        sha256: reportHashes,
        mimeTypes: ["image/png", "application/pdf"],
        sourceReferenceIds: [sourceId],
      },
    ],
    sources: [{
      sourceId,
      title: rawCase.tabs.case_information.source_dataset,
      authority: rawCase.media.source_dataset,
      license: rawCase.media.source_license,
      evidenceGrade: sourceGrade,
    }],
    facts: {
      indication: "公开测试资料未提供真实患者检查指征。",
      preparation: null,
      examinationExtent: null,
      imageQuality: "adequate",
      observations: [rawCase.tabs.report_draft.findings, ...sourceStatements],
      negativeFindings: [],
      impression: [rawCase.tabs.report_draft.impression],
      differentialConsiderations: rawCase.media.kind === "image"
        ? ["需由医生结合原图和相邻帧排除皱襞、反光或残渣造成的假性隆起。"]
        : ["需由医生结合完整连续视频确认官方类别在本次检查中的具体表现。"],
      lesions: rawCase.tabs.doctor_review.structured_lesions.map((lesion) => ({
        lesionId: lesion.lesion_id,
        label: rawCase.tabs.ai_findings.candidate_assessment,
        location: lesion.site === "未提供" ? null : lesion.site,
        count: lesion.count,
        maxDiameterMm: null,
        morphology: lesion.morphology === "未提供" ? null : lesion.morphology,
        confidence: null,
        riskLevel,
        normalizedBox: rawCase.media.kind === "image"
          ? lesionBoxes[rawCase.match_token.toLowerCase()] || null
          : null,
        evidence: sourceStatements,
        evidenceGrade: sourceGrade,
        pathology: null,
        handling: "由医生结合完整检查、可靠尺寸、增强内镜表现及必要病理结果决定。",
      })),
      riskLevel,
      riskRationale: [
        rawCase.tabs.ai_findings.review_priority === "较高"
          ? "当前公开标签或可见范围提示应优先复核，但不等于恶性风险分级。"
          : "当前病例按常规优先级进入医生复核。",
      ],
      recommendations: buildCaseSpecificRecommendations(rawCase, sourceStatements),
      dispositionAdvice: buildDispositionAdvice(rawCase),
      informationGaps: buildCaseInformationGaps(rawCase),
    },
    threeD: {
      sceneId: rawCase.spatial_preview.mapping_id,
      assetUrl: `case-scene://${rawCase.spatial_preview.mapping_ref}`,
      anatomy: rawCase.spatial_preview.mode_label,
      lesionBindings: rawCase.media.kind === "video"
        ? []
        : rawCase.tabs.doctor_review.structured_lesions.map((lesion, index) => ({
            lesionId: lesion.lesion_id,
            anchorId: `${rawCase.spatial_preview.mapping_id}:anchor-${index + 1}`,
            relativePositionLabel: lesion.site,
          })),
      fidelity: rawCase.spatial_preview.mapping_type.includes("video")
        || rawCase.spatial_preview.mapping_type.includes("category")
        ? "video_relative_map"
        : "curated_relative_scene",
      notice: rawCase.media.kind === "video"
        ? `研究估算：${rawCase.spatial_preview.notice}；公开视频没有帧级病灶掩膜或几何真值，因此不显示病灶空间锚点、凸起或深度。`
        : `研究估算：${rawCase.spatial_preview.notice}`,
    },
  };
};

export const competitionCasePackages = (rawLibrary as RawLibrary).cases.map(packageFromRawCase);
export const bowelWorkstationCasePackages = competitionCasePackages.filter(
  (casePackage) => casePackage.examination.examType.includes("结肠镜"),
);
export const competitionCaseLibrary = createCompetitionCaseLibrary(competitionCasePackages);
