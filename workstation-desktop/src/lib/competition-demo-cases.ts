import type {
  DoctorResult,
  DoctorStructuredLesion,
  ReviewDecision,
  VideoKeyframeLabel,
} from "./local-api";

export type CompetitionDemoCase = {
  uuid: string;
  examId: string;
  patientId: string;
  title: string;
  examType: string;
  officialLabel: string;
  sourceSummary: string;
  keyframeLabel: VideoKeyframeLabel;
  keyframeNote: string;
  review: {
    decision: ReviewDecision;
    reviewedBy: string;
    conclusion: string;
    evidence: string;
    doctorResult: DoctorResult;
    recommendations: string[];
    dispositionAdvice: string;
    structuredLesions: DoctorStructuredLesion[];
  };
};

const pendingReviewer = "待指定复核医生（资料预填）";
const aiHeading = "【AI 初步复核草稿，待医生确认】";
const evidenceHeading = "【AI 复核证据摘要，待医生核对】";
const commonVideoEvidence = "资料来自已核验的 HyperKvasir 匿名视频及其官方类别标签；视频关键帧、报告草稿和三维解剖示意通过同一 UUID 关联。";
const commonRecommendation = "请结合完整视频、相邻帧、内镜操作记录及必要的病理资料完成医生复核；资料预填不能替代正式诊断。";

const polypLesion = (
  count: number,
  morphology: string,
): DoctorStructuredLesion => ({
  location: "结肠（具体肠段待医生结合完整视频确认）",
  count,
  max_diameter: "",
  morphology_description: morphology,
  doctor_assessment: `数据集标签提示 ${count} 个息肉相关目标；性质、分型及病理结果待医生确认。`,
  handling: "待医生根据大小、形态、部位、完整切除情况及病理结果决定后续处置。",
});

const cases: CompetitionDemoCase[] = [
  {
    uuid: "44c8c58b-e226-4f10-adf4-b8f91b71c476",
    examId: "DEMO-CECUM-44C8C58B",
    patientId: "DEMO-CECUM",
    title: "盲肠解剖标志病例资料",
    examType: "结肠镜检查（盲肠解剖标志资料）",
    officialLabel: "cecum",
    sourceSummary: "官方标签指向盲肠场景，用于资料盲肠腔形态、解剖标志和完整到达部位的复核流程。",
    keyframeLabel: "normal",
    keyframeNote: "资料预填：当前视频用于盲肠解剖标志复核；未依据该类别标签自动生成息肉结论。",
    review: {
      decision: "pending",
      reviewedBy: pendingReviewer,
      conclusion: `${aiHeading}\n当前资料与盲肠解剖场景相符，暂未依据官方类别标签记录明确息肉病灶。该结果仅说明视频类别，不代表完整结肠镜检查阴性。`,
      evidence: `${evidenceHeading}\n${commonVideoEvidence}\n官方类别：cecum。三维页面对应“盲肠与回盲部”解剖示意。`,
      doctorResult: "not_documented",
      recommendations: [
        "复核回盲瓣、阑尾开口等解剖标志及盲肠到达记录。",
        "完整检查仍需结合退镜过程逐段观察，不能仅凭盲肠片段排除其他肠段病变。",
        commonRecommendation,
      ],
      dispositionAdvice: "由医生确认检查完整性、肠道准备质量及是否需要补充关键帧；无可靠病灶证据时不自动给出治疗建议。",
      structuredLesions: [],
    },
  },
  {
    uuid: "b3ae21d4-fcf2-4006-9506-b3d56205947a",
    examId: "DEMO-PYLORUS-B3AE21D4",
    patientId: "DEMO-PYLORUS",
    title: "幽门与胃内液体病例资料",
    examType: "胃镜检查（幽门场景资料）",
    officialLabel: "pylorus；伴陈旧血性液体/血红素标签",
    sourceSummary: "官方标签指向幽门，并记录血红素或陈旧血性液体相关表现；用于资料出血线索的谨慎复核流程。",
    keyframeLabel: "other",
    keyframeNote: "资料预填：幽门解剖场景，官方数据标签同时提示陈旧血性液体/血红素线索，活动性出血需由医生结合连续视频确认。",
    review: {
      decision: "pending",
      reviewedBy: pendingReviewer,
      conclusion: `${aiHeading}\n视频类别提示幽门解剖场景，并伴陈旧血性液体或血红素相关线索。当前资料不足以判断出血来源、活动性及严重程度，需医生复核完整胃镜视频。`,
      evidence: `${evidenceHeading}\n${commonVideoEvidence}\n官方类别包含 pylorus 及 hematine/old blood liquid 相关标签；三维页面对应“胃窦与幽门”示意。`,
      doctorResult: "not_documented",
      recommendations: [
        "复核是否存在新鲜血液、持续渗血、血凝块或可定位的黏膜破损。",
        "结合血红蛋白、生命体征、黑便或呕血等临床信息评估是否需要加急处理。",
        "若连续视频仅见陈旧血性液体，仍应系统检查食管、胃及十二指肠以寻找可能来源。",
        commonRecommendation,
      ],
      dispositionAdvice: "如医生确认活动性出血或患者存在循环不稳定、呕血、黑便等危险信号，应按临床流程及时处置；本资料草稿不直接给药或决定内镜止血。",
      structuredLesions: [],
    },
  },
  {
    uuid: "16963978-a8e4-4769-a5de-b7585c7323a5",
    examId: "DEMO-RETROFLEX-16963978",
    patientId: "DEMO-RETROFLEX",
    title: "胃内倒镜病例资料",
    examType: "胃镜检查（胃内倒镜资料）",
    officialLabel: "retroflex stomach",
    sourceSummary: "官方标签指向胃内倒镜视角，用于资料贲门、胃底及胃体近端的回看流程。",
    keyframeLabel: "normal",
    keyframeNote: "资料预填：胃内倒镜视角，重点复核贲门和胃底黏膜；不依据视角标签自动记录疾病。",
    review: {
      decision: "pending",
      reviewedBy: pendingReviewer,
      conclusion: `${aiHeading}\n当前视频为胃内倒镜观察场景，可用于复核贲门、胃底及胃体近端。官方类别未提供明确病灶诊断，因此本草稿不自动写入息肉、溃疡或肿瘤结论。`,
      evidence: `${evidenceHeading}\n${commonVideoEvidence}\n官方类别：retroflex stomach。三维页面对应“胃内倒镜视角”解剖示意。`,
      doctorResult: "not_documented",
      recommendations: [
        "复核倒镜视野是否完整覆盖贲门、胃底及近端胃体。",
        "结合顺镜视角、充气状态和连续视频排除视野盲区。",
        commonRecommendation,
      ],
      dispositionAdvice: "由医生补充黏膜颜色、表面、隆起或凹陷等实际所见；缺少明确异常证据时不自动生成治疗方案。",
      structuredLesions: [],
    },
  },
  {
    uuid: "7940116d-cb1c-4f77-8ebc-248f5995d236",
    examId: "DEMO-ZLINE-7940116D",
    patientId: "DEMO-ZLINE",
    title: "食管胃结合部 Z 线病例资料",
    examType: "胃镜检查（食管胃结合部资料）",
    officialLabel: "Z-line",
    sourceSummary: "官方标签指向食管胃结合部 Z 线，用于资料结合部形态和边界的复核流程。",
    keyframeLabel: "normal",
    keyframeNote: "资料预填：食管胃结合部 Z 线场景，需医生结合连续视频判断边界是否规则及有无黏膜异常。",
    review: {
      decision: "pending",
      reviewedBy: pendingReviewer,
      conclusion: `${aiHeading}\n当前视频类别对应食管胃结合部 Z 线。仅凭类别标签不能判断反流性食管炎、Barrett 食管或其他结合部病变，需医生根据黏膜边界和连续视频复核。`,
      evidence: `${evidenceHeading}\n${commonVideoEvidence}\n官方类别：Z-line。三维页面对应“食管胃结合部 Z 线”解剖示意。`,
      doctorResult: "not_documented",
      recommendations: [
        "复核 Z 线、膈肌裂孔及胃黏膜皱襞顶端之间的关系。",
        "如存在边界异常、舌状延伸或黏膜破损，应由医生补充范围、分级和必要的取材记录。",
        commonRecommendation,
      ],
      dispositionAdvice: "是否需要活检、复查或治疗应结合医生确认的实际所见及临床症状决定，资料模板不直接下结论。",
      structuredLesions: [],
    },
  },
  {
    uuid: "d6d48664-0d4f-48a1-a88f-c58e167f5212",
    examId: "DEMO-POLYP1-D6D48664",
    patientId: "DEMO-POLYP-1",
    title: "单发绒毛状息肉病例资料",
    examType: "结肠镜检查（单发息肉资料）",
    officialLabel: "villous polyp",
    sourceSummary: "官方标签提示单发绒毛状息肉，用于资料病灶记录、医生复核和单息肉三维位置示意。",
    keyframeLabel: "suspected_polyp",
    keyframeNote: "资料预填：官方标签提示单发绒毛状息肉；病灶大小、具体肠段、分型及病理性质需医生结合完整视频确认。",
    review: {
      decision: "pending",
      reviewedBy: pendingReviewer,
      conclusion: `${aiHeading}\n官方资料标签提示 1 个绒毛状息肉相关病灶。当前可形成“单发息肉候选”的复核方向，但大小、具体部位、完整切除情况和病理性质尚未确认。`,
      evidence: `${evidenceHeading}\n${commonVideoEvidence}\n官方类别：villous polyp；标签数量：1。三维页面显示 1 个息肉位置示意，位置不是患者真实空间坐标。`,
      doctorResult: "not_documented",
      recommendations: [
        "逐帧核对病灶边界、表面结构、是否带蒂及与皱襞的关系。",
        "补录具体肠段、估测大小、形态分型、NBI/染色表现及是否完整处理。",
        "后续处置应结合病理结果和切除完整性决定。",
        commonRecommendation,
      ],
      dispositionAdvice: "建议由医生确认病灶性质并决定是否需要内镜切除、病理取材及复查间隔；软件不依据视频标签直接决定手术或用药。",
      structuredLesions: [polypLesion(1, "绒毛状外观（来源于数据集标签，待医生核对）")],
    },
  },
  {
    uuid: "d711a386-407f-4200-a355-f14fd3f0af83",
    examId: "DEMO-POLYP2-D711A386",
    patientId: "DEMO-POLYP-2",
    title: "双息肉病例资料",
    examType: "结肠镜检查（双息肉资料）",
    officialLabel: "2 polyps",
    sourceSummary: "官方标签提示两个息肉，用于资料多病灶计数、逐病灶复核和双息肉三维示意。",
    keyframeLabel: "suspected_polyp",
    keyframeNote: "资料预填：官方标签提示 2 个息肉；关键帧只作代表，两个病灶需在完整视频中分别定位和记录。",
    review: {
      decision: "pending",
      reviewedBy: pendingReviewer,
      conclusion: `${aiHeading}\n官方资料标签提示 2 个息肉相关病灶。当前草稿按“双息肉候选”组织复核，但未获得可靠毫米标尺、具体肠段或病理结果。`,
      evidence: `${evidenceHeading}\n${commonVideoEvidence}\n官方类别：2 polyps；标签数量：2。三维页面显示 2 个息肉位置示意，位置不是患者真实空间坐标。`,
      doctorResult: "not_documented",
      recommendations: [
        "分别记录两个病灶的部位、大小、形态、表面结构和处置情况，避免合并成一条模糊记录。",
        "结合完整视频确认是否还有遗漏病灶，并核对肠道准备质量。",
        "后续处置和复查间隔应结合最大病灶、病理结果、数量及切除完整性决定。",
        commonRecommendation,
      ],
      dispositionAdvice: "由医生逐病灶确认并决定内镜处理、病理取材和随访计划；三维示意仅用于比赛展示和空间理解。",
      structuredLesions: [polypLesion(2, "息肉样隆起（两个目标的详细形态待医生分别补录）")],
    },
  },
  {
    uuid: "ced5f4a7-a68a-4133-be88-2f1f6dd1ea1b",
    examId: "DEMO-POLYP4-CED5F4A7",
    patientId: "DEMO-POLYP-4",
    title: "四息肉病例资料",
    examType: "结肠镜检查（多发息肉资料）",
    officialLabel: "4 polyps",
    sourceSummary: "官方标签提示四个息肉，用于资料多发病灶计数、系统复核和四息肉三维示意。",
    keyframeLabel: "suspected_polyp",
    keyframeNote: "资料预填：官方标签提示 4 个息肉；需结合连续视频逐一定位，不能把三维示意位置作为患者真实坐标。",
    review: {
      decision: "pending",
      reviewedBy: pendingReviewer,
      conclusion: `${aiHeading}\n官方资料标签提示 4 个息肉相关病灶，可作为“多发息肉候选”的复核场景。具体肠段、各病灶大小、形态和病理性质均需医生逐一确认。`,
      evidence: `${evidenceHeading}\n${commonVideoEvidence}\n官方类别：4 polyps；标签数量：4。三维页面显示 4 个息肉位置示意，位置不是患者真实空间坐标。`,
      doctorResult: "not_documented",
      recommendations: [
        "建立逐病灶清单，分别记录四个目标的部位、大小、形态、图像时间点和处置结果。",
        "复核完整退镜视频与肠道准备质量，避免因残渣、皱襞或快速移动造成漏记。",
        "后续处置和复查间隔应综合病灶数量、最大径、病理类型及切除完整性决定。",
        commonRecommendation,
      ],
      dispositionAdvice: "建议医生完成逐病灶确认后制定内镜处理和随访计划；软件不根据“多发”标签自动判断良恶性或手术方式。",
      structuredLesions: [polypLesion(4, "多发息肉样隆起（四个目标的详细形态待医生分别补录）")],
    },
  },
];

export function resolveCompetitionDemoCase(fileName: string): CompetitionDemoCase | null {
  const normalized = fileName.trim().toLowerCase();
  return cases.find((item) => normalized.includes(item.uuid)) || null;
}

export const competitionDemoCaseCount = cases.length;
