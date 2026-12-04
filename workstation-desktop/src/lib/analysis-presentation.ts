import type { LocalFinding, RiskLevel } from "./local-api";

export type WorkstationRisk = "低优先" | "中优先" | "高优先";

export type WorkstationFinding = {
  id: string;
  title: string;
  confidence: number;
  confidenceLabel?: string;
  risk: WorkstationRisk;
  box: { left: string; top: string; width: string; height: string } | null;
  evidence?: string | null;
  sourceModels?: string[];
};

export type ImageReviewSummary = {
  headline: string;
  priority: WorkstationRisk;
  maxConfidence: number | null;
  supportingModelCount: number;
  categoryLabels: string[];
  reviewDirections: string[];
};

export function presentFinding(finding: LocalFinding): WorkstationFinding {
  return {
    id: finding.finding_id,
    title: finding.label || "需医生复核区域",
    confidence: Math.round(finding.confidence * 100),
    risk: presentRisk(finding.risk_level),
    box: finding.box ? {
      left: toPercent(finding.box.x),
      top: toPercent(finding.box.y),
      width: toPercent(finding.box.width),
      height: toPercent(finding.box.height),
    } : null,
    evidence: finding.evidence,
    sourceModels: finding.source_models,
  };
}

export function presentReviewedFinding(finding: {
  findingId: string;
  label: string;
  confidence: number | null;
  riskLevel: RiskLevel;
  box: { x: number; y: number; width: number; height: number } | null;
  evidence: string[];
  evidenceGrade: string;
}): WorkstationFinding {
  return {
    id: finding.findingId,
    title: finding.label || "疑似息肉区域",
    confidence: finding.confidence == null ? 0 : Math.round(finding.confidence * 100),
    confidenceLabel: finding.confidence == null
      ? finding.evidenceGrade === "expert_annotation" ? "专家标注" : "来源标注"
      : undefined,
    risk: presentRisk(finding.riskLevel),
    box: finding.box ? {
      left: toPercent(finding.box.x),
      top: toPercent(finding.box.y),
      width: toPercent(finding.box.width),
      height: toPercent(finding.box.height),
    } : null,
    evidence: finding.evidence.join("；"),
    sourceModels: finding.evidenceGrade === "expert_annotation" ? ["专家掩膜"] : [],
  };
}

export function presentRisk(level: RiskLevel): WorkstationRisk {
  if (level === "high") return "高优先";
  if (level === "review") return "中优先";
  return "低优先";
}

export function buildImageReviewSummary(findings: WorkstationFinding[], status: "completed" | "no_clear_finding" | "quality_insufficient"): ImageReviewSummary {
  if (status === "quality_insufficient") {
    return {
      headline: "图像质量不足，本次模型未形成可判读结果。",
      priority: "中优先",
      maxConfidence: null,
      supportingModelCount: 0,
      categoryLabels: ["不可判读"],
      reviewDirections: [
        "请重新上传清晰、完整且无遮挡的内镜原图，或从完整检查视频中选择代表帧。",
        "本次没有执行有效病灶判断，不能据此推断正常，也不能排除任何病变。",
      ],
    };
  }
  if (status === "no_clear_finding" || findings.length === 0) {
    return {
      headline: "未发现达到当前阈值的息肉或残渣相关提示区域。",
      priority: "低优先",
      maxConfidence: null,
      supportingModelCount: 0,
      categoryLabels: ["未达到模型阈值"],
      reviewDirections: [
        "仍需通览完整检查过程和相邻帧，不能把“未检出”解释为图像正常。",
        "当前模型不覆盖溃疡、糜烂、出血、炎症或肿瘤等其他病变。",
      ],
    };
  }

  const labels = findings.map((finding) => finding.title);
  const hasPolyp = labels.some((label) => /息肉|polyp/i.test(label));
  const hasObstruction = labels.some((label) => /残渣|泡沫|遮挡|清洁|residue|debris|obstruction/i.test(label));
  const categoryLabels = [
    ...(hasPolyp ? ["息肉相关提示"] : []),
    ...(hasObstruction ? ["残渣或遮挡提示"] : []),
  ];
  const priority = findings.some((finding) => finding.risk === "高优先")
    ? "高优先"
    : findings.some((finding) => finding.risk === "中优先") ? "中优先" : "低优先";
  const sourceModels = new Set(findings.flatMap((finding) => finding.sourceModels ?? []).filter(Boolean));
  const numericConfidences = findings
    .filter((finding) => !finding.confidenceLabel)
    .map((finding) => finding.confidence);
  const reviewDirections = [
    ...(hasPolyp ? ["逐项定位标注区域，对照原图和相邻帧核对是否为真实息肉样隆起；取材或处理方案由医生结合完整检查决定。"] : []),
    ...(hasObstruction ? ["先复核清洁度、泡沫或残渣遮挡范围；可视范围不足时不能据此排除被遮挡病变。"] : []),
    ...(priority === "高优先" ? ["优先复核高可信提示区域，并核对框选位置、形态及模型证据是否一致。"] : ["结合框选位置、参考可信度和模型证据逐条复核，低可信提示可优先排查反光、皱襞等干扰。"]),
  ];
  return {
    headline: `发现 ${findings.length} 条需医生复核的${categoryLabels.join("、")}。`,
    priority,
    maxConfidence: numericConfidences.length ? Math.max(...numericConfidences) : null,
    supportingModelCount: sourceModels.size,
    categoryLabels,
    reviewDirections,
  };
}

function toPercent(value: number): string {
  return `${Math.max(0, Math.min(1, value)) * 100}%`;
}
