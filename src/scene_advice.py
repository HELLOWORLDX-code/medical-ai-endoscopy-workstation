"""Structured review advice for multi-disease endoscopy image scenes."""

from __future__ import annotations

from copy import deepcopy
from typing import Any


DISCLAIMER = "AI结果仅供医生复核参考，不作为独立诊断结论、处方或手术指征。"
DEFAULT_REDFLAGS = [
    "出现呕血、黑便、明显贫血、头晕乏力或血压下降时，应尽快急诊就医。",
    "出现进行性吞咽困难、体重下降、反复呕吐、胸痛或腹痛持续加重时，应尽快消化专科复核。",
]


SCENE_ADVICE: dict[str, dict[str, Any]] = {
    "normal": {
        "scene_name": "正常/未见明显异常",
        "risk_level": "常规复核",
        "review_priority": "常规复核",
        "summary": "图像倾向未见明显异常；如无报警症状，可结合报告文字和医生意见常规随访。",
        "evidence": ["未见明确局灶隆起、溃疡底、活动性出血或明显占位样高风险线索。"],
        "attention": [
            "正常图像不能完全替代完整胃肠镜报告，应结合检查所见、诊断意见和症状判断。",
            "若症状反复、夜间明显或伴体重下降、贫血等报警信号，即使图像倾向正常也应复核。",
        ],
        "medication_discussion": [
            "无明确症状或诊断时，不建议仅凭AI结果自行开始长期胃药。",
            "若有偶发反酸、烧心，可与医生或药师讨论短期对症方案。"
        ],
        "procedure_or_surgery": [
            "通常不提示内镜治疗或手术需求；是否复查取决于症状、既往病史和医生安排。"
        ],
        "follow_up": [
            "保留本次原始报告；若症状新发或加重，建议门诊复核。"
        ],
    },
    "gastritis": {
        "scene_name": "慢性胃炎/充血",
        "risk_level": "低风险",
        "review_priority": "常规复核",
        "summary": "图像倾向慢性胃炎或黏膜充血，建议结合幽门螺杆菌、症状和用药史评估。",
        "evidence": ["黏膜充血、发红或轻度炎症样改变更符合胃炎复核方向。"],
        "attention": [
            "重点核对报告是否写有充血、水肿、慢性炎症、胆汁反流或幽门螺杆菌相关提示。",
            "避免把普通充血直接理解为重病；应结合症状持续时间、病理和HP结果。"
        ],
        "medication_discussion": [
            "可与医生讨论是否需要抑酸药、黏膜保护剂或幽门螺杆菌检测/根除。",
            "不要自行长期叠加多种胃药；已有处方时应按医生疗程执行。"
        ],
        "procedure_or_surgery": [
            "通常不提示手术；若报告建议活检或复查，应按医生意见完善。"
        ],
        "follow_up": [
            "症状轻者可门诊随访；症状反复或HP阳性时建议规范复诊。"
        ],
    },
    "erosion": {
        "scene_name": "糜烂性胃炎",
        "risk_level": "低风险",
        "review_priority": "建议复核",
        "summary": "图像倾向糜烂或浅表黏膜损伤，需核对范围、是否出血和HP结果。",
        "evidence": ["可见浅表黏膜损伤、白苔样覆盖或局部充血糜烂线索。"],
        "attention": [
            "重点核对糜烂部位、范围、是否多发、是否伴出血点或血痂。",
            "近期服用止痛药、阿司匹林、抗凝药或饮酒较多时，应主动告知医生。"
        ],
        "medication_discussion": [
            "可与医生讨论PPI、黏膜保护剂及幽门螺杆菌检测/根除方向。",
            "有黑便、呕血或贫血时，不应只靠口服胃药观察。"
        ],
        "procedure_or_surgery": [
            "一般先以内科评估和病因处理为主；若伴活动性出血，可能需要内镜止血评估。"
        ],
        "follow_up": [
            "按报告建议复诊；若症状持续或反复出血，应提前复核。"
        ],
    },
    "ulcer": {
        "scene_name": "胃/十二指肠溃疡",
        "risk_level": "中风险",
        "review_priority": "建议复核",
        "summary": "图像倾向溃疡病变，需核对部位、大小、分期、活检和复查胃镜计划。",
        "evidence": ["存在溃疡底、白苔覆盖、边缘充血或局部凹陷样线索。"],
        "attention": [
            "重点核对溃疡位置、大小、分期、是否活动性出血、是否已活检。",
            "胃溃疡尤其需要关注病理结果和复查计划，不能只按普通胃炎处理。"
        ],
        "medication_discussion": [
            "可与医生讨论规范抑酸治疗、黏膜保护及幽门螺杆菌检测/根除。",
            "避免自行使用可能增加出血风险的止痛药；正在用抗凝/抗血小板药应告知医生。"
        ],
        "procedure_or_surgery": [
            "是否需要内镜止血、活检或复查胃镜，应由医生结合出血风险和病理决定。",
            "外科手术通常只在穿孔、梗阻、难治性出血等复杂情况评估。"
        ],
        "follow_up": [
            "按医生建议完成疗程和复查；出现黑便、呕血或腹痛加重时提前就医。"
        ],
    },
    "bleeding": {
        "scene_name": "出血/血痂/活动性出血",
        "risk_level": "高风险",
        "review_priority": "高优先级复核",
        "summary": "图像提示出血相关线索，需优先排除活动性出血、贫血和急诊内镜处理需求。",
        "evidence": ["出现血液、血痂、凝血块、渗血或出血后黏膜改变等高风险线索。"],
        "attention": [
            "重点核对是否有活动性出血、血压下降、心率增快、贫血或近期黑便。",
            "正在使用阿司匹林、抗凝药、止痛药或活血类药物时，应主动告知医生。"
        ],
        "medication_discussion": [
            "可与医生讨论PPI、止血相关处理及是否需要住院观察。",
            "不要自行长期叠加胃药或拖延就医；有呕血黑便时应先急诊评估。"
        ],
        "procedure_or_surgery": [
            "可能需要急诊或择期内镜止血、夹闭、注射、喷洒药物或进一步病因处理。",
            "是否手术取决于出血控制、病因和全身情况，不能由AI单独决定。"
        ],
        "follow_up": [
            "高风险信号消失前不建议仅居家观察；应遵医嘱复查血常规和内镜/影像。"
        ],
    },
    "polyp": {
        "scene_name": "息肉/隆起病变",
        "risk_level": "中风险",
        "review_priority": "建议复核",
        "summary": "图像提示息肉或隆起病变，需核对大小、数量、部位、形态、是否切除和病理。",
        "evidence": ["可见局灶隆起、息肉样轮廓或YOLO疑似息肉区域。"],
        "attention": [
            "重点核对息肉大小、数量、形态、蒂部、表面改变和是否已完整切除。",
            "息肉风险分层依赖病理类型，不能仅凭图像判断良恶性。"
        ],
        "medication_discussion": [
            "药物通常不能消除息肉；若伴炎症或反酸症状，可与医生讨论对症治疗。",
            "若已切除，应按医生要求关注术后出血、腹痛、发热等情况。"
        ],
        "procedure_or_surgery": [
            "医生可能根据大小、形态和部位评估内镜下切除、活检或随访。",
            "是否需要外科处理取决于病理、浸润风险和内镜切除可行性。"
        ],
        "follow_up": [
            "保存病理结果；按息肉类型、数量和大小确定复查间隔。"
        ],
    },
    "tumor_suspected": {
        "scene_name": "疑似肿瘤/占位",
        "risk_level": "高风险",
        "review_priority": "高优先级复核",
        "summary": "图像提示疑似肿瘤或占位，应尽快结合原始内镜、活检病理和专科意见复核。",
        "evidence": ["出现不规则隆起/凹陷、占位样改变、异常黏膜结构或可疑恶性线索。"],
        "attention": [
            "不要按普通胃炎或反流自行处理，应尽快核对是否已取活检及病理结果。",
            "整理原始内镜图、报告、病理、既往检查和症状时间线，便于专科判断。"
        ],
        "medication_discussion": [
            "药物只能用于缓解伴随炎症、疼痛或反酸症状，不能替代病理诊断。",
            "不要因症状缓解而推迟专科复核或病理追踪。"
        ],
        "procedure_or_surgery": [
            "可能需要活检、放大内镜、超声内镜、影像分期、内镜切除或外科评估。",
            "治疗方式必须由医生结合病理性质、浸润深度、位置和全身情况决定。"
        ],
        "follow_up": [
            "若报告写有活检待病理，应优先追踪病理；若出现吞咽困难、消瘦或出血，应提高优先级。"
        ],
    },
    "barrett_reflux": {
        "scene_name": "Barrett食管/反流性食管炎",
        "risk_level": "中风险",
        "review_priority": "建议复核",
        "summary": "图像倾向Barrett食管或反流性食管炎，需结合LA分级、病理和反流症状判断。",
        "evidence": ["食管下段黏膜改变、柱状上皮样改变或反流性炎症线索。"],
        "attention": [
            "Barrett相关判断需要关注病理是否提示肠化生或不典型增生。",
            "反流性食管炎应核对LA分级、裂孔疝、症状频率和既往用药反应。"
        ],
        "medication_discussion": [
            "可与医生讨论PPI等抑酸治疗、疗程和复查计划。",
            "长期用药应由医生评估最低有效剂量、复发风险和药物相互作用。"
        ],
        "procedure_or_surgery": [
            "是否需要消融、内镜切除或抗反流手术，取决于病理、并发症和客观反流证据。",
            "单张图片不足以决定手术，应结合pH阻抗、测压和内镜报告。"
        ],
        "follow_up": [
            "若存在Barrett或不典型增生，应按专科随访方案复查。"
        ],
    },
    "varices": {
        "scene_name": "静脉曲张",
        "risk_level": "高风险",
        "review_priority": "高优先级复核",
        "summary": "图像提示静脉曲张风险，应结合肝病史、门脉高压和出血风险专科复核。",
        "evidence": ["可见曲张血管样隆起、蓝紫色血管结构或出血风险相关线索。"],
        "attention": [
            "静脉曲张不是普通GERD，应核对肝病史、门脉高压、红色征和既往出血史。",
            "有呕血、黑便、头晕乏力或血压下降时，应急诊处理。"
        ],
        "medication_discussion": [
            "是否使用非选择性β受体阻滞剂等药物，应由医生结合血压、心率和肝功能决定。",
            "不要自行使用可能增加出血风险的止痛药、抗凝药或活血类药物。"
        ],
        "procedure_or_surgery": [
            "医生可能评估内镜套扎、硬化治疗或门脉高压相关处理。",
            "反复出血或高风险情况可能需要进一步介入/专科治疗评估。"
        ],
        "follow_up": [
            "建议消化专科或肝病专科制定出血风险分层和随访计划。"
        ],
    },
    "low_quality": {
        "scene_name": "质量差/非内镜图/报告单截图",
        "risk_level": "无法分层",
        "review_priority": "需补充资料",
        "summary": "当前材料质量或类型不足，不建议给出疾病轻重判断；请补充清晰内镜图或报告文字。",
        "evidence": ["图片可能模糊、反光、过暗、为整张报告单或不属于可直接图像诊断的材料。"],
        "attention": [
            "不要把质量差图片硬判为重病或正常，应先补充资料。",
            "若是报告单截图，优先使用OCR或手动粘贴检查所见、诊断意见、病理和建议文字。"
        ],
        "medication_discussion": [
            "当前不适合仅凭图片给药物方向；需要基于报告文字、症状和医生诊断讨论。"
        ],
        "procedure_or_surgery": [
            "当前不适合判断是否需要内镜治疗或手术；请上传清晰关键图或补充报告。"
        ],
        "follow_up": [
            "建议重新上传原始内镜截图，或裁剪报告中的关键内镜小图后再分析。"
        ],
    },
    "model_pending": {
        "scene_name": "多病种模型待训练",
        "risk_level": "无法分层",
        "review_priority": "需补充模型",
        "summary": "多病种图像模型尚未可用，当前结果只能依赖YOLO、OCR和规则建议。",
        "evidence": ["未加载可用的多病种分类模型。"],
        "attention": [
            "请先整理医生确认样本并训练多病种分类模型，再用于疾病场景判断。",
            "未训练模型不能排除肿瘤、出血、静脉曲张等高风险病变。"
        ],
        "medication_discussion": [
            "模型待训练时不提供基于图像类别的用药方向，应以报告文字和医生意见为准。"
        ],
        "procedure_or_surgery": [
            "模型待训练时不判断内镜治疗或手术需求。"
        ],
        "follow_up": [
            "继续使用OCR报告结构化分析和医生复核闭环积累样本。"
        ],
    },
}


def confidence_level(confidence: float | None) -> str:
    value = float(confidence or 0.0)
    if value >= 0.75:
        return "高"
    if value >= 0.50:
        return "中"
    return "低"


def build_scene_advice(
    label_id: str | None,
    *,
    confidence: float | None = None,
    source: str = "image_model",
    extra_evidence: list[str] | None = None,
) -> dict[str, Any]:
    """Return differentiated, structured doctor-review advice for one scene."""

    scene_id = label_id or "unknown"
    template = deepcopy(SCENE_ADVICE.get(scene_id) or SCENE_ADVICE["model_pending"])
    if scene_id not in SCENE_ADVICE:
        template["scene_name"] = str(label_id or "未知场景")
        template["summary"] = "当前类别未纳入规则库，建议医生结合原始图像和报告文字复核。"

    evidence = list(template.get("evidence", []))
    if extra_evidence:
        evidence.extend(str(item) for item in extra_evidence if item)
    confidence_text = confidence_level(confidence)
    limitations = []
    if confidence is not None and float(confidence) < 0.50 and scene_id not in {"low_quality", "model_pending"}:
        limitations.append("图像分类可信度偏低，建议以医生复核、OCR报告文字和原始内镜报告为主。")

    recommendations = []
    for key in ("attention", "medication_discussion", "procedure_or_surgery", "follow_up"):
        values = template.get(key, [])
        if values:
            recommendations.append(values[0])

    return {
        "scene_id": scene_id,
        "scene_name": template["scene_name"],
        "risk_level": template["risk_level"],
        "review_priority": template["review_priority"],
        "confidence_level": confidence_text,
        "confidence": round(float(confidence or 0.0), 4),
        "summary": template["summary"],
        "evidence": list(dict.fromkeys(evidence)),
        "attention": template.get("attention", []),
        "medication_discussion": template.get("medication_discussion", []),
        "procedure_or_surgery": template.get("procedure_or_surgery", []),
        "follow_up": template.get("follow_up", []),
        "red_flags": DEFAULT_REDFLAGS,
        "recommendations": list(dict.fromkeys(recommendations)),
        "limitations": limitations,
        "source": source,
        "disclaimer": DISCLAIMER,
    }
