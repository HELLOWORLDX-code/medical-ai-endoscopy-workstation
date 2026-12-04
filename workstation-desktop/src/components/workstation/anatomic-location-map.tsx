import { CircleDot, MapPin } from "lucide-react";

import type { OcrAnalysis } from "../../lib/local-api";
import { anatomicZones, buildAnatomicLocationHints } from "../../lib/anatomic-location";
import { assessOcrClinicalConfidence } from "../../lib/ocr-confidence";

/**
 * A report-derived 2D locator. It deliberately does not claim a patient mesh,
 * spatial scale, lesion size, or endoscopic camera position.
 */
export function AnatomicLocationMap({ result }: { result: OcrAnalysis }) {
  const assessment = assessOcrClinicalConfidence(result);
  if (!assessment.clinicalUsable) return null;

  const hints = buildAnatomicLocationHints(result.clinical_facts || []);
  const hintCountByZone = new Map(anatomicZones.map((zone) => [zone.id, hints.filter((hint) => hint.zoneId === zone.id)]));

  return <section className="rounded-workstation border border-line bg-panel p-3" data-anatomic-location-map>
    <div className="flex items-start justify-between gap-3">
      <div>
        <p className="flex items-center gap-2 text-sm font-semibold text-ink"><MapPin size={15} className="text-ai" />OCR 解剖部位文字定位</p>
        <p className="mt-1 text-xs leading-5 text-subtle">仅呈现报告中已提取的文字部位，用于复核导航。</p>
      </div>
      <span className="shrink-0 rounded-workstation border border-line px-2 py-1 text-[11px] text-muted">{hints.length} 处提示</span>
    </div>

    {hints.length ? <>
      <ol className="mt-3 space-y-0">
        {anatomicZones.map((zone, index) => {
          const zoneHints = hintCountByZone.get(zone.id) || [];
          const hasPositive = zoneHints.some((hint) => hint.polarity === "positive");
          const hasUncertain = !hasPositive && zoneHints.some((hint) => hint.polarity === "uncertain");
          const tone = hasPositive ? "border-ai/45 bg-ai/10 text-ai" : hasUncertain ? "border-review/45 bg-review/10 text-review" : "border-line bg-panel-float text-subtle";
          return <li key={zone.id} className="relative flex gap-2.5 pb-2.5 last:pb-0">
            {index < anatomicZones.length - 1 ? <span className="absolute left-[9px] top-5 h-[calc(100%-8px)] border-l border-line" aria-hidden /> : null}
            <span className={`relative z-10 mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border ${tone}`}><CircleDot size={11} /></span>
            <div className="min-w-0 flex-1 pb-0.5">
              <div className="flex flex-wrap items-center gap-1.5"><span className="text-xs font-medium text-ink">{zone.label}</span>{hasPositive ? <span className="rounded-workstation border border-ai/35 px-1.5 py-0.5 text-[10px] text-ai">文字阳性线索</span> : hasUncertain ? <span className="rounded-workstation border border-review/35 px-1.5 py-0.5 text-[10px] text-review">待人工核对</span> : <span className="text-[11px] text-subtle">报告未定位</span>}</div>
              {zoneHints.map((hint, hintIndex) => <div key={`${hint.location}-${hint.entity}-${hintIndex}`} className="mt-1 border-l-2 border-line pl-2 text-[11px] leading-5 text-muted"><span className="font-medium text-ink">{hint.location}</span><span className="mx-1 text-subtle">·</span><span>{hint.entity}</span>{hint.evidence ? <p className="mt-0.5 break-words text-subtle">依据：{hint.evidence}</p> : null}</div>)}
            </div>
          </li>;
        })}
      </ol>
      <p className="mt-3 border-t border-line pt-3 text-[11px] leading-5 text-review">文字定位示意不代表患者三维结构、解剖比例、病灶大小、镜下方位或手术定位。</p>
    </> : <div className="mt-3 rounded-workstation border border-line bg-panel-float p-3 text-xs leading-5 text-muted">未从当前可用 OCR 文字中提取到明确解剖部位。请核对“检查所见/诊断意见”原文，补充部位后重新分析。</div>}
  </section>;
}
