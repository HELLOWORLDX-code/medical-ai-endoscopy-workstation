"""Markdown report generation for uploaded endoscopy/report images."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict


def _bullet(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in _text_list(items))


def _dict_or_empty(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if item is not None and str(item)]
    return [str(value)]


def _dict_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [item for item in value if isinstance(item, dict)]


def build_image_analysis_report(
    file_name: str,
    descriptors: Dict[str, float],
    rule: Dict[str, Any],
    interpretation: Dict[str, Any],
    clinical_advice: Dict[str, Any],
    predicted_label: str | None = None,
    probabilities: Dict[str, float] | None = None,
    quality: Dict[str, Any] | None = None,
    text_assessment: Dict[str, Any] | None = None,
    yolo_detection: Dict[str, Any] | None = None,
    structured_text_analysis: Dict[str, Any] | None = None,
    multiclass_result: Dict[str, Any] | None = None,
    fusion_result: Dict[str, Any] | None = None,
) -> str:
    """Create a readable Markdown report for one uploaded image."""
    probabilities = _dict_or_empty(probabilities)
    quality = _dict_or_empty(quality) or {
        "quality_level": "未评估",
        "warnings": ["未生成图片质量提示。"],
        "suggestions": [],
    }
    text_assessment = _dict_or_empty(text_assessment) or {
        "label": None,
        "reason": "未提供报告文字。",
        "matched_terms": [],
    }
    probability_text = "未训练图像模型，未输出概率分布"
    if probabilities:
        probability_text = "\n".join(f"- {label}: {value:.1%}" for label, value in probabilities.items())
    matched_text = "无"
    matched_terms = _text_list(text_assessment.get("matched_terms"))
    if matched_terms:
        matched_text = "、".join(matched_terms)
    material_gate = _dict_or_empty(quality.get("material_gate", {}))
    material_type = material_gate.get("material_type", quality.get("material_type", "未评估"))
    analysis_route = material_gate.get("analysis_route", quality.get("analysis_route", "未评估"))
    image_model_gate = "允许运行" if material_gate.get("image_model_allowed", True) else "已跳过/降权"
    gate_reasons = _text_list(material_gate.get("reasons", []))
    gate_suggestions = _text_list(material_gate.get("suggestions", []))
    gate_reason_text = _bullet(gate_reasons) if gate_reasons else "- 未生成材料类型门控原因。"
    gate_suggestion_text = _bullet(gate_suggestions) if gate_suggestions else "- 建议结合医生意见复核。"
    quality_model = _dict_or_empty(quality.get("quality_model", {}))
    if quality_model:
        quality_model_text = "\n".join(
            [
                f"- 判断来源：{quality_model.get('source', 'quality_model')}",
                f"- 质量类别：{quality_model.get('label', '未识别')}",
                f"- 可信度：{float(quality_model.get('confidence', 0.0)) * 100:.1f}%（{quality_model.get('confidence_level', '低')}）",
                f"- 推荐流程：{quality_model.get('analysis_route', '未评估')}",
                f"- 是否使用兜底：{'是' if quality_model.get('used_fallback') else '否'}",
            ]
        )
    else:
        quality_model_text = "- 未运行独立图片质量模型。"
    clinical_values = interpretation.get("clinical_values", {})
    clinical_values_text = "未生成结构化辅助数值。"
    if clinical_values:
        clinical_values_text = "\n".join(f"- {key}: {value}" for key, value in clinical_values.items())
    yolo_detection = _dict_or_empty(yolo_detection)
    detection_engine = str(yolo_detection.get("engine") or "YOLO疑似息肉检测")
    detection_title = f"{detection_engine}检测" if not detection_engine.endswith("检测") else detection_engine
    yolo_text = "本次未启用图像检测。"
    if yolo_detection.get("available"):
        findings = _dict_list(yolo_detection.get("findings", []))
        status_lines = [
            f"- 分析等级：**{yolo_detection.get('status_label', '未生成')}**",
            f"- 复核优先级：**{yolo_detection.get('analysis_level', '常规复核')}**",
        ]
        if yolo_detection.get("summary"):
            status_lines.append(f"- 结果摘要：{yolo_detection.get('summary')}")
        if findings:
            rows = []
            for idx, item in enumerate(findings, 1):
                box = ", ".join(_text_list(item.get("box", [])))
                models = "、".join(_text_list(item.get("evidence_models", []))) or "未记录"
                rows.append(
                    f"- {idx}. {item.get('label', '疑似区域')}："
                    f"{float(item.get('confidence', 0.0)) * 100:.1f}%｜"
                    f"{item.get('risk_level', '待复核')}｜模型依据：{models}｜box=[{box}]"
                )
                if item.get("reason"):
                    rows.append(f"  依据：{item.get('reason')}")
                if item.get("fp_filter_reasons"):
                    rows.append("  干扰过滤提示：" + "、".join(_text_list(item.get("fp_filter_reasons"))))
            yolo_text = "\n".join(status_lines + rows)
        else:
            yolo_text = "\n".join(status_lines + ["- 未发现明显疑似息肉或残渣/遮挡区域，建议结合医生复核。"])
        if yolo_detection.get("result_image"):
            yolo_text += f"\n- 带框结果图：{yolo_detection['result_image']}"
        if yolo_detection.get("json"):
            yolo_text += f"\n- JSON结果：{yolo_detection['json']}"
        if yolo_detection.get("csv"):
            yolo_text += f"\n- CSV汇总：{yolo_detection['csv']}"
        if yolo_detection.get("html"):
            yolo_text += f"\n- HTML报告：{yolo_detection['html']}"
    elif yolo_detection.get("reason"):
        yolo_text = f"{detection_engine}暂不可用：{yolo_detection['reason']}。系统已保留规则分析和人工复核建议。"
    multiclass_result = _dict_or_empty(multiclass_result)
    multiclass_text = "多病种图像分类模型尚未启用。"
    scene_advice = _dict_or_empty(multiclass_result.get("structured_advice"))
    scene_advice_text = ""
    if scene_advice:
        scene_advice_text = f"""

**结构化医生复核建议**
- 场景摘要：{scene_advice.get('summary', '建议结合医生意见复核。')}
- 注意事项：
{_bullet(scene_advice.get('attention', [])) or '- 暂无'}
- 用药沟通方向：
{_bullet(scene_advice.get('medication_discussion', [])) or '- 暂无'}
- 内镜/手术沟通：
{_bullet(scene_advice.get('procedure_or_surgery', [])) or '- 暂无'}
- 复查随访：
{_bullet(scene_advice.get('follow_up', [])) or '- 暂无'}
"""
    if multiclass_result.get("available"):
        top_predictions = _dict_list(multiclass_result.get("top_predictions", []))
        top_text = "\n".join(
            f"- {item.get('label', '')}: {float(item.get('confidence', 0.0)) * 100:.1f}%"
            for item in top_predictions[:5]
        )
        multiclass_text = f"""- 图像疾病场景：**{multiclass_result.get('label', '未识别')}**
- 分类可信度：**{float(multiclass_result.get('confidence', 0.0)) * 100:.1f}%（{multiclass_result.get('confidence_level', '低')}）**
- 风险等级：**{multiclass_result.get('risk_level', '常规复核')}**
- 复核优先级：**{multiclass_result.get('review_priority', '常规复核')}**
- 建议摘要：{multiclass_result.get('suggestion', '建议结合医生意见复核。')}
- 模型适用范围：{'试验版，仅覆盖已训练标签：' + '、'.join(_text_list(multiclass_result.get('trained_labels', []))) if multiclass_result.get('is_pilot_model') else '完整标签体系模型'}

**Top预测**
{top_text or '- 未输出Top预测。'}{scene_advice_text}"""
    elif multiclass_result.get("reason") or scene_advice:
        unavailable_reason = multiclass_result.get("reason", "当前未运行图像病种分类，但已生成结构化复核建议")
        multiclass_text = f"""- 多病种图像分类暂不可用：{unavailable_reason}。
- 图像疾病场景：**{multiclass_result.get('label', '未启用')}**
- 风险等级：**{multiclass_result.get('risk_level', '无法分层')}**
- 复核优先级：**{multiclass_result.get('review_priority', '需补充资料')}**
{scene_advice_text}"""
    structured_text_analysis = _dict_or_empty(structured_text_analysis)
    text_scene = _dict_or_empty(structured_text_analysis.get("scene", {}))
    text_advice = _dict_or_empty(structured_text_analysis.get("advice_sections", {}))
    structured_text = "未提供可用报告文字；本次主要依据图像模型、YOLO检测和人工复核提示。"
    if structured_text_analysis:
        evidence = _text_list(text_advice.get("evidence", []))
        evidence_text = _bullet(evidence) if evidence else "- 未提取到明确证据。"
        structured_text = f"""- 报告文字主要场景：**{text_scene.get('name', '未识别')}**
- 报告文字风险等级：**{structured_text_analysis.get('risk_level', '常规复核')}**
- 判断可信度：**{text_scene.get('confidence', '低')}**
- 场景依据：{text_scene.get('why', '')}

**报告文字证据**
{evidence_text}
"""

    fusion_result = _dict_or_empty(fusion_result)
    fusion_text = "本次未生成图文融合结论。"
    if fusion_result:
        fusion_evidence = _bullet(fusion_result.get("evidence", [])) or "- 未提取到明确融合证据。"
        fusion_conflicts = _bullet(fusion_result.get("conflicts", [])) or "- 未发现明显图文冲突。"
        fusion_limits = _bullet(fusion_result.get("limitations", [])) or "- 暂无额外限制提示。"
        fusion_recs = _bullet(fusion_result.get("recommendations", [])) or "- 建议结合医生意见复核。"
        source_status = _dict_or_empty(fusion_result.get("source_status", {}))
        source_status_text = (
            "\n".join(f"- {key}: {value}" for key, value in source_status.items())
            if source_status
            else "- 未生成来源状态。"
        )
        fusion_text = f"""- 综合场景：**{fusion_result.get('final_scene', '未生成')}**
- 综合风险：**{fusion_result.get('risk_level', '常规复核')}**
- 复核优先级：**{fusion_result.get('review_priority', '常规复核')}**
- 综合可信度：**{fusion_result.get('confidence', '低')}**
- 主要依据：**{fusion_result.get('primary_basis', '未说明')}**
- 图文一致性：**{fusion_result.get('concordance_status', '未评估')}**

**来源状态**
{source_status_text}

**融合依据**
{fusion_evidence}

**冲突提示**
{fusion_conflicts}

**限制说明**
{fusion_limits}

**下一步建议**
{fusion_recs}
"""

    medical_action_summary = "\n".join(
        [
            f"- 注意事项：{clinical_advice['attention'][0] if clinical_advice.get('attention') else '需医生结合原始资料复核。'}",
            f"- 用药沟通：{clinical_advice['medication_discussion'][0] if clinical_advice.get('medication_discussion') else '不建议自行用药。'}",
            f"- 内镜/手术：{clinical_advice['procedure_or_surgery'][0] if clinical_advice.get('procedure_or_surgery') else '不能仅凭AI决定。'}",
        ]
    )

    return f"""# 新疆消化内镜AI医生复核报告

**文件名**：{file_name}  
**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M')}  
**报告类型**：AI辅助检测 + 医生复核用报告  
**系统定位**：面向新疆医疗机构的AI辅助分析、医生复核提示和就医沟通参考。  
**重要声明**：本报告不能替代医生诊断、处方、病理结论或手术决定。

## 1. 结论摘要

- 复核优先级：**{interpretation['review_priority']}**
- 综合关注分：**{interpretation['combined_score']:.1f}/100**
- 规则关注等级：**{rule['attention_level']}**
- 模型/规则倾向：**{predicted_label or '未训练模型'}**
- 图像疾病分类：**{multiclass_result.get('label', '未启用')}**
- 图像检测引擎：**{detection_engine}**
- 报告文字倾向：**{text_assessment.get('label') or '未提供/未命中'}**
- 材料类型：**{material_type}**
- 图片质量：**{quality['quality_level']}**
- 图文融合结论：**{fusion_result.get('final_scene', '未生成')}**
- 融合风险等级：**{fusion_result.get('risk_level', '常规复核')}**
- 图文一致性：**{fusion_result.get('concordance_status', '未评估')}**
- 处理建议摘要：**{clinical_advice['urgency']}**

## 2. 图文融合结论

{fusion_text}

## 3. 医生复核建议总览

{medical_action_summary}

## 4. 报告文字/OCR结构化分析

{structured_text}

## 5. 图像多病种分类

{multiclass_text}

## 6. {detection_title}

{yolo_text}

## 7. AI辅助数值

{clinical_values_text}

## 8. 图片质量提示

- 材料类型：**{material_type}**
- 推荐流程：**{analysis_route}**
- 图像模型门控：**{image_model_gate}**

**门控原因**
{gate_reason_text}

**门控建议**
{gate_suggestion_text}

**图片质量模型/兜底**
{quality_model_text}

**质量提示**
{_bullet(quality['warnings'])}

{_bullet(quality.get('suggestions', []))}

## 9. 报告文字提示

- 文字解析结论：{text_assessment.get('reason')}
- 命中关键词：{matched_text}

## 10. 图像视觉特征

- 红色炎症/充血比例：{descriptors['redness_ratio']:.1%}
- 白斑/覆苔/高亮区域：{descriptors['white_patch_ratio']:.1%}
- 暗腔/遮挡区域：{descriptors['dark_lumen_ratio']:.1%}
- 黄染/胆汁样区域：{descriptors['yellow_bile_ratio']:.1%}
- 纹理粗糙度：{descriptors['texture_score']:.4f}
- 亮度/对比度：{descriptors['brightness']:.3f} / {descriptors['contrast']:.3f}

## 11. 模型概率

{probability_text}

## 12. 复核发现

{_bullet(interpretation['findings'])}

## 13. 注意事项

{_bullet(clinical_advice['attention'])}

## 14. 饮食与生活方式

{_bullet(clinical_advice['diet_lifestyle'])}

## 15. 可与医生讨论的药物类别

{_bullet(clinical_advice['medication_discussion'])}

## 16. 是否需要手术或内镜处理

{_bullet(clinical_advice['procedure_or_surgery'])}

## 17. 需要立即或尽快就医的危险信号

{_bullet(clinical_advice['red_flags'])}

## 18. 医生复核栏

- 医生复核结论：
- 是否采纳AI提示：
- 进一步检查/治疗计划：
- 医生签名：
- 日期：

## 19. 免责声明

{clinical_advice['disclaimer']}

本报告仅用于医生复核、科研演示和就医沟通，不构成独立诊断、处方或手术决定；正式应用需以中国人群和新疆本地数据验证为基础。
"""


def build_printable_html_report(markdown_report: str, title: str = "新疆消化内镜AI医生复核报告") -> str:
    """Create a simple printable HTML report without extra dependencies."""
    import html
    import re

    body_lines: list[str] = []
    in_list = False
    for raw_line in markdown_report.splitlines():
        line = raw_line.rstrip()
        if not line:
            if in_list:
                body_lines.append("</ul>")
                in_list = False
            continue
        if line.startswith("# "):
            if in_list:
                body_lines.append("</ul>")
                in_list = False
            body_lines.append(f"<h1>{html.escape(line[2:])}</h1>")
        elif line.startswith("## "):
            if in_list:
                body_lines.append("</ul>")
                in_list = False
            body_lines.append(f"<h2>{html.escape(line[3:])}</h2>")
        elif line.startswith("- "):
            if not in_list:
                body_lines.append("<ul>")
                in_list = True
            item = html.escape(line[2:])
            item = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", item)
            body_lines.append(f"<li>{item}</li>")
        else:
            if in_list:
                body_lines.append("</ul>")
                in_list = False
            text = html.escape(line)
            text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
            body_lines.append(f"<p>{text}</p>")
    if in_list:
        body_lines.append("</ul>")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>{html.escape(title)}</title>
  <style>
    body {{ font-family: "Microsoft YaHei", "SimSun", Arial, sans-serif; margin: 32px; color: #111827; line-height: 1.65; }}
    h1 {{ text-align: center; font-size: 26px; border-bottom: 2px solid #0f766e; padding-bottom: 12px; }}
    h2 {{ font-size: 18px; margin-top: 24px; color: #0f766e; border-left: 4px solid #0f766e; padding-left: 10px; }}
    ul {{ margin-top: 6px; }}
    li {{ margin: 4px 0; }}
    p {{ margin: 6px 0; }}
    @media print {{ body {{ margin: 18mm; }} }}
  </style>
</head>
<body>
{''.join(body_lines)}
</body>
</html>
"""
