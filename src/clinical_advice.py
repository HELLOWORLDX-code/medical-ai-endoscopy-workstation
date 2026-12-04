"""Clinical decision-support text for image-based GERD/endoscopy analysis.

The recommendations here are intentionally framed as review prompts and
doctor-discussion items. A single uploaded photo cannot establish a diagnosis
or prescribe treatment.
"""

from __future__ import annotations

from typing import Any, Dict, List


TUMOR_TERMS = ("肿瘤", "占位", "活检", "Ca", "癌")
BLEEDING_TERMS = ("出血", "溃疡", "糜烂")
VARICES_TERMS = ("静脉曲张", "varices", "Varices")
BARRETT_TERMS = ("Barrett", "巴雷特")
SEVERE_GERD_TERMS = ("中度", "重度", "LA C", "LA D", "Grade C", "Grade D")
MILD_TERMS = ("正常", "轻度", "LA A", "LA B")


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


def build_image_clinical_advice(
    predicted_label: str | None,
    descriptors: Dict[str, float],
    interpretation: Dict[str, Any],
) -> Dict[str, List[str] | str]:
    """Build detailed review, medication and procedure suggestions."""
    label = predicted_label or ""
    score = float(interpretation.get("combined_score", 0.0))
    red = float(descriptors.get("redness_ratio", 0.0))
    white = float(descriptors.get("white_patch_ratio", 0.0))
    dark = float(descriptors.get("dark_lumen_ratio", 0.0))
    report_sheet_like = bool(descriptors.get("report_sheet_like"))

    tumor_like = _contains_any(label, TUMOR_TERMS)
    bleeding_like = _contains_any(label, BLEEDING_TERMS)
    varices_like = _contains_any(label, VARICES_TERMS)
    barrett_like = _contains_any(label, BARRETT_TERMS)
    severe_like = _contains_any(label, SEVERE_GERD_TERMS) or score >= 70
    mild_like = _contains_any(label, MILD_TERMS) and score < 60

    red_flags = [
        "呕血、黑便、明显贫血或头晕乏力时，建议急诊就医。",
        "进行性吞咽困难、吞咽疼痛、体重下降、反复呕吐或胸痛不能解释时，应尽快消化专科复诊。",
        "胸痛伴大汗、气促、放射痛时，应先排除心血管急症。",
    ]

    diet_lifestyle = [
        "记录诱发反酸或胸骨后烧灼感的食物，常见触发因素包括辛辣、油腻、酒精、浓茶咖啡、巧克力、薄荷和过饱进食。",
        "晚餐避免过饱，睡前2-3小时尽量不进食；夜间症状明显者可与医生讨论抬高床头。",
        "如超重或腹型肥胖，减重通常有助于降低反流负担。",
        "避免吸烟和长期大量饮酒，避免餐后立即平躺或剧烈弯腰负重。",
    ]

    if tumor_like:
        urgency = "高度优先：疑似肿瘤/占位相关，建议尽快由消化内镜或肿瘤专科复核。"
        attention = [
            "不要仅按普通反酸自行长期吃胃药拖延，应以原始内镜图、报告描述和病理活检为准。",
            "建议准备原始胃镜报告、病理结果、既往检查和症状时间线，便于医生判断是否需要进一步分期检查。",
            "若报告已提示活检，重点关注病理结果；治疗方式通常取决于病理性质、位置、大小、浸润深度和全身情况。",
        ]
        medication = [
            "药物只能缓解反酸、疼痛或炎症相关症状，不能替代对占位/肿瘤的病理诊断。",
            "可与医生讨论是否短期使用抑酸药保护黏膜，但不要把症状缓解当作病变消失。",
        ]
        procedure = [
            "是否需要内镜下切除、外科手术、放化疗或随访观察，必须由专科医生结合病理和分期决定。",
            "若出现梗阻、出血或进食困难加重，应提高就医优先级。",
        ]
    elif varices_like:
        urgency = "较高优先：疑似食管静脉曲张或出血风险相关，建议尽快消化专科/肝病专科复核；呕血黑便需急诊。"
        attention = [
            "静脉曲张不是普通 GERD，常需要结合肝病史、门脉高压评估、血常规、凝血功能和原始内镜报告判断风险。",
            "不要自行使用可能增加出血风险的止痛药、抗凝药或活血类药物；正在用阿司匹林、抗凝药时应主动告知医生。",
            "如果图像来自报告截图，应核对报告文字是否写有红色征、活动性出血、套扎后溃疡或近期出血史。",
        ]
        medication = [
            "是否需要非选择性β受体阻滞剂、抑酸药或其他药物，应由医生根据出血风险、血压心率、肝功能和合并疾病决定。",
            "PPI 等抑酸药可能用于伴随溃疡或套扎后黏膜保护，但不能替代静脉曲张出血风险评估。",
            "出现呕血、黑便、头晕乏力或血压下降时，不应在家自行观察或只吃胃药。",
        ]
        procedure = [
            "医生可能根据风险讨论内镜套扎、硬化治疗或其他门脉高压相关处理；是否处理取决于出血风险分层。",
            "外科或介入治疗通常只在特定高风险或反复出血场景评估，不能由单张图片直接决定。",
        ]
    elif barrett_like:
        urgency = "建议专科复核：疑似 Barrett 食管或癌前风险相关，应结合病理活检、长度分型和随访计划判断。"
        attention = [
            "Barrett 食管需要重点核对病理是否存在肠化生、不典型增生或早癌线索，不能只按普通反酸处理。",
            "建议整理既往胃镜、病理、反流症状、吸烟饮酒、肥胖和家族史信息，便于医生制定随访或治疗计划。",
            "如果存在吞咽困难、体重下降、贫血、呕血黑便等报警信号，应提高复诊优先级。",
        ]
        medication = [
            "可与医生讨论 PPI 等抑酸治疗用于控制反流和炎症，但药物不能替代必要的内镜随访与病理评估。",
            "是否长期用药应由医生结合症状、内镜/病理结果和用药风险评估。",
        ]
        procedure = [
            "是否需要内镜下消融、切除或密切随访，取决于是否存在不典型增生、可见病灶和病理结果。",
            "如果只有单张图片而没有活检结果，当前更适合给出复核路径，而不是直接判断是否手术。",
        ]
    elif bleeding_like:
        urgency = "较高优先：疑似出血、溃疡或糜烂相关，建议尽快消化科复核；活动性出血表现需急诊。"
        attention = [
            "重点复核是否存在活动性出血、深溃疡、狭窄、穿孔风险或需要病理检查的病灶。",
            "避免自行服用可能增加出血风险的药物；如正在使用阿司匹林、抗凝药或止痛药，应告知医生。",
        ]
        medication = [
            "可与医生讨论质子泵抑制剂（PPI，如奥美拉唑、埃索美拉唑、泮托拉唑等）用于抑酸和黏膜修复。",
            "医生可能根据病因评估是否需要黏膜保护剂、幽门螺杆菌检测/根除或止血相关处理。",
            "不要自行长期叠加多种胃药，尤其有黑便、呕血或贫血时应先就医。",
        ]
        procedure = [
            "如存在活动性出血、反复出血、深溃疡或疑似恶性病变，可能需要急诊/择期内镜处理、活检或住院观察。",
            "外科手术通常不是普通反流的一线处理，但在内镜止血失败、穿孔或复杂并发症时可能需要评估。",
        ]
    elif severe_like:
        urgency = "建议复核：图像或模型提示中重度炎症/反流风险，建议消化科规范评估。"
        attention = [
            "建议结合症状、胃镜分级、24小时pH-阻抗、食管测压和既往用药反应综合判断。",
            "若存在吞咽困难、体重下降、贫血、呕血黑便等报警症状，应尽快复诊而不是单纯观察。",
        ]
        medication = [
            "可与医生讨论PPI作为反流性食管炎和典型GERD的一线抑酸治疗选择。",
            "夜间症状或轻中度间歇症状，可与医生讨论H2受体拮抗剂（如法莫替丁等）或抗酸剂/海藻酸盐作为辅助方案。",
            "若需要长期用药，应由医生评估最低有效剂量、疗程、复查计划和潜在药物相互作用。",
        ]
        procedure = [
            "如果客观反流证据明确且药物效果差、需长期依赖药物、存在较大裂孔疝或并发症，可与专科医生讨论抗反流手术或内镜治疗适应证。",
            "是否手术取决于反流证据、食管动力、裂孔疝大小、症状类型和全身情况，不能只凭单张图片决定。",
        ]
    elif mild_like:
        urgency = "常规复核：图像倾向正常/轻度，若症状轻且无报警信号，可先做生活方式管理并门诊随访。"
        attention = [
            "如果症状反复、夜间明显或影响生活，建议记录发作频率、诱因和用药反应后门诊评估。",
            "轻度图像不代表没有反流；仍需结合症状和必要检查。",
        ]
        medication = [
            "偶发反酸可与医生或药师讨论抗酸剂、海藻酸盐等短期对症方案。",
            "症状频繁时可与医生讨论短疗程PPI或H2受体拮抗剂；不建议自行长期连续服药。",
        ]
        procedure = [
            "通常不需要手术；除非存在明确反流证据、长期药物控制不佳或结构性问题。",
        ]
    else:
        urgency = "需人工判读：当前图像信息不足或模型未训练，建议结合报告文字和原始图像由医生复核。"
        attention = [
            "整张纸质报告照片容易受文字、纸张背景和拍摄角度影响，建议补充裁剪后的关键内镜图。",
            "如果报告文字提示溃疡、出血、占位、狭窄、Barrett食管或高级别炎症，应按相应高风险路径复核。",
        ]
        medication = [
            "有反酸、烧心等典型症状时，可与医生讨论抑酸治疗类别，如PPI、H2受体拮抗剂、抗酸剂或海藻酸盐。",
            "药物选择应结合年龄、肝肾功能、合并用药、妊娠状态和既往不良反应。",
        ]
        procedure = [
            "是否需要手术或内镜治疗，需先明确诊断和客观反流/病变证据。",
        ]

    if report_sheet_like and not any((tumor_like, bleeding_like, varices_like, barrett_like, severe_like, mild_like)):
        content_area = float(descriptors.get("color_content_ratio", 0.0))
        content_red = float(descriptors.get("content_redness_ratio", red))
        content_white = float(descriptors.get("content_white_patch_ratio", white))
        content_dark = float(descriptors.get("content_dark_lumen_ratio", dark))
        seed = int(float(descriptors.get("report_variant_seed", 0.0)))
        if content_area < 0.012:
            report_focus = "报告文字优先"
            urgency = "当前更像整张检查报告单/病历单，小图区证据不足，暂不按重病判断。建议优先粘贴诊断/所见文字。"
            variable_attention = "这张单子的可用内镜小图区占比较小，建议先核对报告文字中的诊断、病理、复查建议。"
            variable_medication = "如果报告文字没有明确炎症、溃疡或反流诊断，不建议仅凭这张截图自行开始或加量用药。"
            variable_procedure = "当前截图不足以判断是否需要内镜治疗或手术，应先补充文字结论或清晰小图。"
        elif content_red >= 0.24 and content_white >= 0.08:
            report_focus = "炎症/糜烂复核"
            urgency = "当前更像整张报告单，但小图区有炎症或糜烂样信号，建议结合报告文字做消化科复核。"
            variable_attention = "彩色小图区红色黏膜和高亮覆苔信号同时偏高，需核对报告是否写有充血、糜烂、溃疡或反流性食管炎。"
            variable_medication = "若文字结论支持反流性食管炎或糜烂，可与医生讨论PPI、黏膜保护剂及幽门螺杆菌相关评估。"
            variable_procedure = "如报告写有深溃疡、活动性出血、狭窄或需活检，应按报告要求复查或进一步内镜处理。"
        elif content_red >= 0.24:
            report_focus = "充血/炎症复核"
            urgency = "当前更像整张报告单，小图区红色黏膜信号偏高，建议核对炎症或反流相关描述。"
            variable_attention = "彩色小图区红色比例偏高，重点核对报告是否描述食管下段充血、反流性食管炎或胃黏膜炎症。"
            variable_medication = "如同时有反酸、烧心，可与医生讨论短疗程抑酸治疗；如果症状不典型，应先让医生结合报告判断。"
            variable_procedure = "单纯充血样信号通常不能直接推出手术，是否进一步检查取决于报告分级、症状和复查要求。"
        elif content_white >= 0.12:
            report_focus = "白苔/溃疡底复核"
            urgency = "当前更像整张报告单，小图区白斑/覆苔样信号偏高，建议核对是否有溃疡、糜烂或反光干扰。"
            variable_attention = "彩色小图区白斑/覆苔样区域较多，需区分纸张反光、内镜反光、白苔、覆苔或溃疡底。"
            variable_medication = "如报告明确溃疡或糜烂，可与医生讨论抑酸、黏膜保护和幽门螺杆菌检测；不要只按图片自行用药。"
            variable_procedure = "若报告写有较大溃疡、出血或需活检，应按医生建议复查胃镜或完善病理。"
        elif content_dark >= 0.16:
            report_focus = "暗腔/遮挡复核"
            urgency = "当前更像整张报告单，小图区暗腔或遮挡较多，建议确认是否为拍摄角度、狭窄或病灶遮挡。"
            variable_attention = "暗腔比例偏高时，系统难以区分正常腔道、遮挡、狭窄或拍摄角度问题，建议查看原始报告小图。"
            variable_medication = "这类截图不适合直接给出药物方向；如有吞咽困难、呕吐或体重下降，应尽快专科复核。"
            variable_procedure = "如果报告文字提到狭窄、梗阻、占位或进镜困难，需由医生判断是否进一步内镜/影像检查。"
        else:
            report_focus = ["文字结论核对", "关键小图裁剪", "常规随访核对"][seed % 3]
            urgency = f"当前更像整张检查报告单/病历单，重点为{report_focus}，暂不按重病判断。"
            variable_attention = [
                "这张单子的图像异常信号不突出，建议以报告诊断和医生建议作为主要依据。",
                "当前最影响准确性的不是病情重，而是整张报告单包含大量白纸和文字；裁剪关键小图会更准。",
                "如症状轻且报告无明显异常，可按常规门诊随访；如症状反复，建议记录诱因和发作频率。",
            ][seed % 3]
            variable_medication = [
                "没有明确诊断文字时，不建议只凭截图决定用药；可把诊断文字粘贴进系统后再生成药物沟通建议。",
                "若仅为轻微反酸，可与医生或药师讨论短期对症药物；长期用药仍需医生判断。",
                "如果已有医生处方，应按处方执行，不要因为AI截图提示自行停药或加量。",
            ][seed % 3]
            variable_procedure = [
                "当前没有足够证据提示需要手术或内镜治疗，关键是核对报告中是否写有活检、复查或处理建议。",
                "如果报告只写常规炎症或未见明显异常，通常不直接进入手术路径；仍需结合症状随访。",
                "是否复查胃镜取决于报告结论、病理结果、症状变化和医生安排。",
            ][seed % 3]
        attention = [
            f"整张报告单包含大量文字、白底纸张和版式信息，AI不会把它直接判定为重病；当前重点：{report_focus}。",
            "请优先查看报告中的“诊断、所见、病理、建议复查时间”等文字；如果能粘贴这些文字，系统建议会更具体。",
            variable_attention,
        ]
        medication = [
            "仅凭整张报告单截图，不建议自行决定吃什么药或加大药量。",
            variable_medication,
        ]
        procedure = [
            "仅凭整张报告单截图，不能判断是否需要手术或内镜治疗。",
            variable_procedure,
        ]

    if not report_sheet_like and red >= 0.18:
        attention.append("图像红色区域偏高，需重点复核充血、糜烂或活动性炎症。")
    if not report_sheet_like and white >= 0.10:
        attention.append("白斑/覆苔样高亮区域较多，需排除溃疡底、白苔、反光或报告背景干扰。")
    if not report_sheet_like and dark >= 0.12:
        attention.append("暗腔/遮挡区域较多，建议查看原图确认是否存在狭窄、遮挡或拍摄角度问题。")

    return {
        "urgency": urgency,
        "attention": attention,
        "diet_lifestyle": diet_lifestyle,
        "medication_discussion": medication,
        "procedure_or_surgery": procedure,
        "red_flags": red_flags,
        "disclaimer": "以上为AI辅助分析和就医沟通建议，不构成诊断、处方或手术指征；最终处理应由执业医生结合面诊和检查决定。",
    }
