import type { OcrAnalysis } from "./local-api";

export type OcrClinicalConfidence = {
  clinicalUsable: boolean;
  adviceUsable: boolean;
  reasons: string[];
};

export function assessOcrClinicalConfidence(result: OcrAnalysis): OcrClinicalConfidence {
  const manuallyCorrected = result.source_mode === "reanalyze" || result.manual_corrected === true;
  const threshold = result.confidence_gate?.threshold ?? 0.65;
  const lowFields = result.confidence_gate?.low_confidence_fields || [];
  const textLayerOnly = Boolean(result.ocr_pages?.length) && result.ocr_pages!.every((page) => page.source === "text_layer");
  const trustedTextSource = manuallyCorrected || textLayerOnly;
  const criticalFields = [
    ["检查所见", result.structured.findings_text],
    ["诊断意见", result.structured.diagnosis_text],
  ] as const;
  const reasons: string[] = [];

  if (!result.structured.findings_text?.trim() && !result.structured.diagnosis_text?.trim()) {
    reasons.push("未提取到检查所见或诊断意见");
  }
  if (result.confidence_gate?.applied) reasons.push(result.confidence_gate.reason || "OCR 质量门控已触发");
  if (!trustedTextSource && result.text_confidence == null) reasons.push("机器 OCR 未返回整体文字可信度");
  if (!manuallyCorrected && result.text_confidence != null && result.text_confidence < threshold) reasons.push(`整体文字可信度低于 ${Math.round(threshold * 100)}%`);
  if (lowFields.some((field) => /diagnosis|findings|诊断|所见/i.test(field))) reasons.push("检查所见或诊断意见可信度不足");
  for (const [field, value] of criticalFields) {
    if (!value?.trim() || trustedTextSource) continue;
    const confidence = result.field_confidence?.[field];
    if (confidence == null) reasons.push(`${field}未返回字段可信度`);
    else if (confidence < threshold) reasons.push(`${field}可信度低于 ${Math.round(threshold * 100)}%`);
  }

  const clinicalUsable = reasons.length === 0;
  const recommendation = result.structured.original_recommendation?.trim();
  const recommendationConfidence = result.field_confidence?.原始建议;
  const adviceLow = lowFields.some((field) => /recommendation|advice|建议/i.test(field))
    || Boolean(recommendation && !trustedTextSource && (recommendationConfidence == null || recommendationConfidence < threshold));
  return {
    clinicalUsable,
    adviceUsable: clinicalUsable && !adviceLow,
    reasons: Array.from(new Set(reasons)),
  };
}
