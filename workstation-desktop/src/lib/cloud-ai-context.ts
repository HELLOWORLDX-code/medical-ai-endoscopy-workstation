import type { EvidenceFusionSummary, ImageAnalysis, OcrAnalysis, VideoAnalysis } from "./local-api";

type CloudAiEvidenceInput = {
  imageAnalysis: ImageAnalysis | null;
  videoAnalysis?: VideoAnalysis | null;
  ocrAnalysis: OcrAnalysis | null;
  ocrFusionConfirmed: boolean;
  fusionSummary?: EvidenceFusionSummary | null;
  doctorConclusion: string;
  doctorNote: string;
  doctorRecommendations?: string[];
  doctorDispositionAdvice?: string;
  excludedIdentifiers?: string[];
};

const MAX_OUTBOUND_CHARS = 11_500;
const MAX_ASSISTANT_CONTEXT_CHARS = 1_800;

const riskLabels = {
  low: "低",
  review: "待复核",
  high: "高",
} as const;

const pathologyLabels = {
  benign: "良性",
  low_grade: "低级别",
  high_grade: "高级别",
  malignant: "恶性",
  pending: "待回报",
  indeterminate: "结论不足",
  none: "无病理结果",
} as const;

const hpLabels = {
  positive: "阳性",
  negative: "阴性",
  uncertain: "不明确",
  not_reported: "未报告",
} as const;

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function redactIdentifiers(value: string, excludedIdentifiers: string[]): string {
  let redacted = value;
  const tokens = [...new Set(excludedIdentifiers.map((item) => item.trim()).filter((item) => item.length >= 2))]
    .sort((left, right) => right.length - left.length);
  for (const token of tokens) redacted = redacted.replace(new RegExp(escapeRegExp(token), "gi"), "[已脱敏]");
  return redacted
    .replace(/\b\d{17}[\dXx]\b/g, "[证件号已脱敏]")
    .replace(/\b1[3-9]\d{9}\b/g, "[手机号已脱敏]")
    .replace(/\b\d{8,}\b/g, "[长编号已脱敏]")
    .replace(/(?:患者姓名|姓名|身份证号?|手机号|联系电话|电话|住院号|门诊号|病历号|检查编号|检查号|就诊卡号?|床号)\s*(?:[:：]\s*)?[^\s，,；;]{1,64}/g, "[身份字段已脱敏]");
}

function compactText(value: string | null | undefined, limit: number, excludedIdentifiers: string[]): string {
  return redactIdentifiers((value || "").replace(/\s+/g, " ").trim(), excludedIdentifiers).slice(0, limit);
}

function imageStatusLabel(status: ImageAnalysis["status"]): string {
  if (status === "completed") return "已完成";
  if (status === "no_clear_finding") return "未发现明确目标";
  return "图像质量不足";
}

function factLine(source: "IMG" | "VID" | "OCR" | "RULE" | "FUS" | "DOC", index: number, text: string): string {
  return `[F-${source}-${String(index).padStart(3, "0")}] ${text}`;
}

function buildCloudAiEvidence(
  input: CloudAiEvidenceInput,
  options: {
    includeDoctorNarrative: boolean;
    includeOcrNarrative: boolean;
    maxChars: number;
  },
): string {
  const sections: string[] = [];
  const excludedIdentifiers = [
    ...(input.excludedIdentifiers || []),
    input.ocrAnalysis?.structured.patient_name || "",
  ];
  const image = input.imageAnalysis;
  if (image) {
    const findings = image.findings.length
      ? image.findings.slice(0, 8).map((finding, index) => {
          const models = finding.source_models.length ? `；来源模型：${finding.source_models.slice(0, 3).map((model) => compactText(model, 80, excludedIdentifiers)).join("、")}` : "";
          return factLine("IMG", index + 2, `${compactText(finding.label, 120, excludedIdentifiers)}；可信度 ${(finding.confidence * 100).toFixed(1)}%；风险提示 ${riskLabels[finding.risk_level]}${models}`);
        })
      : [factLine("IMG", 2, "未返回明确疑似区域。")];
    sections.push(["【本地图像AI证据】", factLine("IMG", 1, `分析状态：${imageStatusLabel(image.status)}`), ...findings].join("\n"));
  }

  const video = input.videoAnalysis;
  if (video) {
    const segments = video.segments.slice(0, 12).map((segment, index) => {
      const models = segment.source_models.length
        ? `；来源模型：${segment.source_models.slice(0, 3).map((model) => compactText(model, 80, excludedIdentifiers)).join("、")}`
        : "";
      return factLine(
        "VID",
        index + 10,
        `候选片段=${compactText(segment.label, 120, excludedIdentifiers)}；时间=${Math.round(segment.start_ms / 100) / 10}-${Math.round(segment.end_ms / 100) / 10}秒；可信度=${(segment.confidence * 100).toFixed(1)}%；风险提示=${riskLabels[segment.risk_level]}；覆盖帧=${segment.frame_count}${models}`,
      );
    });
    sections.push([
      "【本地视频 AI 结构化证据】",
      factLine("VID", 1, `分析状态=${video.analysis_state === "completed" ? "已完成" : "部分完成"}`),
      factLine("VID", 2, `已分析帧=${video.sampled_frame_count}；候选片段=${video.segments.length}`),
      ...(segments.length ? segments : [factLine("VID", 10, "未形成明确候选片段。")]),
    ].join("\n"));
  }

  const ocr = input.ocrAnalysis;
  if (ocr) {
    if (!input.ocrFusionConfirmed) {
      sections.push([
        "【OCR结构化证据】",
        factLine("OCR", 1, "同次检查人工确认：尚未确认"),
        factLine("OCR", 2, "为防止错误融合，本次不发送 OCR 所见、诊断、规则或建议。"),
      ].join("\n"));
    } else {
    const structured = [
      compactText(ocr.structured.exam_type, 120, excludedIdentifiers) ? `检查项目：${compactText(ocr.structured.exam_type, 120, excludedIdentifiers)}` : "",
      options.includeOcrNarrative && compactText(ocr.structured.findings_text, 500, excludedIdentifiers) ? `检查所见：${compactText(ocr.structured.findings_text, 500, excludedIdentifiers)}` : "",
      options.includeOcrNarrative && compactText(ocr.structured.diagnosis_text, 500, excludedIdentifiers) ? `诊断意见：${compactText(ocr.structured.diagnosis_text, 500, excludedIdentifiers)}` : "",
      options.includeOcrNarrative && compactText(ocr.structured.pathology_result, 400, excludedIdentifiers) ? `病理结果：${compactText(ocr.structured.pathology_result, 400, excludedIdentifiers)}` : "",
      compactText(ocr.structured.hp_result, 120, excludedIdentifiers) ? `幽门螺杆菌结果：${compactText(ocr.structured.hp_result, 120, excludedIdentifiers)}` : "",
      options.includeOcrNarrative && compactText(ocr.structured.original_recommendation, 500, excludedIdentifiers) ? `原始建议：${compactText(ocr.structured.original_recommendation, 500, excludedIdentifiers)}` : "",
    ].filter(Boolean).map((value, index) => factLine("OCR", index + 10, value));
    const clinicalFacts = (ocr.clinical_facts || []).slice(0, 8).map((fact, index) => {
      const values = [
        `实体=${compactText(fact.entity, 80, excludedIdentifiers)}`,
        `极性=${fact.polarity === "positive" ? "阳性" : fact.polarity === "negative" ? "否定" : "不确定"}`,
        fact.location ? `部位=${compactText(fact.location, 60, excludedIdentifiers)}` : "",
        fact.max_size_mm != null ? `最大径=${fact.max_size_mm}mm` : "",
        fact.count_value != null ? `数量=${fact.count_value}` : fact.count_text ? `数量=${compactText(fact.count_text, 40, excludedIdentifiers)}` : "",
        fact.disposition && fact.disposition !== "未提及" ? `处置=${compactText(fact.disposition, 40, excludedIdentifiers)}` : "",
        fact.pathology_status ? `病理=${pathologyLabels[fact.pathology_status]}` : "",
      ].filter(Boolean);
      return factLine("OCR", index + 30, values.join("；"));
    });
    const rules = ocr.matched_rules.length
      ? ocr.matched_rules.slice(0, 6).map((rule, index) => factLine("RULE", index + 1, `${compactText(rule, 180, excludedIdentifiers)}${ocr.matched_rule_ids[index] ? `（规则 ${compactText(ocr.matched_rule_ids[index], 80, excludedIdentifiers)}）` : ""}`))
      : [factLine("RULE", 1, "未命中明确规则。")];
    const suggestions = ocr.suggestions.length
      ? ocr.suggestions.slice(0, 6).map((suggestion, index) => factLine("RULE", index + 20, compactText(suggestion, 240, excludedIdentifiers)))
      : [factLine("RULE", 20, "本地规则未生成具体复核方向。")];
    sections.push([
      "【OCR结构化证据】",
      factLine("OCR", 1, "同次检查人工确认：已确认"),
      factLine("OCR", 2, `文字可信度：${typeof ocr.text_confidence === "number" ? `${(ocr.text_confidence * 100).toFixed(1)}%` : "未提供"}`),
      factLine("OCR", 3, `规则风险提示：${ocr.risk_level ? riskLabels[ocr.risk_level] : "未分级"}`),
      factLine("OCR", 4, `复核排序策略：${ocr.risk_profile?.policy?.version || "未标注版本"}；仅供内部验证和医生工作排序，不构成临床风险评分。`),
      factLine("OCR", 5, `病理状态：${ocr.pathology_status ? pathologyLabels[ocr.pathology_status] : "未提取"}`),
      factLine("OCR", 6, `幽门螺杆菌状态：${ocr.hp_status ? hpLabels[ocr.hp_status] : "未报告"}`),
      ...structured,
      "结构化临床事实（不含原文）：",
      ...(clinicalFacts.length ? clinicalFacts : [factLine("OCR", 30, "未提取到可发送的结构化事实。")]),
      "命中规则：",
      ...rules,
      "本地规则建议：",
      ...suggestions,
    ].join("\n"));
    }
  }

  const fusion = input.ocrFusionConfirmed ? input.fusionSummary : null;
  if (fusion) {
    const stateLabels = {
      aligned: "来源一致",
      mixed: "部分一致或证据不完整",
      conflict: "存在来源冲突",
      insufficient: "信息不足",
    } as const;
    let fusionFactIndex = 10;
    const appendGroup = (title: string, values: string[]) => values.length
      ? [title, ...values.slice(0, 8).map((value) => factLine("FUS", fusionFactIndex++, compactText(value, 500, excludedIdentifiers)))]
      : [];
    sections.push([
      "【本地多源融合结论】",
      factLine("FUS", 1, `融合状态：${stateLabels[fusion.state]}`),
      factLine("FUS", 2, `综合风险提示：${riskLabels[fusion.risk_level]}`),
      ...appendGroup("一致证据：", fusion.agreements),
      ...appendGroup("来源冲突：", fusion.conflicts),
      ...appendGroup("建议复核重点：", fusion.review_focus),
      ...appendGroup("信息缺口与能力边界：", fusion.missing_information),
    ].join("\n"));
  }

  if (options.includeDoctorNarrative) {
    const doctorLines = [
      compactText(input.doctorConclusion, 1_500, excludedIdentifiers) ? `医生复核结论（待整理）：${compactText(input.doctorConclusion, 1_500, excludedIdentifiers)}` : "",
      compactText(input.doctorNote, 1_500, excludedIdentifiers) ? `复核依据与随访建议（待整理）：${compactText(input.doctorNote, 1_500, excludedIdentifiers)}` : "",
      ...(input.doctorRecommendations || []).slice(0, 10).map((item, index) => compactText(item, 500, excludedIdentifiers) ? `随访建议 ${index + 1}（待整理）：${compactText(item, 500, excludedIdentifiers)}` : ""),
      compactText(input.doctorDispositionAdvice, 1_500, excludedIdentifiers) ? `处置与去向建议（待整理）：${compactText(input.doctorDispositionAdvice, 1_500, excludedIdentifiers)}` : "",
    ].filter(Boolean).map((value, index) => factLine("DOC", index + 1, value));
    if (doctorLines.length) sections.push(["【医生复核文字】", ...doctorLines].join("\n"));
  }

  const payload = sections.join("\n\n");
  if (payload.length <= options.maxChars) return payload;
  if (options.maxChars === MAX_OUTBOUND_CHARS) throw new Error("脱敏证据包超出安全长度上限，请减少医生自由文本后重试。");
  return `${payload.slice(0, options.maxChars - 24).trimEnd()}\n【摘要已按聊天限制截断】`;
}

/** Build the reviewable report-assist payload from deidentified structured evidence only. */
export function buildDeidentifiedCloudAiEvidence(input: CloudAiEvidenceInput): string {
  return buildCloudAiEvidence(input, {
    includeDoctorNarrative: false,
    includeOcrNarrative: false,
    maxChars: MAX_OUTBOUND_CHARS,
  });
}

/**
 * Build a short chat context containing model facts and structured OCR facts.
 * OCR narrative fields are intentionally excluded because they may preserve source wording.
 */
export function buildDeidentifiedMedicalAssistantContext(input: CloudAiEvidenceInput): string {
  return buildCloudAiEvidence(input, {
    includeDoctorNarrative: false,
    includeOcrNarrative: false,
    maxChars: MAX_ASSISTANT_CONTEXT_CHARS,
  });
}
