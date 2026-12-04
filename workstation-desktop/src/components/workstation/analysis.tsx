import { AlertTriangle, Box, ClipboardCheck, Download, ExternalLink, FileText, FolderOpen, ListChecks, LockKeyhole, PanelRightClose, Plus, Save, ShieldCheck, Sparkles, Trash2, XCircle } from "lucide-react";
import type { KeyboardEvent, ReactNode } from "react";

import type { DoctorResult, DoctorStructuredLesion, EvidenceFusionSummary, HistoricalReportSummary, ImageAnalysis, ModelStatus, OcrAnalysis, ReportFormat, TrainingCandidate, VideoFindingSegment, VideoKeyframe, VideoKeyframeDecision, VideoKeyframeLabel, VideoKeyframeReview } from "../../lib/local-api";
import { buildImageReviewSummary, presentRisk, type WorkstationFinding } from "../../lib/analysis-presentation";
import { assessOcrClinicalConfidence } from "../../lib/ocr-confidence";
import { Button } from "../ui/button";
import { AnatomicLocationMap } from "./anatomic-location-map";
import { EmptyState, ErrorState, LoadingState, OfflineState } from "./states";

export type InspectorTab = "ai" | "doctor" | "case" | "report";
export type ServiceState = "offline" | "checking" | "ready" | "error";
export type LocalAnalysisState = "idle" | "preparing" | "running" | "completed" | "failed" | "cancelled";

export type LocalAnalysisView = {
  state: LocalAnalysisState;
  progress: number;
  message: string;
  result: ImageAnalysis | null;
  error: string | null;
  errorCode?: string | null;
};

export type LocalOcrView = {
  state: LocalAnalysisState;
  progress: number;
  message: string;
  result: OcrAnalysis | null;
  error: string | null;
};

type WorkflowKind = "image" | "ocr";

function WorkflowProgress({ kind, progress }: { kind: WorkflowKind; progress: number }) {
  const stages = kind === "image"
    ? [
      [15, "资料核验"],
      [30, "质量检查"],
      [52, "主模型"],
      [66, "息肉复核"],
      [79, "遮挡评估"],
      [87, "融合标注"],
    ] as const
    : [
      [15, "资料核验"],
      [34, "文字识别"],
      [92, "字段与规则"],
    ] as const;
  const bounded = Math.max(0, Math.min(100, progress));
  return <div className={`mt-2 grid gap-1.5 ${kind === "image" ? "grid-cols-3" : "grid-cols-3"}`} aria-label={kind === "image" ? "图像分析阶段" : "报告 OCR 阶段"}>
    {stages.map(([threshold, label], index) => {
      const nextThreshold = stages[index + 1]?.[0] ?? 100;
      const complete = bounded >= nextThreshold;
      const active = bounded >= threshold && bounded < nextThreshold;
      return <div key={label} className={`flex min-w-0 items-center gap-1 rounded-workstation border px-1.5 py-1 text-[10px] transition-workstation ${complete ? "border-confirmed/30 bg-confirmed/5 text-confirmed" : active ? "border-ai/45 bg-ai/10 text-ai" : "border-line bg-panel/60 text-subtle"}`}>
        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${complete ? "bg-confirmed" : active ? "animate-pulse bg-ai" : "bg-subtle"}`} />
        <span className="truncate">{label}</span>
      </div>;
    })}
  </div>;
}

export function AnalysisPanel({ tab, onTab, onCollapse, children }: { tab: InspectorTab; onTab: (value: InspectorTab) => void; onCollapse: () => void; children: ReactNode }) {
  const tabs: Array<[InspectorTab, string]> = [["ai", "AI 发现"], ["doctor", "医生复核"], ["case", "病例信息"], ["report", "报告草稿"]];
  const selectAdjacentTab = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const next = (index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    onTab(tabs[next][0]);
    document.getElementById(`analysis-tab-${tabs[next][0]}`)?.focus();
  };
  return <div className="flex h-full min-w-0 flex-col"><div className="flex items-center border-b border-line px-2 py-2"><Sparkles size={16} className="mr-2 text-ai" /><span className="text-sm font-semibold">分析与复核</span><Button className="ml-auto" size="icon" variant="ghost" title="收起分析面板" onClick={onCollapse}><PanelRightClose size={17} /></Button></div><div role="tablist" aria-label="分析与复核视图" className="flex border-b border-line px-2">{tabs.map(([key, label], index) => <button id={`analysis-tab-${key}`} role="tab" aria-selected={tab === key} aria-controls="analysis-tabpanel" tabIndex={tab === key ? 0 : -1} key={key} onKeyDown={(event) => selectAdjacentTab(event, index)} onClick={() => onTab(key)} className={`border-b-2 px-2 py-2 text-xs transition-workstation ${tab === key ? "border-ai text-ink" : "border-transparent text-muted hover:text-ink"}`}>{label}</button>)}</div><div id="analysis-tabpanel" role="tabpanel" aria-labelledby={`analysis-tab-${tab}`} className="min-h-0 flex-1 overflow-y-auto p-3">{children}</div></div>;
}

export function RiskBadge({ level }: { level: "低优先" | "中优先" | "高优先" }) { const style = level === "高优先" ? "border-critical/40 bg-critical/10 text-critical" : level === "中优先" ? "border-review/40 bg-review/10 text-review" : "border-ai/40 bg-ai/10 text-ai"; return <span className={`rounded-workstation border px-2 py-1 text-xs font-semibold ${style}`}>{level}</span>; }
export function ConfidenceIndicator({ value }: { value: number }) { return <div className="h-1.5 overflow-hidden rounded-full bg-canvas"><div className="h-full rounded-full bg-ai" style={{ width: `${value}%` }} /></div>; }

export function LesionResultItem({ finding, locatable = true, onClick }: { finding: WorkstationFinding; locatable?: boolean; onClick: () => void }) {
  const content = <><div className="flex items-center justify-between gap-2"><span className="text-sm font-medium">{finding.title}</span><span className="text-ai">{finding.confidenceLabel || `${finding.confidence}%`}</span></div><div className="mt-2 flex items-center justify-between gap-2"><RiskBadge level={finding.risk} /><span className="text-xs text-muted">{locatable ? "点击定位" : "历史证据摘要"}</span></div>{!finding.confidenceLabel ? <div className="mt-2"><ConfidenceIndicator value={finding.confidence} /></div> : null}{finding.evidence && <p className="mt-2 text-xs leading-5 text-subtle">依据：{finding.evidence}</p>}</>;
  return locatable
    ? <button onClick={onClick} className="w-full rounded-workstation border border-line bg-panel p-3 text-left transition-workstation hover:border-line-strong hover:bg-panel-float">{content}</button>
    : <div className="w-full rounded-workstation border border-line bg-panel p-3 text-left">{content}</div>;
}

function ImageResultSummary({ findings, status }: { findings: WorkstationFinding[]; status: ImageAnalysis["status"] }) {
  const summary = buildImageReviewSummary(findings, status);
  return <section data-result-summary="image" className="rounded-workstation border border-ai/35 bg-ai/5 p-3">
    <div className="flex items-start justify-between gap-3"><div><p className="flex items-center gap-2 text-sm font-semibold text-ink"><ListChecks size={15} className="text-ai" />AI 辅助结果摘要</p><p className="mt-1 text-xs leading-5 text-muted">{summary.headline}</p></div><RiskBadge level={summary.priority} /></div>
    <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 border-y border-line py-2 text-xs"><span className="text-subtle">提示类别 <strong className="ml-1 font-medium text-ink">{summary.categoryLabels.join("、")}</strong></span><span className="text-subtle">最高参考可信度 <strong className="ml-1 font-medium text-ink">{summary.maxConfidence == null ? "无" : `${summary.maxConfidence}%`}</strong></span><span className="text-subtle">证据模型 <strong className="ml-1 font-medium text-ink">{summary.supportingModelCount ? `${summary.supportingModelCount} 个` : "未形成提示"}</strong></span></div>
    <p className="mt-3 text-xs font-medium text-ink">建议复核方向</p><ul className="mt-2 space-y-2 text-xs leading-5 text-muted">{summary.reviewDirections.map((direction) => <li key={direction} className="border-l-2 border-ai/55 pl-2">{direction}</li>)}</ul>
  </section>;
}

function OcrResultSummary({ result }: { result: OcrAnalysis }) {
  const assessment = assessOcrClinicalConfidence(result);
  const priority = assessment.clinicalUsable && result.risk_level ? presentRisk(result.risk_level) : "中优先";
  const diagnosis = result.structured.diagnosis_text?.trim();
  const findingsText = result.structured.findings_text?.trim();
  const missingDiagnosis = !diagnosis;
  const missingFindings = !findingsText;
  const warnings = [
    ...(missingFindings ? ["未提取到检查所见"] : []),
    ...(missingDiagnosis ? ["未提取到诊断意见"] : []),
    ...assessment.reasons,
  ];
  return <section data-result-summary="ocr" className="rounded-workstation border border-ai/35 bg-ai/5 p-3">
    <div className="flex items-start justify-between gap-3"><p className="flex items-center gap-2 text-sm font-semibold text-ink"><ListChecks size={15} className="text-ai" />结构化辅助报告</p><RiskBadge level={priority} /></div>
    <div className="mt-3 grid gap-2 text-xs leading-5"><div><span className="text-subtle">检查所见</span><p className="text-ink">{findingsText || "未提取"}</p></div><div><span className="text-subtle">诊断意见</span><p className="text-ink">{diagnosis || "未提取"}</p></div></div>
    {warnings.length ? <div className="mt-3 flex items-start gap-2 rounded-workstation border border-review/35 bg-review/5 p-2 text-xs leading-5 text-review"><AlertTriangle className="mt-0.5 shrink-0" size={14} /><span>{warnings.join("；")}。请对照原报告核对并修订下方 OCR 原文，再重新分析。</span></div> : null}
    {!assessment.clinicalUsable ? <div className="mt-3 rounded-workstation border border-review/35 bg-review/5 p-2.5 text-xs leading-5 text-review"><p className="font-medium">疾病规则与临床事实候选未采用</p><p className="mt-1">关键OCR字段置信度不足，风险已转为人工复核。系统已隐藏由其触发的疾病规则、阳性事实和建议；请核对或修订 OCR 原文后重新分析。</p></div> : <>
      <div className="mt-3"><p className="text-xs font-medium text-ink">规则依据</p><div className="mt-2 flex flex-wrap gap-1">{result.matched_rules.length ? result.matched_rules.map((rule) => <span key={rule} className="rounded-workstation border border-ai/30 bg-ai/10 px-2 py-1 text-xs text-ai">{rule}</span>) : <span className="text-xs leading-5 text-subtle">未命中疾病场景规则，不能生成疾病特异性建议。</span>}</div></div>
      <div className="mt-3"><p className="text-xs font-medium text-ink">结构化复核建议</p>{assessment.adviceUsable && result.suggestions.length ? <ul className="mt-2 space-y-2 text-xs leading-5 text-muted">{result.suggestions.map((suggestion, index) => <li key={`${suggestion}-${index}`} className="border-l-2 border-ai/55 pl-2">{suggestion}</li>)}</ul> : <p className="mt-2 text-xs leading-5 text-subtle">{assessment.adviceUsable ? "请补充或修订“检查所见、诊断意见、原始建议”后重新分析；系统不会用通用模板冒充个体化建议。" : "原始建议可信度不足，本次未采用建议候选。请核对或修订原文后重新分析。"}</p>}</div>
    </>}
  </section>;
}

const clinicalSceneLabels: Record<string, string> = {
  tumor_like: "肿物/占位线索",
  bleeding: "出血线索",
  ulcer: "溃疡线索",
  polyp: "息肉线索",
  residue: "残渣或遮挡",
  erosion: "糜烂线索",
  inflammation: "黏膜炎症表现",
  barrett: "反流或 Barrett 线索",
  varices: "静脉曲张线索",
  hp_positive: "幽门螺杆菌线索",
};

const pathologyStatusLabels: Record<string, string> = {
  benign: "良性病理",
  low_grade: "低级别上皮内瘤变",
  high_grade: "高级别上皮内瘤变",
  malignant: "恶性病理",
  pending: "病理待回报",
  indeterminate: "病理结论不足",
  none: "无病理结果",
};

const hpStatusLabels: Record<string, string> = {
  positive: "阳性",
  negative: "阴性",
  uncertain: "结果不明确",
  not_reported: "未报告",
};

function ClinicalFactsSummary({ result }: { result: OcrAnalysis }) {
  const assessment = assessOcrClinicalConfidence(result);
  if (!assessment.clinicalUsable) return <section className="rounded-workstation border border-review/30 bg-review/5 p-3" data-clinical-facts-suppressed><p className="text-sm font-semibold text-review">临床事实候选未采用</p><p className="mt-1 text-xs leading-5 text-muted">关键字段可信度不足，系统不会展示或使用由当前 OCR 自动提取的阳性疾病事实。修订原文并重新分析后再生成。</p></section>;
  const facts = result.clinical_facts || [];
  const visibleFacts = facts.slice(0, 8);
  const pathologyLabel = result.pathology_status ? pathologyStatusLabels[result.pathology_status] : "未提取";
  const hpLabel = result.hp_status ? hpStatusLabels[result.hp_status] : "未报告";
  if (!facts.length && !result.pathology_status && (!result.hp_status || result.hp_status === "not_reported")) return null;

  const polarityView = (polarity: string) => polarity === "negative"
    ? { label: "否定", className: "border-line text-subtle" }
    : polarity === "uncertain"
      ? { label: "不确定", className: "border-review/40 text-review" }
      : { label: "阳性线索", className: "border-ai/35 text-ai" };

  return <section className="rounded-workstation border border-line bg-panel p-3" data-clinical-facts>
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div><p className="text-sm font-semibold text-ink">结构化临床事实</p><p className="mt-1 text-xs leading-5 text-subtle">阳性事实用于场景分层；不确定事实只触发人工复核，不按已确认病灶升级。</p></div>
      <span className="rounded-workstation border border-line px-2 py-1 text-[11px] text-muted">{facts.length} 条事实</span>
    </div>
    <div className="mt-3 grid grid-cols-2 gap-2 text-xs"><div className="border-l-2 border-ai/45 pl-2"><span className="text-subtle">病理状态</span><p className="mt-0.5 text-ink">{pathologyLabel}</p></div><div className="border-l-2 border-ai/45 pl-2"><span className="text-subtle">幽门螺杆菌</span><p className="mt-0.5 text-ink">{hpLabel}</p></div></div>
    {result.risk_profile?.policy ? <p className="mt-3 rounded-workstation border border-review/30 bg-review/5 px-2 py-1.5 text-[11px] leading-5 text-review">复核排序策略 {result.risk_profile.policy.version || "未标注版本"}：仅供内部验证和医生工作排序，不构成临床风险评分。</p> : null}
    {visibleFacts.length ? <div className="mt-3 divide-y divide-line border-y border-line">{visibleFacts.map((fact, index) => {
      const polarity = polarityView(fact.polarity);
      const count = fact.count_value != null ? `${fact.count_value} 个/枚` : fact.count_text || "";
      const details = [fact.location, count, fact.max_size_mm != null ? `${fact.max_size_mm} mm` : "", fact.disposition && fact.disposition !== "未提及" ? fact.disposition : ""].filter(Boolean);
      return <div key={`${fact.scene}-${fact.entity}-${index}`} className="py-2.5">
        <div className="flex flex-wrap items-center gap-1.5"><span className="text-xs font-medium text-ink">{clinicalSceneLabels[fact.scene] || fact.entity}</span><span className={`rounded-workstation border px-1.5 py-0.5 text-[10px] ${polarity.className}`}>{polarity.label}</span>{details.map((detail) => <span key={String(detail)} className="text-[11px] text-muted">{detail}</span>)}</div>
        {fact.evidence?.text ? <p className="mt-1 break-words text-[11px] leading-5 text-subtle">依据：{fact.evidence.text}</p> : null}
      </div>;
    })}</div> : <p className="mt-3 text-xs leading-5 text-subtle">未提取到可展示的临床实体，建议核对 OCR 原文。</p>}
    {result.advice_sections?.evidence?.length ? <div className="mt-3"><p className="text-xs font-medium text-ink">复核排序与建议依据</p>{result.advice_sections.evidence.slice(0, 4).map((item) => <p key={item} className="mt-1 border-l-2 border-ai/45 pl-2 text-[11px] leading-5 text-muted">{item}</p>)}</div> : null}
    {facts.length > visibleFacts.length ? <p className="mt-2 text-[11px] text-subtle">另有 {facts.length - visibleFacts.length} 条事实，请在导出的结构化报告中查看。</p> : null}
  </section>;
}

export function AiFindings({ findings, sourceMode, readOnly = false, serviceState, serviceMessage, analysis, onCheckService, onOpenLogs, onStart, onReselect, onStartTemporary, onCancel, onLocateFinding, notify }: { findings: WorkstationFinding[]; sourceMode: "prototype" | "local"; readOnly?: boolean; serviceState: ServiceState; serviceMessage: string; analysis: LocalAnalysisView; onCheckService: () => void; onOpenLogs: () => void; onStart: () => void; onReselect?: () => void; onStartTemporary?: () => void; onCancel: () => void; onLocateFinding?: (finding: WorkstationFinding) => void; notify: (message: string) => void }) {
  const local = sourceMode === "local";
  if (!local) return <PrototypeFindings findings={findings} serviceState={serviceState} onCheckService={onCheckService} onOpenLogs={onOpenLogs} notify={notify} />;

  const result = analysis.result;
  const canStart = !readOnly && serviceState === "ready" && !["preparing", "running"].includes(analysis.state);
  return <div className="space-y-3">
    <ServiceCard state={serviceState} message={serviceMessage} onCheck={onCheckService} onOpenLogs={onOpenLogs} />
    <section className="rounded-workstation border border-ai/30 bg-ai/5 p-3">
      <div className="flex items-center justify-between gap-2"><span className="text-sm font-semibold text-ink">本地内镜图像分析</span><span className="rounded-workstation border border-line px-2 py-1 text-xs text-subtle">{analysisLabel(analysis.state)}</span></div>
      <p className="mt-2 text-xs leading-5 text-muted">导入图片后会自动调用本机三模型并预填待确认草稿；也可使用下方按钮重新分析。图片与结果不会自动上传到互联网。</p>
      {["preparing", "running"].includes(analysis.state) && <div className="mt-3"><div className="flex justify-between gap-2 text-xs text-muted"><span className="min-w-0 flex-1">{analysis.message}</span><span className="shrink-0">{analysis.progress}%</span></div><ConfidenceIndicator value={analysis.progress} /><WorkflowProgress kind="image" progress={analysis.progress} /></div>}
      {analysis.state === "failed" && analysis.error && (analysis.errorCode === "SOURCE_ALREADY_BOUND"
        ? <section data-source-binding-conflict className="mt-3 rounded-workstation border border-review/40 bg-review/5 p-3">
            <div className="flex items-start gap-2"><AlertTriangle className="mt-0.5 shrink-0 text-review" size={17} /><div className="min-w-0"><p className="text-sm font-medium text-ink">该图片已绑定到另一份本地检查</p><p className="mt-1 text-xs leading-5 text-muted">这不表示当前病例已经完成或归档。为避免同一原始影像被误写入不同患者，系统暂停向当前病例保存。请从病例列表继续原检查，或导入本次检查的其他图片；也可只查看本次分析结果。</p>{onStartTemporary && <Button className="mt-3" size="compact" variant="quiet" disabled={serviceState !== "ready"} onClick={onStartTemporary}><Sparkles size={14} />仅查看本次分析（不写入病例）</Button>}</div></div>
          </section>
        : analysis.errorCode === "INVALID_LOCAL_FILE" && onReselect
          ? <section data-local-file-recovery className="mt-3 rounded-workstation border border-review/40 bg-review/5 p-3">
              <div className="flex items-start gap-2"><AlertTriangle className="mt-0.5 shrink-0 text-review" size={17} /><div className="min-w-0"><p className="text-sm font-medium text-ink">需要重新选择图片</p><p className="mt-1 text-xs leading-5 text-muted">{analysis.error}</p><Button className="mt-3" size="compact" variant="quiet" disabled={serviceState !== "ready"} onClick={onReselect}><FileText size={14} />重新选择并继续当前病例</Button></div></div>
            </section>
        : <div className="mt-3"><ErrorState title="本机分析未完成" detail={analysis.error} retryLabel={serviceState === "ready" ? "重新分析" : "检查本地服务"} onRetry={serviceState === "ready" ? onStart : onCheckService} /></div>)}
      {analysis.state === "cancelled" && <p className="mt-3 text-xs leading-5 text-review">本次任务已取消，未展示或保存其结果。</p>}
      <div className="mt-3 grid grid-cols-2 gap-2">
        <Button disabled={!canStart} onClick={onStart}><Sparkles size={15} />{analysis.state === "completed" ? "重新分析" : "开始分析"}</Button>
        <Button disabled={analysis.state !== "running"} variant="quiet" onClick={onCancel}><XCircle size={15} />取消任务</Button>
      </div>
    </section>
    {analysis.state === "completed" && result ? <><section className={`rounded-workstation border p-3 ${result.persistence?.stored ? "border-confirmed/30 bg-confirmed/5" : "border-review/35 bg-review/5"}`}><p className="text-sm font-semibold">本次分析已完成</p><p className="mt-1 text-xs leading-5 text-muted">结果已在下方按模型真实输出整理；不会根据颜色或随机数推测其他疾病。</p>{result.persistence?.stored ? <p className="mt-2 text-xs text-confirmed">{result.persistence.message}</p> : <p className="mt-2 text-xs leading-5 text-review">本次为临时分析：可查看标注与复核建议，但不会写入当前病例、不能保存医生复核或生成正式病例报告。</p>}</section><ImageResultSummary findings={findings} status={result.status} /></> : null}
    {analysis.state === "completed" && findings.length > 0 ? findings.map((finding) => <LesionResultItem key={finding.id} finding={finding} locatable={!readOnly && finding.box !== null && Boolean(onLocateFinding)} onClick={() => onLocateFinding?.(finding)} />) : null}
      {analysis.state === "completed" && result?.status === "no_clear_finding" ? <EmptyState title="未达到息肉或残渣提示阈值" detail="当前模型不负责判断溃疡、糜烂、出血、炎症或肿瘤等其他病变。请结合完整内镜过程、相邻帧、报告文字和医生复核。" /> : null}
      {analysis.state === "completed" && result?.status === "quality_insufficient" ? <EmptyState title="图像质量不足，当前不可判读" detail="请重新上传清晰、完整且无遮挡的内镜原图。本次未形成病灶判断，不能按‘未检出’或‘正常’解释。" /> : null}
    <ModelList models={result?.model_versions ?? []} />
    <p className="text-xs leading-5 text-subtle">{result?.notice || "AI结果仅供医生复核参考，不作为独立诊断结论。"}</p>
  </div>;
}

export function OcrFindings({ serviceState, serviceMessage, analysis, correctedText, readOnly = false, onCorrectedText, onCheckService, onOpenLogs, onRecognize, onReanalyze, onCancel }: { serviceState: ServiceState; serviceMessage: string; analysis: LocalOcrView; correctedText: string; readOnly?: boolean; onCorrectedText: (value: string) => void; onCheckService: () => void; onOpenLogs: () => void; onRecognize: () => void; onReanalyze: () => void; onCancel: () => void }) {
  const result = analysis.result;
  const busy = ["preparing", "running"].includes(analysis.state);
  const canRecognize = !readOnly && serviceState === "ready" && !busy;
  const canReanalyze = canRecognize && Boolean(correctedText.trim());
  const manualResult = result?.source_mode === "reanalyze" || result?.manual_corrected === true;
  const editorSource = result
    ? manualResult
      ? "当前文字来自人工修订；上方结构化结果不是机器 OCR 原始输出。"
      : "当前文字来自机器 OCR；可核对并修订后重新进行文字分析。"
    : correctedText.trim()
      ? "当前文字由人工输入或粘贴，可直接进行修订文字分析，不需要先成功识别。"
      : "尚无可用 OCR 文字；可直接粘贴报告内容继续分析。";
  return <div className="space-y-3">
    <ServiceCard state={serviceState} message={serviceMessage} onCheck={onCheckService} onOpenLogs={onOpenLogs} />
    <section className="rounded-workstation border border-ai/30 bg-ai/5 p-3">
      <div className="flex items-center justify-between gap-2"><span className="text-sm font-semibold text-ink">{readOnly ? "病例库 OCR 与结构化建议" : "本地报告 OCR 与结构化建议"}</span><span className="rounded-workstation border border-line px-2 py-1 text-xs text-subtle">{analysisLabel(analysis.state)}</span></div>
      <p className="mt-2 text-xs leading-5 text-muted">{readOnly ? "当前展示该病例已保存的 OCR 原始结果；历史记录保持只读。" : "导入报告后会自动 OCR、结构化并预填待确认草稿；报告不会送入内镜图像模型，识别文字可修订后重析。"}</p>
      {busy && <div className="mt-3"><div className="flex justify-between gap-2 text-xs text-muted"><span className="min-w-0 flex-1">{analysis.message}</span><span className="shrink-0">{analysis.progress}%</span></div><ConfidenceIndicator value={analysis.progress} /><WorkflowProgress kind="ocr" progress={analysis.progress} /></div>}
      {analysis.state === "failed" && analysis.error && <div className="mt-3"><ErrorState title="本机 OCR 未完成" detail={analysis.error} onRetry={serviceState === "ready" ? onRecognize : onCheckService} /></div>}
      {analysis.state === "cancelled" && <p className="mt-3 text-xs leading-5 text-review">本次 OCR 已取消，未展示或保存其结果。</p>}
      {!readOnly && <div className="mt-3 grid grid-cols-2 gap-2"><Button disabled={!canRecognize} onClick={onRecognize}><FileText size={15} />{result ? "重新识别" : "开始识别"}</Button><Button disabled={analysis.state !== "running"} variant="quiet" onClick={onCancel}><XCircle size={15} />取消任务</Button></div>}
    </section>
    {result && <>
      <section className={`rounded-workstation border p-3 ${manualResult ? "border-review/35 bg-review/5" : "border-confirmed/30 bg-confirmed/5"}`}><div className="flex flex-wrap items-center justify-between gap-2"><p className="text-sm font-semibold">{manualResult ? "人工修订文字分析已完成" : "机器 OCR 识别已完成"}</p><span className={`rounded-workstation border px-2 py-1 text-[11px] font-medium ${manualResult ? "border-review/40 text-review" : "border-confirmed/40 text-confirmed"}`}>来源：{manualResult ? "人工修订" : "机器 OCR"}</span></div><p className="mt-1 text-xs leading-5 text-muted">{manualResult ? "本次结构化字段和规则建议基于人工修订文字。" : result.text_confidence == null ? "未返回整体文字可信度；请医生核对原文。" : `文字识别参考可信度：${Math.round(result.text_confidence * 100)}%。`}</p>{result.persistence ? <p className={`mt-2 text-xs ${manualResult ? "text-review" : "text-confirmed"}`}>{result.persistence.message}</p> : <p className="mt-2 text-xs text-subtle">当前为未绑定病例的本机临时结果；建立病例后可保存至病例库。</p>}</section>
      <OcrResultSummary result={result} />
      <ClinicalFactsSummary result={result} />
      <AnatomicLocationMap result={result} />
      <section className="rounded-workstation border border-line bg-panel p-3"><p className="text-sm font-semibold">结构化报告字段</p><div className="mt-2 divide-y divide-line"><StructuredRow label="姓名" value={result.structured.patient_name} confidence={result.field_confidence?.姓名} /><StructuredRow label="年龄" value={result.structured.age} confidence={result.field_confidence?.年龄} /><StructuredRow label="检查项目" value={result.structured.exam_type} confidence={result.field_confidence?.检查项目} /><StructuredRow label="检查所见" value={result.structured.findings_text} confidence={result.field_confidence?.检查所见} /><StructuredRow label="诊断意见" value={result.structured.diagnosis_text} confidence={result.field_confidence?.诊断意见} /><StructuredRow label="病理结果" value={result.structured.pathology_result} confidence={result.field_confidence?.病理结果} /><StructuredRow label="幽门螺杆菌结果" value={result.structured.hp_result} confidence={result.field_confidence?.HP结果} /><StructuredRow label="原始建议" value={result.structured.original_recommendation} confidence={result.field_confidence?.原始建议} /></div></section>
      <p className="text-xs leading-5 text-subtle">{result.notice}</p>
    </>}
    {!result && analysis.state === "idle" ? <EmptyState title="等待自动识别" detail="导入报告图片或 PDF 后将自动开始 OCR；完成后会展示原文、结构化字段、规则建议和可编辑复核草稿。" /> : null}
    {(!readOnly || result) && <section className="rounded-workstation border border-line bg-panel p-3"><div className="flex items-center justify-between gap-2"><div className="flex min-w-0 items-center gap-2"><FileText size={15} className="shrink-0 text-ai" /><p className="text-sm font-semibold">{readOnly ? "报告文字" : "报告文字与人工修订"}</p></div><span className={`shrink-0 rounded-workstation border px-2 py-1 text-[11px] ${manualResult || (!result && correctedText.trim()) ? "border-review/35 text-review" : "border-line text-subtle"}`}>{manualResult || (!result && correctedText.trim()) ? "人工文字" : result ? "机器 OCR" : "待输入"}</span></div><p className="mt-1 text-xs leading-5 text-subtle">{editorSource}</p><textarea value={correctedText} readOnly={readOnly} onChange={(event) => onCorrectedText(event.target.value)} placeholder={readOnly ? undefined : "可粘贴检查报告文字，无需等待机器 OCR 成功"} className="mt-3 min-h-36 w-full resize-y rounded-workstation border border-line bg-panel-float p-2 font-mono text-xs leading-5 text-ink outline-none placeholder:text-subtle read-only:cursor-default read-only:text-muted" aria-label={readOnly ? "历史报告文字" : "报告文字修订"} />{!readOnly && <Button className="mt-2 w-full" variant="quiet" disabled={!canReanalyze} onClick={onReanalyze}>根据修订文字分析</Button>}</section>}
  </div>;
}

function StructuredRow({ label, value, confidence }: { label: string; value?: string | null; confidence?: number | null }) {
  const confidenceText = confidence == null ? "未返回" : `${Math.round(confidence * 100)}%`;
  const confidenceClass = confidence != null && confidence < 0.65 ? "text-review" : "text-subtle";
  return <div className="py-2"><div className="flex items-center justify-between gap-2"><p className="text-xs text-subtle">{label}</p><span className={`text-[11px] ${confidenceClass}`}>识别参考：{confidenceText}</span></div><p className="mt-1 text-xs leading-5 text-ink">{value?.trim() || "未提取"}</p></div>;
}

function PrototypeFindings({ findings, serviceState, onCheckService, onOpenLogs, notify }: { findings: WorkstationFinding[]; serviceState: ServiceState; onCheckService: () => void; onOpenLogs: () => void; notify: (message: string) => void }) {
  return <div className="space-y-3"><ServiceCard state={serviceState} message="预置病例仅用于界面视觉检查，不连接真实模型。" onCheck={onCheckService} onOpenLogs={onOpenLogs} /><section className="rounded-workstation border border-ai/30 bg-ai/5 p-3"><div className="flex items-center justify-between"><span className="text-sm font-semibold text-ink">AI 发现呈现原型</span><span className="rounded-workstation border border-line px-2 py-1 text-xs text-subtle">未连接模型</span></div><p className="mt-2 text-xs leading-5 text-muted">下列内容只用于验证病灶列表、置信度和风险展示，不属于当前病例，也不代表真实推理。</p></section><ImageResultSummary findings={findings} status={findings.length ? "completed" : "no_clear_finding"} />{findings.length > 0 ? findings.map((finding) => <LesionResultItem key={finding.id} finding={finding} locatable={false} onClick={() => undefined} />) : <EmptyState title="此病例资料没有预置关注区域" detail="真实 AI 接入后，这里只显示当前病例的本机推理结果。" />}<ModelList models={[]} /><p className="text-xs leading-5 text-subtle">AI结果仅供医生复核参考，不作为独立诊断结论。</p></div>;
}

function ServiceCard({ state, message, onCheck, onOpenLogs }: { state: ServiceState; message: string; onCheck: () => void; onOpenLogs: () => void }) {
  if (state === "checking") return <LoadingState title="正在检查本地分析服务" detail={message} />;
  if (state === "error") return <div className="space-y-2"><ErrorState title="本地分析服务不可用" detail={message} onRetry={onCheck} /><Button className="w-full" size="compact" variant="quiet" onClick={onOpenLogs}><FolderOpen size={15} />打开日志目录</Button></div>;
  if (state === "offline") return <div className="space-y-2"><OfflineState /><p className="text-xs text-muted">{message}</p><div className="grid grid-cols-2 gap-2"><Button size="compact" variant="quiet" onClick={onCheck}>检查本地服务</Button><Button size="compact" variant="quiet" onClick={onOpenLogs}><FolderOpen size={15} />打开日志</Button></div></div>;
  return <div className="rounded-workstation border border-confirmed/30 bg-confirmed/5 px-3 py-2 text-xs text-confirmed">本地分析服务已就绪。{message}</div>;
}

function ModelList({ models }: { models: ModelStatus[] }) {
  return <section className="rounded-workstation border border-line bg-panel p-3"><p className="text-xs font-medium text-muted">模型状态</p>{models.length > 0 ? <div className="mt-2 space-y-2 text-xs text-ink">{models.map((model) => <div key={`${model.name}-${model.version || ""}`} className="flex justify-between gap-2"><span className="truncate" title={model.name}>{model.name}</span><span className="shrink-0 text-subtle">{model.ready ? model.device.toUpperCase() : "未就绪"}</span></div>)}</div> : <p className="mt-2 text-xs leading-5 text-subtle">模型版本将在本次真实分析完成后显示；服务启动不会预加载模型。</p>}</section>;
}

function analysisLabel(state: LocalAnalysisState): string {
  return ({ idle: "待开始", preparing: "准备中", running: "分析中", completed: "已完成", failed: "未完成", cancelled: "已取消" })[state];
}

type StructuredReviewEditorProps = {
  doctorResult: DoctorResult;
  recommendations: string[];
  dispositionAdvice: string;
  structuredLesions: DoctorStructuredLesion[];
  disabled?: boolean;
  onDoctorResult: (value: DoctorResult) => void;
  onRecommendations: (value: string[]) => void;
  onDispositionAdvice: (value: string) => void;
  onStructuredLesions: (value: DoctorStructuredLesion[]) => void;
};

const emptyStructuredLesion = (): DoctorStructuredLesion => ({
  location: "",
  count: null,
  max_diameter: "",
  morphology_description: "",
  doctor_assessment: "",
  handling: "",
});

function StructuredReviewEditor({ doctorResult, recommendations, dispositionAdvice, structuredLesions, disabled = false, onDoctorResult, onRecommendations, onDispositionAdvice, onStructuredLesions }: StructuredReviewEditorProps) {
  const needsLesions = doctorResult === "true_polyp" || doctorResult === "uncertain";
  const recommendationText = recommendations.join(" ");
  const aiSuggestedHeadline = structuredLesions.length > 0 || /息肉/.test(recommendationText)
    ? "疑似息肉候选，建议医生优先核对"
    : /图像质量|质量不足|模糊|反光/.test(recommendationText)
      ? "当前影像质量受限，建议补充清晰资料后判断"
      : /残渣|泡沫|遮挡|清洁度/.test(recommendationText)
        ? "存在残渣、泡沫或遮挡提示，建议先复核检查质量"
        : "当前证据未形成明确息肉候选，仍需结合完整检查复核";
  const aiSuggestedDetail = structuredLesions.length > 0
    ? `系统已建立 ${structuredLesions.length} 个候选病灶草稿；部位、尺寸、形态和性质仍以医生核对为准。`
    : "该判断来自当前本地图像、OCR 或规则证据，不等同于医生最终结论。";
  const updateLesion = (index: number, change: Partial<DoctorStructuredLesion>) => onStructuredLesions(structuredLesions.map((lesion, lesionIndex) => lesionIndex === index ? { ...lesion, ...change } : lesion));
  return <section className="rounded-workstation border border-line bg-panel p-3">
    <div className="flex items-start justify-between gap-2"><div><p className="text-sm font-semibold text-ink">医生结构化复核</p><p className="mt-1 text-xs leading-5 text-muted">AI 只预填有证据支持的内容。部位、尺寸、形态和处置不明确时可以留空。</p></div><span className="shrink-0 rounded-workstation border border-line px-2 py-1 text-[10px] text-subtle">医生判断必填</span></div>
    <div role="status" className="mt-3 rounded-workstation border border-ai/45 bg-ai/5 p-3">
      <div className="flex items-center gap-2 text-xs font-semibold text-ai"><Sparkles size={15} />AI 初步判断</div>
      <p className="mt-2 text-sm font-semibold leading-5 text-ink">{aiSuggestedHeadline}</p>
      <p className="mt-1 text-xs leading-5 text-muted">{aiSuggestedDetail}</p>
    </div>
    <label className={`mt-3 block text-xs ${doctorResult === "not_documented" ? "text-review" : "text-muted"}`}>医生结果 <span className="text-critical">*</span>
      <select value={doctorResult} disabled={disabled} onChange={(event) => onDoctorResult(event.target.value as DoctorResult)} className={`mt-1 h-9 w-full rounded-workstation border bg-panel-float px-2 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-60 ${doctorResult === "not_documented" ? "border-review" : "border-line"}`}>
        <option value="not_documented" disabled>请选择医生最终结果</option>
        <option value="true_polyp">医生确认：息肉</option>
        <option value="no_abnormality">未见明确异常</option>
        <option value="false_positive">排除 AI 提示（误报）</option>
        <option value="uncertain">结果不确定</option>
      </select>
    </label>
    {needsLesions ? <div className="mt-3 space-y-2">
      <div className="flex items-center justify-between gap-2"><p className="text-xs font-medium text-ink">结构化病灶 <span className="text-critical">*</span></p><Button size="compact" variant="quiet" disabled={disabled || structuredLesions.length >= 100} onClick={() => onStructuredLesions([...structuredLesions, emptyStructuredLesion()])}><Plus size={14} />新增病灶</Button></div>
      {structuredLesions.length === 0 ? <p className="rounded-workstation border border-review/30 bg-review/5 p-2 text-xs leading-5 text-review">确认或不确定息肉时，至少记录一个候选病灶并填写医生判断；其他未知字段可留空。</p> : structuredLesions.map((lesion, index) => <div key={index} className="rounded-workstation border border-line bg-panel-float p-2.5">
        <div className="flex items-center justify-between"><p className="text-xs font-medium text-ink">病灶 {index + 1}</p><Button size="icon" variant="ghost" title={`删除病灶 ${index + 1}`} disabled={disabled} onClick={() => onStructuredLesions(structuredLesions.filter((_, lesionIndex) => lesionIndex !== index))}><Trash2 size={14} /></Button></div>
        <div className="mt-2 grid grid-cols-2 gap-2">
          <label className="text-[11px] text-muted">部位（选填）<input value={lesion.location} maxLength={200} disabled={disabled} onChange={(event) => updateLesion(index, { location: event.target.value })} placeholder="未评估，可留空" className="mt-1 h-8 w-full rounded-workstation border border-line bg-panel px-2 text-xs text-ink outline-none disabled:opacity-60" /></label>
          <label className="text-[11px] text-muted">数量（选填）<input type="number" min={1} max={100} value={lesion.count ?? ""} disabled={disabled} onChange={(event) => updateLesion(index, { count: event.target.value ? Number(event.target.value) : null })} placeholder="未评估，可留空" className="mt-1 h-8 w-full rounded-workstation border border-line bg-panel px-2 text-xs text-ink outline-none disabled:opacity-60" /></label>
          <label className="text-[11px] text-muted">最大径（选填）<input value={lesion.max_diameter} maxLength={100} disabled={disabled} onChange={(event) => updateLesion(index, { max_diameter: event.target.value })} placeholder="有标尺依据时填写" className="mt-1 h-8 w-full rounded-workstation border border-line bg-panel px-2 text-xs text-ink outline-none disabled:opacity-60" /></label>
          <label className="text-[11px] text-muted">形态（选填）<input value={lesion.morphology_description} maxLength={2000} disabled={disabled} onChange={(event) => updateLesion(index, { morphology_description: event.target.value })} placeholder="明确可见时填写" className="mt-1 h-8 w-full rounded-workstation border border-line bg-panel px-2 text-xs text-ink outline-none disabled:opacity-60" /></label>
        </div>
        <label className="mt-2 block text-[11px] text-muted">处置记录（选填）<input value={lesion.handling} maxLength={2000} disabled={disabled} onChange={(event) => updateLesion(index, { handling: event.target.value })} placeholder="实际发生处置后再填写" className="mt-1 h-8 w-full rounded-workstation border border-line bg-panel px-2 text-xs text-ink outline-none disabled:opacity-60" /></label>
        <label className="mt-2 block text-[11px] text-muted">医生判断 <span className="text-critical">*</span><input value={lesion.doctor_assessment} maxLength={2000} disabled={disabled} onChange={(event) => updateLesion(index, { doctor_assessment: event.target.value })} placeholder="确认、排除或说明仍不确定" className="mt-1 h-8 w-full rounded-workstation border border-line bg-panel px-2 text-xs text-ink outline-none disabled:opacity-60" /></label>
      </div>)}
    </div> : null}
    <div className="mt-3 space-y-2">
      <div className="flex items-center justify-between gap-2"><p className="text-xs text-muted">随访建议</p><Button size="compact" variant="ghost" disabled={disabled || recommendations.length >= 20} onClick={() => onRecommendations([...recommendations, ""])}><Plus size={14} />新增</Button></div>
      {recommendations.map((recommendation, index) => <div key={index} className="flex gap-1"><input value={recommendation} maxLength={2000} disabled={disabled} onChange={(event) => onRecommendations(recommendations.map((item, itemIndex) => itemIndex === index ? event.target.value : item))} placeholder={`建议 ${index + 1}`} className="h-8 min-w-0 flex-1 rounded-workstation border border-line bg-panel-float px-2 text-xs text-ink outline-none disabled:opacity-60" /><Button size="icon" variant="ghost" title={`删除建议 ${index + 1}`} disabled={disabled} onClick={() => onRecommendations(recommendations.filter((_, itemIndex) => itemIndex !== index))}><Trash2 size={14} /></Button></div>)}
      <label className="block text-xs text-muted">处置与去向建议<textarea value={dispositionAdvice} maxLength={5000} disabled={disabled} onChange={(event) => onDispositionAdvice(event.target.value)} placeholder="填写进一步处置、转诊或复查安排" className="mt-1 min-h-16 w-full resize-y rounded-workstation border border-line bg-panel-float p-2 text-xs leading-5 text-ink outline-none disabled:opacity-60" /></label>
    </div>
  </section>;
}

export function DoctorReviewPanel({ decision, note, reviewedBy, conclusion, doctorResult, recommendations, dispositionAdvice, structuredLesions, trainingCandidate = false, saving, disabled = false, readOnly = false, canPrefill = false, aiPrefilled = false, paidAiEnabled = false, aiGenerationBusy = false, aiGenerationProgress, aiGenerationMessage, aiGenerationResult, aiGenerationSource, aiGenerationCacheHit = false, aiGenerationError, aiGenerationAdopted = false, onPrefill, onDecision, onNote, onReviewedBy, onConclusion, onDoctorResult, onRecommendations, onDispositionAdvice, onStructuredLesions, onTrainingCandidate, onSave, notify }: { decision: string; note: string; reviewedBy: string; conclusion: string; doctorResult: DoctorResult; recommendations: string[]; dispositionAdvice: string; structuredLesions: DoctorStructuredLesion[]; trainingCandidate?: boolean; saving?: boolean; disabled?: boolean; readOnly?: boolean; canPrefill?: boolean; aiPrefilled?: boolean; paidAiEnabled?: boolean; aiGenerationBusy?: boolean; aiGenerationProgress?: number; aiGenerationMessage?: string; aiGenerationResult?: string; aiGenerationSource?: string; aiGenerationCacheHit?: boolean; aiGenerationError?: string; aiGenerationAdopted?: boolean; onPrefill?: () => void; onDecision: (value: string) => void; onNote: (value: string) => void; onReviewedBy: (value: string) => void; onConclusion: (value: string) => void; onDoctorResult: (value: DoctorResult) => void; onRecommendations: (value: string[]) => void; onDispositionAdvice: (value: string) => void; onStructuredLesions: (value: DoctorStructuredLesion[]) => void; onTrainingCandidate?: (value: boolean) => void; onSave: () => void; notify: (message: string) => void }) {
  const formDisabled = disabled || readOnly || Boolean(saving) || aiGenerationBusy;
  const progress = Math.max(0, Math.min(100, Math.round(aiGenerationProgress || 0)));
  return <div className="space-y-3"><section className={`rounded-workstation border p-3 ${aiPrefilled ? "border-ai/40 bg-ai/5" : "border-confirmed/30 bg-confirmed/5"}`}><div className="flex flex-wrap items-center justify-between gap-2"><div className="flex items-center gap-2 text-sm font-semibold"><ClipboardCheck size={16} className={aiPrefilled ? "text-ai" : "text-confirmed"} />{readOnly ? "医生复核记录" : "医生复核草稿"}</div>{aiPrefilled && !readOnly ? <span role="status" className="rounded-workstation border border-ai/35 bg-ai/10 px-2 py-1 text-[11px] font-medium text-ai">AI 已自动预填 · 待医生确认</span> : null}</div><p className="mt-1 text-xs leading-5 text-muted">{aiPrefilled && !readOnly ? "系统已按本地图像、OCR 与规则证据填好初判草稿。可调用 AI 进一步整理文字，所有字段仍由医生核对。" : "医生结论作为独立记录保存，不能覆盖 AI 原始结果或替代正式诊断。"}</p>{!readOnly ? <Button className="mt-3 w-full" size="compact" variant={paidAiEnabled ? "default" : "quiet"} disabled={formDisabled || !canPrefill} onClick={onPrefill}><Sparkles size={14} />{aiGenerationBusy ? `AI 正在整理 ${progress}%` : paidAiEnabled ? "AI 自动整理病例建议" : "配置 API 后生成智能草稿"}</Button> : null}{aiGenerationBusy ? <div className="mt-3" role="status" aria-live="polite"><div className="h-1.5 overflow-hidden rounded-full bg-panel-float"><div className="h-full rounded-full bg-ai transition-[width] duration-200" style={{ width: `${progress}%` }} /></div><p className="mt-2 text-[11px] leading-4 text-ai">{aiGenerationMessage || "正在整理脱敏病例证据并生成报告文字。"}</p></div> : null}{aiGenerationError && !aiGenerationBusy ? <div role="alert" className="mt-3 rounded-workstation border border-critical/35 bg-critical/5 p-2.5 text-xs leading-5 text-critical"><p className="font-medium">AI 整理未完成</p><p className="mt-1">{aiGenerationError}</p></div> : null}{aiGenerationResult && !aiGenerationBusy ? <div role="status" aria-live="polite" className="mt-3 rounded-workstation border border-ai/35 bg-ai/5 p-2.5"><div className="flex flex-wrap items-center justify-between gap-2"><p className="text-xs font-medium text-ai">{aiGenerationCacheHit ? "已复用本病例审计结果" : "AI 本次调用已完成"}</p><span className="rounded-workstation border border-ai/30 px-2 py-0.5 text-[10px] text-ai">{aiGenerationAdopted ? "已写入待确认草稿" : "待采用"}</span></div>{aiGenerationSource ? <p className="mt-1 text-[11px] text-muted">调用模型：{aiGenerationSource}</p> : null}<p className="mt-2 line-clamp-4 whitespace-pre-line text-xs leading-5 text-ink">{aiGenerationResult}</p><p className="mt-2 text-[11px] leading-4 text-subtle">{aiGenerationCacheHit ? "相同脱敏证据未重复请求外网，不会重复产生调用费用。" : "仅发送已确认的脱敏文字；图片、PDF、患者字段和 OCR 原文未上传。"}</p></div> : null}{!readOnly ? <p className="mt-2 text-[11px] leading-4 text-subtle">本地模板先组织图像、OCR、规则和已填写内容；AI 整理后自动写入待确认草稿。AI 不填写医生姓名，也不会自动确认或锁定报告。</p> : null}</section>{readOnly ? <div role="status" className="rounded-workstation border border-confirmed/35 bg-confirmed/5 p-3 text-xs leading-5 text-confirmed">该版本已完成本地确认，所有医生复核字段保持只读。如需修订，请建立后续更正版，不能覆盖本记录。</div> : null}{disabled && !readOnly ? <OfflineState /> : null}<label className="block text-xs text-muted">复核判断<select value={decision} disabled={formDisabled} onChange={(event) => onDecision(event.target.value)} className="mt-1 h-9 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50"><option value="pending">待确认</option><option value="confirmed">确认需进一步评估</option><option value="excluded">排除 AI 提示</option><option value="quality_insufficient">图像质量不足</option><option value="needs_more_data">需补充资料</option></select></label><label className="block text-xs text-muted">复核医生<input value={reviewedBy} disabled={formDisabled} onChange={(event) => onReviewedBy(event.target.value)} className="mt-1 h-9 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50" placeholder="请填写复核医生" /></label><label className="block text-xs text-muted">复核结论<textarea value={conclusion} disabled={formDisabled} onChange={(event) => onConclusion(event.target.value)} className="mt-1 min-h-20 w-full resize-y rounded-workstation border border-line bg-panel-float p-2 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50" placeholder="AI 分析完成后会自动预填；请由医生核对并修改" /></label><label className="block text-xs text-muted">复核依据<textarea value={note} disabled={formDisabled} onChange={(event) => onNote(event.target.value)} className="mt-1 min-h-24 w-full resize-y rounded-workstation border border-line bg-panel-float p-2 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50" placeholder="AI 将先填入可追溯依据；医生可补充影像、报告或病理依据" /></label><StructuredReviewEditor doctorResult={doctorResult} recommendations={recommendations} dispositionAdvice={dispositionAdvice} structuredLesions={structuredLesions} disabled={formDisabled} onDoctorResult={onDoctorResult} onRecommendations={onRecommendations} onDispositionAdvice={onDispositionAdvice} onStructuredLesions={onStructuredLesions} />{!readOnly && onTrainingCandidate ? <label className="flex items-start gap-2 rounded-workstation border border-line bg-panel p-3 text-xs leading-5 text-muted"><input className="mt-1" type="checkbox" checked={trainingCandidate} disabled={formDisabled || decision === "pending"} onChange={(event) => onTrainingCandidate(event.target.checked)} /><span>医生确认或纠错后加入训练候选库。候选仍需独立质控，不会自动训练或替换模型。</span></label> : null}{!readOnly ? <Button className="w-full" variant="default" disabled={formDisabled} onClick={onSave}><ShieldCheck size={15} />{saving ? "正在保存" : "保存复核草稿"}</Button> : null}<p className="text-xs leading-5 text-subtle">AI结果仅供医生复核参考，不作为独立诊断结论。</p></div>;
}

export function VideoKeyframeReviewPanel({ keyframe, segment = null, label, decision, note, reviewedBy, trainingCandidate, saving, disabled = false, caseBound, reviews, onLabel, onDecision, onNote, onReviewedBy, onTrainingCandidate, onCreateCase, onSave }: { keyframe: VideoKeyframe | null; segment?: VideoFindingSegment | null; label: VideoKeyframeLabel; decision: VideoKeyframeDecision; note: string; reviewedBy: string; trainingCandidate: boolean; saving: boolean; disabled?: boolean; caseBound: boolean; reviews: VideoKeyframeReview[]; onLabel: (value: VideoKeyframeLabel) => void; onDecision: (value: VideoKeyframeDecision) => void; onNote: (value: string) => void; onReviewedBy: (value: string) => void; onTrainingCandidate: (value: boolean) => void; onCreateCase: () => void; onSave: () => void }) {
  if (!keyframe && !segment) return <EmptyState title="选择一个视频关键帧或 AI 片段" detail="在底部时间轴点击关键帧或 AI 疑似片段后，可记录医生判断并按需加入训练候选库。" />;
  return <div className="space-y-3">
    {keyframe ? <section className="overflow-hidden rounded-workstation border border-line bg-panel"><img className="aspect-video w-full object-contain bg-canvas" src={`data:image/jpeg;base64,${keyframe.thumbnail_jpeg_base64}`} alt={`第 ${keyframe.frame_index} 帧复核缩略图`} /><div className="flex justify-between px-3 py-2 text-xs text-muted"><span>第 {keyframe.frame_index} 帧</span><span>{formatVideoReviewTime(keyframe.timestamp_ms)}</span></div></section> : segment ? <section className="rounded-workstation border border-ai/35 bg-ai/5 p-3"><div className="flex items-center justify-between gap-3"><div><p className="text-sm font-semibold text-ink">AI 视频疑似片段</p><p className="mt-1 text-xs text-muted">{segment.label} · {formatVideoReviewTime(segment.start_ms)} 至 {formatVideoReviewTime(segment.end_ms)}</p></div><span className="rounded-workstation border border-ai/35 px-2 py-1 text-xs font-medium text-ai">{Math.round(segment.confidence * 100)}%</span></div><p className="mt-2 text-xs leading-5 text-muted">中央播放器已定位到代表帧。保存后将生成独立医生复核记录，AI 原始结果保持不变。</p></section> : null}
    {disabled ? <OfflineState /> : null}
    {!caseBound ? <section className="rounded-workstation border border-review/30 bg-review/5 p-3"><p className="text-sm font-medium text-ink">先建立本地病例</p><p className="mt-1 text-xs leading-5 text-muted">视频本体不会写入数据库；病例库只保存关键帧位置、证据哈希和医生复核内容。</p><Button className="mt-3 w-full" variant="quiet" disabled={disabled} onClick={onCreateCase}>建立病例并继续</Button></section> : <>
      <label className="block text-xs text-muted">关键帧标签<select value={label} disabled={disabled || saving} onChange={(event) => onLabel(event.target.value as VideoKeyframeLabel)} className="mt-1 h-9 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50"><option value="normal">未见明确异常</option><option value="suspected_polyp">疑似息肉</option><option value="residue_or_occlusion">残渣或遮挡</option><option value="quality_insufficient">图像质量不足</option><option value="other">其他关注</option></select></label>
      <label className="block text-xs text-muted">医生判断<select value={decision} disabled={disabled || saving} onChange={(event) => onDecision(event.target.value as VideoKeyframeDecision)} className="mt-1 h-9 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50"><option value="pending">待进一步确认</option><option value="confirmed">医生确认</option><option value="excluded">医生排除</option></select></label>
      <label className="block text-xs text-muted">复核医生<input value={reviewedBy} disabled={disabled || saving} onChange={(event) => onReviewedBy(event.target.value)} className="mt-1 h-9 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50" placeholder="请填写复核医生" /></label>
      <label className="block text-xs text-muted">复核说明<textarea value={note} disabled={disabled || saving} onChange={(event) => onNote(event.target.value)} className="mt-1 min-h-24 w-full resize-y rounded-workstation border border-line bg-panel-float p-2 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50" placeholder="记录可见表现、质量问题或排除依据" /></label>
      <label className="flex items-start gap-2 rounded-workstation border border-line bg-panel p-3 text-xs leading-5 text-muted"><input className="mt-1" type="checkbox" checked={trainingCandidate} disabled={disabled || saving} onChange={(event) => onTrainingCandidate(event.target.checked)} /><span>加入训练候选库。该标记只记录候选，不会自动训练或替换模型。</span></label>
      <Button className="w-full" disabled={disabled || saving} onClick={onSave}><ShieldCheck size={15} />{saving ? "正在保存" : "保存关键帧复核"}</Button>
    </>}
    {reviews.length ? <section className="rounded-workstation border border-line bg-panel p-3"><p className="text-xs font-medium text-muted">本病例已保存 {reviews.length} 条关键帧复核</p><div className="mt-2 space-y-1 text-xs text-subtle">{reviews.slice(-4).reverse().map((review) => <p key={review.keyframe_review_id}>第 {review.frame_index} 帧 · {videoReviewLabel(review.label)} · {review.reviewed_by}</p>)}</div></section> : null}
    <p className="text-xs leading-5 text-subtle">AI结果仅供医生复核参考，不作为独立诊断结论。</p>
  </div>;
}

export function VideoKeyframeReviewHistory({ reviews }: { reviews: VideoKeyframeReview[] }) {
  return <div className="space-y-3"><section className="rounded-workstation border border-confirmed/30 bg-confirmed/5 p-3"><p className="text-sm font-semibold text-ink">视频关键帧医生复核</p><p className="mt-1 text-xs leading-5 text-muted">这些是病例库中通过完整性校验的医生记录，不代表整段视频已经由 AI 分析。</p></section>{[...reviews].reverse().map((review) => <section key={review.keyframe_review_id} className="rounded-workstation border border-line bg-panel p-3"><div className="flex items-center justify-between gap-2"><p className="text-sm font-medium text-ink">第 {review.frame_index} 帧 · {formatVideoReviewTime(review.timestamp_ms)}</p><span className="rounded-workstation border border-line px-2 py-1 text-xs text-muted">{review.decision === "confirmed" ? "医生确认" : review.decision === "excluded" ? "医生排除" : "待确认"}</span></div><p className="mt-2 text-xs text-ai">{videoReviewLabel(review.label)}</p><p className="mt-2 text-xs leading-5 text-muted">{review.note}</p><p className="mt-2 text-[11px] text-subtle">复核医生：{review.reviewed_by}{review.training_candidate ? " · 已标记训练候选" : ""}</p></section>)}<p className="text-xs leading-5 text-subtle">AI结果仅供医生复核参考，不作为独立诊断结论。</p></div>;
}

export function TrainingCandidatePanel({ candidates, qcBy, qcNote, datasetVersion, busyCandidateId, exporting, disabled = false, onQcBy, onQcNote, onDatasetVersion, onReview, onExport }: { candidates: TrainingCandidate[]; qcBy: string; qcNote: string; datasetVersion: string; busyCandidateId: string | null; exporting: boolean; disabled?: boolean; onQcBy: (value: string) => void; onQcNote: (value: string) => void; onDatasetVersion: (value: string) => void; onReview: (candidateId: string, status: "approved" | "rejected") => void; onExport: () => void }) {
  const pending = candidates.filter((candidate) => candidate.qc_status === "pending");
  const approvedForVersion = candidates.filter((candidate) => candidate.qc_status === "approved" && candidate.dataset_version === datasetVersion);
  return <section className="mt-3 rounded-workstation border border-line bg-panel p-3">
    <div className="flex items-start justify-between gap-3"><div><p className="text-sm font-semibold text-ink">训练候选质控</p><p className="mt-1 text-xs leading-5 text-muted">医生标记只会进入待质控队列。批准后仍需脱敏和独立验证，软件不会自动训练或替换模型。</p></div><span className="shrink-0 rounded-workstation border border-review/40 bg-review/10 px-2 py-1 text-[11px] text-review">待质控 {pending.length}</span></div>
    {candidates.length ? <div className="mt-3 space-y-2">{candidates.map((candidate) => <div key={candidate.candidate_id} className="rounded-workstation border border-line bg-panel-float p-2.5"><div className="flex items-center justify-between gap-2"><p className="truncate text-xs font-medium text-ink">{videoReviewLabel(candidate.label as VideoKeyframeLabel)} · {candidate.doctor_decision === "confirmed" ? "医生确认" : candidate.doctor_decision === "excluded" ? "医生排除" : "待确认"}</p><span className={`shrink-0 text-[11px] ${candidate.qc_status === "approved" ? "text-confirmed" : candidate.qc_status === "rejected" ? "text-subtle" : "text-review"}`}>{candidate.qc_status === "approved" ? `已批准 · ${candidate.dataset_version}` : candidate.qc_status === "rejected" ? "已拒绝" : "待质控"}</span></div>{candidate.qc_status !== "pending" ? <p className="mt-1 text-[11px] leading-4 text-muted">{candidate.qc_by}：{candidate.qc_note}</p> : <div className="mt-2 grid grid-cols-2 gap-2"><Button size="compact" variant="quiet" disabled={disabled || Boolean(busyCandidateId) || !qcBy.trim() || !qcNote.trim() || !datasetVersion.trim()} onClick={() => onReview(candidate.candidate_id, "approved")}><ShieldCheck size={14} />{busyCandidateId === candidate.candidate_id ? "处理中" : "批准"}</Button><Button size="compact" variant="ghost" disabled={disabled || Boolean(busyCandidateId) || !qcBy.trim() || !qcNote.trim()} onClick={() => onReview(candidate.candidate_id, "rejected")}><XCircle size={14} />拒绝</Button></div>}</div>)}</div> : <p className="mt-3 text-xs text-subtle">当前病例暂无训练候选。保存关键帧复核时勾选后才会进入这里。</p>}
    <div className="mt-3 grid grid-cols-2 gap-2"><label className="text-xs text-muted">质控人员<input value={qcBy} disabled={disabled || Boolean(busyCandidateId) || exporting} onChange={(event) => onQcBy(event.target.value)} placeholder="姓名或工号" className="mt-1 h-9 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none disabled:opacity-50" /></label><label className="text-xs text-muted">数据集版本<input value={datasetVersion} disabled={disabled || Boolean(busyCandidateId) || exporting} onChange={(event) => onDatasetVersion(event.target.value)} placeholder="例如 dataset-v1" className="mt-1 h-9 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none disabled:opacity-50" /></label></div>
    <label className="mt-2 block text-xs text-muted">质控依据<textarea value={qcNote} disabled={disabled || Boolean(busyCandidateId) || exporting} onChange={(event) => onQcNote(event.target.value)} placeholder="记录标签核对、图像质量和排除依据" className="mt-1 min-h-20 w-full resize-y rounded-workstation border border-line bg-panel-float p-2 text-sm text-ink outline-none disabled:opacity-50" /></label>
    <Button className="mt-2 w-full" size="compact" variant="quiet" disabled={disabled || exporting || !qcBy.trim() || !datasetVersion.trim() || approvedForVersion.length === 0} onClick={onExport}><Download size={14} />{exporting ? "正在生成清单" : `导出本版本候选清单 (${approvedForVersion.length})`}</Button>
  </section>;
}

function formatVideoReviewTime(milliseconds: number): string {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000));
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function videoReviewLabel(value: VideoKeyframeLabel): string {
  return ({ normal: "未见明确异常", suspected_polyp: "疑似息肉", residue_or_occlusion: "残渣或遮挡", quality_insufficient: "质量不足", other: "其他关注" })[value];
}

export function CaseInfo({ patient, examId, exam, date, localPreview = false, caseReady = false, sourceKind = "image", reconstructionMessage, reconstructionActionLabel = "打开视频相对空间地图（研究辅助）", integrityNotices = [], onCreateCase, onOpenReconstruction, onOpenCaseMedia }: { patient: string; examId: string; exam: string; date: string; localPreview?: boolean; caseReady?: boolean; sourceKind?: "image" | "video" | "report" | "history"; reconstructionMessage?: string; reconstructionActionLabel?: string; integrityNotices?: string[]; onCreateCase?: () => void; onOpenReconstruction?: () => void; onOpenCaseMedia?: () => void }) {
  const unbound = localPreview && examId === "LOCAL-PREVIEW";
  const importedLabel = sourceKind === "history" ? "本地历史病例 · 已从 SQLite 读取" : sourceKind === "video" ? "本地检查视频 · 仅阅片，尚未写入病例库或调用 AI" : sourceKind === "report" ? "本地导入报告 · 将自动 OCR 并预填草稿" : "本地导入图片 · 将自动分析并预填草稿";
  return <div className="space-y-3 text-sm"><InfoRow label="患者标识" value={unbound ? patient : `${patient}（脱敏）`} /><InfoRow label="检查编号" value={unbound ? "尚未建立本地病例" : examId} /><InfoRow label="检查类型" value={exam} /><InfoRow label="检查日期" value={date} /><InfoRow label="资料状态" value={unbound ? importedLabel : localPreview ? "本地病例已建立 · 后续分析或关键帧复核将写入本机病例库" : caseReady ? "本地病例已建立 · 等待导入检查资料" : "尚未选择本地病例"} />{!unbound && localPreview && onOpenCaseMedia ? <section className="rounded-workstation border border-ai/25 bg-ai/5 p-3"><div className="flex items-start gap-2"><FolderOpen className="mt-0.5 shrink-0 text-ai" size={16} /><div className="min-w-0 flex-1"><p className="text-xs font-medium text-ink">本地病例资料</p><p className="mt-1 text-xs leading-5 text-muted">原图、报告、正式报告与 AI 结果摘要按检查编号归档在本机。</p></div></div><Button className="mt-3 w-full" size="compact" variant="quiet" onClick={onOpenCaseMedia}><FolderOpen size={14} />打开资料夹</Button></section> : null}{reconstructionMessage ? <section className="rounded-workstation border border-line bg-panel p-3"><div className="flex items-start gap-2"><Box className="mt-0.5 shrink-0 text-ai" size={16} /><div className="min-w-0 flex-1"><p className="text-xs text-subtle">{sourceKind === "image" ? "单图空间预览" : "视频相对空间地图（研究辅助）"}</p><p className="mt-1 text-xs leading-5 text-ink">{reconstructionMessage}</p></div></div>{onOpenReconstruction ? <Button className="mt-3 w-full" size="compact" variant="quiet" onClick={onOpenReconstruction}>{reconstructionActionLabel}</Button> : null}</section> : null}{integrityNotices.map((notice) => <section key={notice} className="rounded-workstation border border-review/30 bg-review/5 p-3 text-xs leading-5 text-review">{notice}</section>)}{unbound && onCreateCase ? <section className="rounded-workstation border border-review/30 bg-review/5 p-3"><p className="text-sm font-medium">建立本地病例后可保存</p><p className="mt-1 text-xs leading-5 text-muted">创建病例需要手动填写检查编号和患者标识；软件不会从文件名猜测身份信息。{sourceKind === "video" ? "视频本体不会写入病例库。" : ""}</p><Button className="mt-3 w-full" variant="quiet" onClick={onCreateCase}>建立本地病例</Button></section> : null}</div>;
}
function InfoRow({ label, value }: { label: string; value: string }) { return <div className="rounded-workstation border border-line bg-panel p-3"><p className="text-xs text-subtle">{label}</p><p className="mt-1 text-sm text-ink">{value}</p></div>; }

function FusionSummaryView({ summary }: { summary: EvidenceFusionSummary }) {
  const stateLabel = { aligned: "来源一致", mixed: "部分一致", conflict: "存在冲突", insufficient: "信息不足" }[summary.state];
  const riskLabel = { low: "低", review: "待复核", high: "高" }[summary.risk_level];
  const tone = summary.state === "conflict" ? "text-critical border-critical/30" : summary.state === "aligned" ? "text-confirmed border-confirmed/30" : "text-review border-review/30";
  const groups: Array<[string, string[]]> = [
    ["一致证据", summary.agreements],
    ["来源冲突", summary.conflicts],
    ["复核重点", summary.review_focus],
    ["信息缺口与能力边界", summary.missing_information],
  ];
  return <div className="mt-3 border-t border-line pt-3">
    <div className="flex items-center justify-between gap-2"><p className="text-xs font-semibold text-ink">本地多源证据核对</p><span className={`rounded-workstation border px-2 py-0.5 text-[10px] ${tone}`}>{stateLabel} · 风险{riskLabel}</span></div>
    <div className="mt-2 space-y-2">{groups.map(([label, items]) => items.length ? <div key={label}><p className="text-[11px] font-medium text-muted">{label}</p><ul className="mt-1 space-y-1">{items.map((item) => <li key={`${label}-${item}`} className="text-[11px] leading-4 text-ink">{item}</li>)}</ul></div> : null)}</div>
    <p className="mt-2 text-[10px] leading-4 text-subtle">{summary.notice}</p>
  </div>;
}

export function ReportEditor({ canGenerate, decision, decisionReady, structuredReviewComplete, serviceReady = true, analysisBusy, generating, saving, signing, format, hasReport, hasDraft, reports, historicalReportLoadingId, hasImageAiRun, hasOcrDocument, fusionConfirmed, fusionSummary, fusionConfirming, reviewStatus, reviewRevision, reviewSaved, reviewSynchronized, hasReviewSource, reviewedBy, conclusion, evidence, doctorResult, recommendations, dispositionAdvice, structuredLesions, aiAssistEnabled, aiAssistReady, aiAssistBusy, aiAssistRestoring, aiAssistProgress, aiAssistDraft, aiAssistSource, aiAssistRequestId, aiAssistAdopted, aiAssistMessage, aiAssistError, aiAssistWarnings = [], aiAssistContextChanged = false, onDecision, onReviewedBy, onConclusion, onEvidence, onDoctorResult, onRecommendations, onDispositionAdvice, onStructuredLesions, onAiAssist, onApplyAiDraft, onRejectAiDraft, onSaveReview, onSignReview, onConfirmFusion, onOpenHistoricalReport, onFormat, onGenerate, onDownload, onDownloadDraft, onOpenReview }: { canGenerate: boolean; decision: string; decisionReady: boolean; structuredReviewComplete: boolean; serviceReady?: boolean; analysisBusy: boolean; generating: boolean; saving: boolean; signing: boolean; format: ReportFormat; hasReport: boolean; hasDraft: boolean; reports: HistoricalReportSummary[]; historicalReportLoadingId: string | null; hasImageAiRun: boolean; hasOcrDocument: boolean; fusionConfirmed: boolean; fusionSummary?: EvidenceFusionSummary; fusionConfirming: boolean; reviewStatus?: "draft" | "signed"; reviewRevision?: number; reviewSaved: boolean; reviewSynchronized: boolean; hasReviewSource: boolean; reviewedBy: string; conclusion: string; evidence: string; doctorResult: DoctorResult; recommendations: string[]; dispositionAdvice: string; structuredLesions: DoctorStructuredLesion[]; aiAssistEnabled: boolean; aiAssistReady: boolean; aiAssistBusy: boolean; aiAssistRestoring: boolean; aiAssistProgress?: { progress: number; message: string } | null; aiAssistDraft: string; aiAssistSource?: string; aiAssistRequestId?: string; aiAssistAdopted: boolean; aiAssistMessage: string; aiAssistError?: string; aiAssistWarnings?: Array<{ field: string; reason: string }>; aiAssistContextChanged?: boolean; onDecision: (value: string) => void; onReviewedBy: (value: string) => void; onConclusion: (value: string) => void; onEvidence: (value: string) => void; onDoctorResult: (value: DoctorResult) => void; onRecommendations: (value: string[]) => void; onDispositionAdvice: (value: string) => void; onStructuredLesions: (value: DoctorStructuredLesion[]) => void; onAiAssist: () => void; onApplyAiDraft: () => void; onRejectAiDraft: () => void; onSaveReview: () => void; onSignReview: () => void; onConfirmFusion: () => void; onOpenHistoricalReport: (report: HistoricalReportSummary) => void; onFormat: (value: ReportFormat) => void; onGenerate: () => void; onDownload: () => void; onDownloadDraft: () => void; onOpenReview: () => void }) {
  // Reading a cached AI draft is background work. Disabling controlled doctor
  // fields here makes WebView2 drop the caret while the clinician is typing.
  const busy = generating || saving || signing || fusionConfirming || aiAssistBusy;
  const aiAssistControlBusy = busy || aiAssistRestoring;
  const signed = reviewStatus === "signed";
  const saveBlockedMessage = !serviceReady
    ? "下一步：恢复本地服务连接后保存草稿。"
    : busy
      ? "当前操作完成后即可继续保存。"
      : hasReviewSource && !reviewSynchronized
        ? "病例库复核版本与当前表单不一致，请从病例列表显式重新读取。"
        : !reviewedBy.trim() || !conclusion.trim() || !evidence.trim()
          ? "下一步：填写复核医生、医生复核结论和复核依据。"
          : "";
  const signBlockedMessage = !serviceReady
    ? "下一步：恢复本地服务连接。"
    : !hasReviewSource
      ? "下一步：先完成一次可追溯的图像分析、报告 OCR 或视频关键帧复核。"
    : busy
      ? "当前操作完成后再进行本地确认。"
      : hasReviewSource && !reviewSynchronized
        ? "病例库中已有不同复核版本。当前表单已标记为未同步，不能保存或确认；请从病例列表显式重新读取。"
        : !reviewSaved
          ? "下一步：先保存当前屏幕中的复核草稿。"
          : !decisionReady
            ? "下一步：将医生判断从“待确认”改为明确结论。"
            : !structuredReviewComplete
              ? "下一步：明确医生结果、补全所需病灶，并至少填写一条随访建议或处置与去向建议。"
              : "";
  const generationBlockedReasons = [
    !serviceReady ? "本地服务未就绪。" : "",
    !hasReviewSource ? "当前病例尚无可追溯的图像、OCR 或视频复核来源。" : "",
    analysisBusy ? "病例图像或 OCR 分析仍在进行中。" : "",
    hasReviewSource && !reviewSynchronized ? "当前可见表单与病例库复核版本未同步，请先显式重新读取病例。" : "",
    !reviewSaved ? "当前可见复核表单尚未保存，或保存后又发生了修改。" : "",
    reviewStatus !== "signed" ? "当前复核版本尚未完成本地确认。" : "",
    !decisionReady ? "医生判断仍为待确认。" : "",
    !structuredReviewComplete ? "结构化医生结果、病灶信息或随访处置建议尚未补全。" : "",
    hasOcrDocument && !fusionConfirmed ? "当前病例含 OCR 报告，但图像与报告关联尚未确认。" : "",
  ].filter(Boolean);
  return <div className="space-y-3">
    <section className="rounded-workstation border border-line bg-panel p-3">
      <div className="flex items-center justify-between gap-2"><p className="text-sm font-semibold">医生复核报告</p><span className={`rounded-workstation border px-2 py-1 text-[11px] ${signed ? "border-confirmed/40 bg-confirmed/10 text-confirmed" : "border-review/40 bg-review/10 text-review"}`}>{signed ? `已本地确认 · 第 ${reviewRevision || 1} 版` : reviewStatus === "draft" ? `草稿 · 第 ${reviewRevision || 1} 版` : "尚未保存"}</span></div>
      <p className="mt-1 text-xs leading-5 text-muted">在这里完成报告核心文字。AI 原始结果保持只读；保存和本地确认都会新增可追溯版本。</p>
      {signed ? <div role="status" className="mt-3 rounded-workstation border border-confirmed/35 bg-confirmed/5 p-2.5 text-xs leading-5 text-confirmed">该版本已完成本地确认，以下字段持续保持只读。如需修订，请建立后续更正版，不能覆盖本记录。</div> : null}
      {hasReviewSource && !reviewSynchronized ? <div role="alert" className="mt-3 rounded-workstation border border-critical/35 bg-critical/5 p-2.5 text-xs leading-5 text-critical">病例库后台刷新到了不同的复核版本；当前屏幕仍显示原表单，已阻止保存和本地确认。请从病例列表显式重新读取。</div> : null}
      <label className={`mt-3 block text-xs ${decisionReady ? "text-muted" : "text-review"}`}>复核判断 <span className="text-critical">*</span><select value={decision} disabled={signed || busy} onChange={(event) => onDecision(event.target.value)} className={`mt-1 h-9 w-full rounded-workstation border bg-panel-float px-2 text-sm text-ink outline-none disabled:opacity-60 ${decisionReady ? "border-line" : "border-review"}`}><option value="pending">待确认</option><option value="confirmed">确认需进一步评估</option><option value="excluded">排除 AI 提示</option><option value="quality_insufficient">图像质量不足</option><option value="needs_more_data">需补充资料</option></select></label>
      <label className="mt-3 block text-xs text-muted">复核医生<input value={reviewedBy} disabled={signed || busy} onChange={(event) => onReviewedBy(event.target.value)} placeholder="医生姓名或工号" className="mt-1 h-9 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none disabled:opacity-60" /></label>
      <label className="mt-3 block text-xs text-muted">医生复核结论<textarea value={conclusion} disabled={signed || busy} onChange={(event) => onConclusion(event.target.value)} placeholder="填写医生最终复核结论，不要照抄 AI 提示" className="mt-1 min-h-24 w-full resize-y rounded-workstation border border-line bg-panel-float p-2 text-sm leading-5 text-ink outline-none disabled:opacity-60" /></label>
      <label className="mt-3 block text-xs text-muted">复核依据与随访建议<textarea value={evidence} disabled={signed || busy} onChange={(event) => onEvidence(event.target.value)} placeholder="记录图像依据、处置方向和随访建议" className="mt-1 min-h-28 w-full resize-y rounded-workstation border border-line bg-panel-float p-2 text-sm leading-5 text-ink outline-none disabled:opacity-60" /></label>
      <div className="mt-3"><StructuredReviewEditor doctorResult={doctorResult} recommendations={recommendations} dispositionAdvice={dispositionAdvice} structuredLesions={structuredLesions} disabled={signed || busy} onDoctorResult={onDoctorResult} onRecommendations={onRecommendations} onDispositionAdvice={onDispositionAdvice} onStructuredLesions={onStructuredLesions} /></div>
      {!signed ? <><div className="mt-3 grid grid-cols-2 gap-2"><Button variant="quiet" disabled={Boolean(saveBlockedMessage)} onClick={onSaveReview}><Save size={15} />{saving ? "保存中" : reviewSaved ? "新增草稿版" : "保存草稿"}</Button><Button disabled={Boolean(signBlockedMessage) || reviewStatus !== "draft"} onClick={onSignReview}><LockKeyhole size={15} />{signing ? "确认中" : "本地确认"}</Button></div>{saveBlockedMessage ? <p className="mt-2 text-xs leading-5 text-review">保存草稿：{saveBlockedMessage}</p> : null}{signBlockedMessage ? <p className="mt-1 text-xs leading-5 text-review">本地确认：{signBlockedMessage}</p> : null}</> : null}
    </section>
    <section className="rounded-workstation border border-ai/40 bg-ai/5 p-3" aria-label="AI 报告增强">
      <div className="flex items-start justify-between gap-3"><div className="min-w-0"><p className="flex items-center gap-2 text-sm font-semibold text-ink"><Sparkles size={16} className="shrink-0 text-ai" />AI 报告增强</p><p className="mt-1 text-xs leading-5 text-muted">点击后直接调用已配置的智能服务，按当前病例的脱敏证据生成专属复核建议。不会上传影像、PDF、患者字段或 OCR 原文；医生采用后才会写入报告。</p></div><span className={`shrink-0 rounded-workstation border px-2 py-1 text-[10px] ${aiAssistEnabled ? "border-confirmed/35 bg-confirmed/5 text-confirmed" : "border-review/35 bg-review/5 text-review"}`}>{aiAssistEnabled ? "API 已连接" : "需要配置 API"}</span></div>
      <div className={`mt-3 flex items-start gap-2 rounded-workstation border px-2.5 py-2 text-xs leading-5 ${aiAssistReady ? "border-confirmed/30 bg-confirmed/5 text-confirmed" : aiAssistEnabled ? "border-review/30 bg-review/5 text-review" : "border-line bg-panel/60 text-muted"}`} role="status" aria-live="polite"><span className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-current ${aiAssistBusy || aiAssistRestoring ? "animate-pulse" : ""}`} /><span className="min-w-0 flex-1">{aiAssistBusy || aiAssistRestoring ? `${aiAssistProgress ? `${Math.max(0, Math.min(100, Math.round(aiAssistProgress.progress)))}% · ` : ""}${aiAssistProgress?.message || "正在处理本地审计记录，请稍候。"}` : aiAssistMessage}</span></div>
      {aiAssistBusy || aiAssistRestoring ? <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-panel-float" aria-hidden="true"><div className="h-full rounded-full bg-ai transition-[width] duration-200" style={{ width: `${Math.max(4, Math.min(100, Math.round(aiAssistProgress?.progress || 4)))}%` }} /></div> : null}
      {aiAssistError ? <div role="alert" className="mt-2 flex items-start gap-2 rounded-workstation border border-critical/35 bg-critical/5 p-2.5 text-xs leading-5 text-critical"><XCircle size={15} className="mt-0.5 shrink-0" /><span className="min-w-0 flex-1">建议稿未生成：{aiAssistError}</span></div> : null}
      {aiAssistContextChanged ? <div role="status" className="mt-2 rounded-workstation border border-review/35 bg-review/5 p-2.5 text-xs leading-5 text-review">生成期间复核表单发生了修改。AI 结果已保留但未自动覆盖，请比较后手动采用。</div> : null}
      {aiAssistWarnings.length ? <div role="status" className="mt-2 rounded-workstation border border-review/30 bg-review/5 p-2.5 text-xs leading-5 text-review">有 {aiAssistWarnings.length} 项内容超出当前本地证据范围，已自动剔除，不会写入报告正文。</div> : null}
      <Button className="mt-3 w-full" variant={aiAssistReady ? "default" : "quiet"} disabled={aiAssistControlBusy} onClick={onAiAssist}><Sparkles size={15} />{aiAssistBusy ? "AI 正在生成病例专属建议" : aiAssistRestoring ? "正在恢复已审计建议" : aiAssistDraft ? "重新生成病例专属建议" : !aiAssistEnabled ? "配置 API 与智能服务" : !aiAssistReady ? "查看生成条件" : "调用 AI 完善报告"}</Button>
      {signed ? <p className="mt-2 text-[11px] leading-5 text-muted">当前医生结果已本地确认。仍可生成新的 AI 只读参考稿，但不会覆盖已确认结论；需要修改时请建立新的复核版本。</p> : null}
      {aiAssistDraft ? <div role="status" aria-live="polite" className="result-reveal mt-3 rounded-workstation border border-ai/30 bg-panel-float p-3"><div className="flex flex-wrap items-center justify-between gap-2"><p className="text-xs font-medium text-ai">AI 病例专属建议已生成</p><span className={`rounded-workstation border px-2 py-0.5 text-[10px] ${aiAssistAdopted ? "border-confirmed/35 text-confirmed" : "border-review/35 text-review"}`}>{aiAssistAdopted ? "已采用到报告草稿" : "等待医生采用"}</span></div><p className="mt-2 max-h-80 overflow-y-auto whitespace-pre-wrap break-words border-y border-line/70 py-2 text-xs leading-5 text-ink">{aiAssistDraft}</p>{aiAssistSource || aiAssistRequestId || aiAssistWarnings.length ? <details className="mt-2 rounded-workstation border border-line bg-panel px-2.5 py-2 text-[10px] leading-5 text-subtle"><summary className="cursor-pointer select-none text-muted">AI 调用与校验记录</summary>{aiAssistSource ? <p className="mt-1">智能服务：{aiAssistSource}</p> : null}{aiAssistRequestId ? <p className="break-all">审计编号：{aiAssistRequestId}</p> : null}{aiAssistWarnings.length ? <ul className="mt-1 space-y-1">{aiAssistWarnings.map((warning, index) => <li key={`${warning.field}-${index}`}>{warning.field}：{warning.reason}</li>)}</ul> : null}</details> : null}<div className="mt-3 grid grid-cols-2 gap-2">{aiAssistAdopted ? <Button size="compact" variant="quiet" disabled><ClipboardCheck size={14} />已进入报告草稿</Button> : <Button size="compact" disabled={signed || busy} onClick={onApplyAiDraft}><ClipboardCheck size={14} />采用到报告</Button>}<Button size="compact" variant="quiet" disabled={busy || aiAssistAdopted} onClick={onRejectAiDraft}><XCircle size={14} />排除本次建议</Button></div><p className="mt-2 border-t border-line pt-2 text-[11px] leading-5 text-review">采用后会进入报告的“AI 辅助复核建议”章节，并形成审计记录；医生仍需核对、保存和本地确认。</p></div> : null}
    </section>
    <section className="rounded-workstation border border-line bg-panel p-3">
      <p className="text-sm font-semibold">预览与导出</p>
      <p className="mt-1 text-xs leading-5 text-muted">草稿仅供本机继续复核；完成本地确认并锁定当前版本后，才可生成和下载 PDF、Word 等正式复核文件。本系统未接入医院身份服务，不宣称正式电子签名。</p>
      <label className="mt-3 block text-xs text-muted">导出格式
        <select value={format} disabled={busy} onChange={(event) => onFormat(event.target.value as ReportFormat)} className="mt-1 h-9 w-full rounded-workstation border border-line bg-panel-float px-2 text-sm text-ink outline-none disabled:cursor-not-allowed disabled:opacity-50">
          <option value="pdf">PDF 已确认复核报告（推荐）</option>
          <option value="docx">Word 已确认复核报告（DOCX）</option>
          <option value="html">网页报告（HTML）</option>
          <option value="json">结构化报告（JSON）</option>
          <option value="txt">纯文本报告（TXT）</option>
        </select>
      </label>
    </section>
    {hasOcrDocument ? <section className="rounded-workstation border border-line bg-panel p-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-sm font-medium text-ink">图像与报告关联</p>
          <p className={`mt-1 text-xs leading-5 ${fusionConfirmed ? "text-confirmed" : "text-review"}`}>{fusionConfirmed ? "已由医生确认属于同一次检查，OCR 字段可进入本地复核确认报告。" : "尚未确认，OCR 字段不会进入本地复核确认报告。"}</p>
        </div>
        {fusionConfirmed ? <ShieldCheck className="mt-0.5 shrink-0 text-confirmed" size={17} /> : null}
      </div>
        {!fusionConfirmed ? <Button className="mt-3 w-full" variant="quiet" disabled={!hasImageAiRun || !serviceReady || busy} onClick={onConfirmFusion}><ClipboardCheck size={15} />{fusionConfirming ? "正在确认" : "确认当前图文关联"}</Button> : null}
        {!hasImageAiRun ? <p className="mt-2 text-xs leading-5 text-review">当前只有 OCR 资料，尚无图像 AI 运行，不能确认图文关联。</p> : null}
        {fusionConfirmed && fusionSummary ? <FusionSummaryView summary={fusionSummary} /> : null}
    </section> : null}
    <section className="rounded-workstation border border-ai/30 bg-ai/5 p-3">
      <div className="flex items-center justify-between gap-3"><div><p className="text-sm font-semibold text-ink">报告阅览与导出</p><p className="mt-1 text-xs leading-5 text-muted">{hasReport ? "已确认报告可在独立阅览页查看并下载。" : hasDraft ? "AI 已自动整理待复核草稿，可在独立阅览页核对全文。" : "完成一次图像分析或报告 OCR 后，系统会自动整理草稿。"}</p></div><FileText className="shrink-0 text-ai" size={18} /></div>
      <div className="mt-3 grid grid-cols-2 gap-2">{hasReport ? <Button disabled={generating} onClick={onDownload}><Download size={15} />保存并打开报告</Button> : <Button disabled={!hasDraft} onClick={onDownloadDraft}><Download size={15} />下载待复核草稿</Button>}<Button variant={canGenerate ? "default" : "quiet"} disabled={generating} onClick={canGenerate ? onGenerate : onOpenReview}>{canGenerate ? <FileText size={15} /> : <ClipboardCheck size={15} />}{generating ? "正在生成" : canGenerate ? "生成正式报告" : "去医生复核"}</Button></div>
    </section>
    {!canGenerate && generationBlockedReasons.length ? <section role="status" aria-live="polite" className="rounded-workstation border border-review/25 bg-review/5 p-3 text-xs leading-5 text-review"><p className="font-medium">正式报告还差一步</p><p className="mt-1 text-muted">{generationBlockedReasons[0]}{generationBlockedReasons.length > 1 ? ` 另有 ${generationBlockedReasons.length - 1} 项会在复核页逐步提示。` : ""}</p></section> : null}
    {reports.length ? <section className="rounded-workstation border border-line bg-panel">
      <div className="border-b border-line px-3 py-2"><p className="text-sm font-medium text-ink">历史报告</p><p className="mt-0.5 text-xs text-subtle">仅显示当前病例已写入审计记录的版本</p></div>
      <div className="divide-y divide-line">{[...reports].reverse().map((report) => <div key={report.report_id} className="flex items-center gap-3 px-3 py-2.5">
          <div className="min-w-0 flex-1"><p className="flex items-center gap-1.5 truncate text-xs font-medium text-ink">{report.integrity_status === "warning" ? <AlertTriangle className="shrink-0 text-review" size={13} /> : null}<span className="truncate">第 {report.revision} 版 · {(report.format || "未知格式").toUpperCase()}</span></p><p className={`mt-0.5 text-[11px] ${report.integrity_status === "warning" ? "whitespace-normal leading-4 text-review" : "truncate text-subtle"}`}>{report.integrity_status === "warning" ? report.integrity_message || "该历史报告未通过完整性校验，已保留记录但禁止打开或下载。" : <>{report.status === "draft" ? "复核草稿" : report.status === "signed" ? "已本地复核确认" : report.status === "corrected" ? "已更正" : "已归档"}{report.includes_ocr ? " · 含已确认 OCR" : ""} · {report.created_at}</>}</p></div>
        <Button size="compact" variant="ghost" disabled={report.integrity_status === "warning" || !serviceReady || !report.format || Boolean(historicalReportLoadingId) || generating} onClick={() => onOpenHistoricalReport(report)}>{report.integrity_status === "warning" ? "不可打开" : historicalReportLoadingId === report.report_id ? "读取中" : "打开"}</Button>
      </div>)}</div>
    </section> : null}
    {!serviceReady ? <OfflineState /> : null}
    <p className="text-xs leading-5 text-subtle">AI结果仅供医生复核参考，不作为独立诊断结论。</p>
  </div>;
}
export function ReportPreview({ html, status, generatedAt, onOpen }: { html?: string; status?: string; generatedAt?: string; onOpen: () => void }) { return html ? <section className="rounded-workstation border border-ai/25 bg-ai/5 p-3"><div className="flex items-start gap-3"><span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-workstation border border-ai/30 bg-ai/10 text-ai"><FileText size={18} /></span><div className="min-w-0 flex-1"><p className="text-sm font-semibold text-ink">报告已生成</p><p className="mt-1 text-xs leading-5 text-muted">{status === "signed" ? "已本地复核确认" : "待医生复核草稿"}{generatedAt ? ` · ${generatedAt}` : ""}</p></div></div><Button className="mt-3 w-full" variant="default" onClick={onOpen}><ExternalLink size={15} />打开完整报告</Button><p className="mt-2 text-[11px] leading-5 text-subtle">报告将在独立阅览页打开，不会挤占当前分析面板。</p></section> : <EmptyState title="尚未生成报告" detail="完成分析后，可在独立阅览页查看报告并下载所选格式文件。" />; }
