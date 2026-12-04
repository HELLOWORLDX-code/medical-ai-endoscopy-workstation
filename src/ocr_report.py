"""OCR and rule-based structure extraction for endoscopy reports."""

from __future__ import annotations

from functools import lru_cache
from io import BytesIO
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


OCR_NOTICE = "结果仅为AI辅助提示，不能替代医生诊断、处方或手术决定。"
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RULES_PATH = ROOT / "rules" / "endoscopy_rules.json"


SCENARIO_ADVICE: dict[str, dict[str, Any]] = {
    "insufficient_text": {
        "name": "OCR文字不足/需补充报告文字",
        "risk_level": "无法分层",
        "priority": 0,
        "keywords": [],
        "why": "未获得足够的检查所见、诊断意见或建议文字，不能把空文本当作有效报告分析。",
        "attention": [
            "请优先裁剪报告中的“检查所见、诊断意见、建议/处理意见”区域，或直接手动粘贴这些文字。",
            "不要根据空白OCR结果判断病情轻重，也不要让系统给出具体用药或手术判断。",
        ],
        "medication": [
            "OCR文字不足时不建议给出药物方向；如已有医生处方，应以医生处方为准。",
        ],
        "procedure": [
            "OCR文字不足时不能判断是否需要活检、复查胃镜、内镜治疗或手术。",
        ],
        "followup": [
            "补充清晰文字后重新分析；如有呕血、黑便、贫血、吞咽困难、体重下降等报警信号，应直接就医。",
        ],
    },
    "tumor_suspected": {
        "name": "疑似肿瘤/占位/恶性风险",
        "risk_level": "高风险",
        "priority": 100,
        "keywords": ["肿瘤", "占位", "新生物", "癌", "ca", "恶性", "不典型增生", "高级别上皮内瘤变"],
        "why": "报告出现占位、癌、恶性或高级别异常词，处理重点应转为专科复核和病理依据。",
        "attention": [
            "优先核对病灶部位、大小、形态、是否取活检以及病理结果，不建议按普通胃炎自行拖延处理。",
            "整理既往胃镜、病理、影像、症状变化和体重变化，便于消化内镜/肿瘤相关专科判断。",
        ],
        "medication": [
            "抑酸药或黏膜保护剂只能缓解相关症状，不能替代病理诊断或肿瘤分期。",
            "是否用药应由医生结合出血、疼痛、进食情况和合并疾病决定。",
        ],
        "procedure": [
            "可能需要进一步活检、病理复核、放大/染色内镜、超声内镜或影像分期；是否内镜切除/手术由专科决定。",
        ],
        "followup": [
            "如伴吞咽困难、黑便、呕血、贫血或体重下降，应尽快复诊或急诊评估。",
        ],
    },
    "precancerous_pathology": {
        "name": "癌前病理/上皮内瘤变需专科随访",
        "risk_level": "中高风险",
        "priority": 90,
        "keywords": ["低级别上皮内瘤变", "上皮内瘤变", "异型增生", "腺瘤样改变", "肠上皮化生伴异型"],
        "why": "报告或病理出现上皮内瘤变、异型增生或萎缩肠化伴异常时，重点应放在病理复核、分层随访和是否需要内镜处理。",
        "attention": [
            "请核对病理等级、取材部位、是否完整切除、是否存在高级别病变或可见病灶。",
            "这类结果不宜只按普通胃炎处理，应由消化内镜/病理医生结合原始切片和内镜图像复核。",
        ],
        "medication": [
            "抑酸或黏膜保护只能处理症状和炎症，不能替代病理复核或内镜随访。",
            "如合并幽门螺杆菌阳性，可与医生讨论规范根除方案和复查时间。",
        ],
        "procedure": [
            "是否需要放大内镜、染色内镜、再次活检、EMR/ESD或更密切随访，应由专科结合病理等级决定。",
        ],
        "followup": [
            "建议保存病理报告、内镜图片和既往检查结果；如出现黑便、贫血、体重下降或持续疼痛，应尽快复诊。",
        ],
    },
    "active_bleeding_ulcer": {
        "name": "活动性出血/深溃疡",
        "risk_level": "高风险",
        "priority": 92,
        "keywords": ["活动性出血", "出血", "渗血", "呕血", "黑便", "血痂", "forrest", "深溃疡", "穿孔", "露血管"],
        "why": "报告提示出血或深溃疡时，需要优先排除活动性出血、穿孔和住院/内镜处理需求。",
        "attention": [
            "重点看是否写有活动性出血、血痂、露血管、Forrest分级、穿孔风险或贫血表现。",
            "避免自行服用可能增加出血风险的止痛药、抗凝药或活血类药物；正在用药需主动告知医生。",
        ],
        "medication": [
            "可与医生讨论PPI抑酸、黏膜保护、幽门螺杆菌检测/根除以及必要的止血相关处理。",
            "有黑便、呕血、头晕乏力或血压下降时，不应只在家吃胃药观察。",
        ],
        "procedure": [
            "活动性出血、反复出血、深溃疡或穿孔风险可能需要急诊/择期内镜处理或住院观察。",
        ],
        "followup": [
            "按医生要求复查血常规、便潜血、病理或复查胃镜，观察溃疡愈合情况。",
        ],
    },
    "gastric_duodenal_ulcer": {
        "name": "胃/十二指肠溃疡",
        "risk_level": "中风险",
        "priority": 82,
        "keywords": ["胃角溃疡", "胃窦溃疡", "胃体溃疡", "十二指肠溃疡", "球部溃疡", "溃疡", "溃疡a1", "溃疡a2", "溃疡h1", "溃疡h2", "溃疡s1", "溃疡s2", "a1期", "a2期", "h1期", "h2期"],
        "why": "报告提示明确溃疡但未出现活动性出血等高危词，重点是病因、抑酸修复和复查。",
        "attention": [
            "核对溃疡部位、大小、分期、边缘形态、是否取活检以及是否伴幽门螺杆菌感染。",
            "避免饮酒、辛辣刺激、熬夜和自行长期服用NSAIDs止痛药。",
        ],
        "medication": [
            "可与医生讨论PPI疗程、黏膜保护剂和幽门螺杆菌检测/根除；不要自行中断疗程。",
        ],
        "procedure": [
            "胃溃疡、形态不典型或医生建议活检时，应按医嘱等待病理并安排复查；普通溃疡通常不是直接手术路径。",
        ],
        "followup": [
            "如疼痛加重、黑便、呕血或贫血，应提高就医优先级。",
        ],
    },
    "varices": {
        "name": "食管/胃底静脉曲张",
        "risk_level": "高风险",
        "priority": 88,
        "keywords": ["静脉曲张", "曲张静脉", "红色征", "门脉高压", "套扎", "硬化治疗", "varices"],
        "why": "静脉曲张与门脉高压和消化道出血风险相关，不能按普通胃炎或反流处理。",
        "attention": [
            "建议结合肝病史、血小板、凝血功能、肝功能、既往出血史和原始内镜报告复核风险。",
            "不要自行使用增加出血风险的药物；如正在用阿司匹林、抗凝药等需告知医生。",
        ],
        "medication": [
            "是否需要非选择性β受体阻滞剂、抑酸或其他药物，应由消化/肝病专科结合血压心率和肝功能决定。",
        ],
        "procedure": [
            "是否需要套扎、硬化治疗、住院或介入评估取决于曲张程度、红色征和出血风险。",
        ],
        "followup": [
            "呕血、黑便、头晕乏力或血压下降时应急诊处理。",
        ],
    },
    "polyp_resected": {
        "name": "息肉已切除/钳除",
        "risk_level": "中风险",
        "priority": 78,
        "keywords": ["息肉已切除", "已切除", "已钳除", "钳除", "电切", "emr", "esd", "切除送检"],
        "why": "报告提示息肉已经处理，重点不再是是否发现息肉，而是病理结果和复查间隔。",
        "attention": [
            "核对息肉数量、大小、部位、切除方式和是否完整切除。",
            "重点等待或补充病理结果，病理类型会决定复查间隔和后续处理。",
        ],
        "medication": [
            "如切除后有黏膜创面，可与医生讨论短期抑酸或黏膜保护；具体用药取决于部位、创面和出血风险。",
        ],
        "procedure": [
            "已切除息肉通常不再讨论立即手术；若病理提示高级别异常或切缘问题，需专科进一步评估。",
        ],
        "followup": [
            "按医生根据病理、大小和数量安排复查胃镜/肠镜时间。",
        ],
    },
    "polyp_unresected": {
        "name": "息肉/隆起病变待处理",
        "risk_level": "中风险",
        "priority": 74,
        "keywords": ["息肉", "多发息肉", "息肉样", "隆起", "隆起性病变", "亚蒂", "广基"],
        "why": "报告提示息肉或隆起病变，但未明确已切除，重点是大小、数量、部位和是否需要病理/内镜处理。",
        "attention": [
            "核对息肉大小、数量、部位、形态和表面是否糜烂/出血。",
            "较大、多发、广基或形态不规则息肉需要更积极复核；良恶性仍需病理判断。",
        ],
        "medication": [
            "药物通常不能让息肉消失；如合并胃炎或反流症状，可与医生讨论对症用药。",
        ],
        "procedure": [
            "是否内镜下切除、活检或随访观察，由医生结合大小、形态、部位和病理风险决定。",
        ],
        "followup": [
            "建议保存原始报告和内镜图片，按医生安排病理或复查。",
        ],
    },
    "biopsy_pending": {
        "name": "活检/病理待回报",
        "risk_level": "中风险",
        "priority": 72,
        "keywords": ["活检", "送病理", "送检", "组织学", "病理复核", "待病理", "病理待回报", "取材"],
        "why": "报告提示已取活检、送检或需要病理复核时，不能只按症状或单张图片下结论，后续处理要等待病理依据。",
        "attention": [
            "核对活检部位、取材数量、报告是否写明病灶大小和形态，并关注病理回报时间。",
            "如果同时出现占位、癌、恶性、高级别上皮内瘤变等词，应按更高风险路径尽快专科复核。",
        ],
        "medication": [
            "病理待回报期间，用药只能按医生对症处理，不能用药物结论替代良恶性判断。",
        ],
        "procedure": [
            "是否需要再次内镜、内镜下切除或手术，应在病理结果出来后由专科综合决定。",
        ],
        "followup": [
            "建议主动追踪病理报告；若有黑便、呕血、贫血、吞咽困难或体重下降，应提高复诊优先级。",
        ],
    },
    "barrett": {
        "name": "Barrett食管/肠化相关随访",
        "risk_level": "中风险",
        "priority": 76,
        "keywords": ["barrett", "barret", "巴雷特", "食管肠化", "食管柱状上皮", "齿状线柱状上皮", "齿状线异常"],
        "why": "Barrett食管或食管柱状上皮化生提示需要结合病理和随访策略，不能只按普通反酸处理。",
        "attention": [
            "核对病理是否存在肠化生、不典型增生或早癌线索。",
            "记录反流症状、吸烟饮酒、肥胖和家族史，有助于医生制定随访计划。",
        ],
        "medication": [
            "可与医生讨论规范抑酸治疗控制反流和炎症，但药物不能替代病理和内镜随访。",
        ],
        "procedure": [
            "是否需要消融、内镜切除或密切随访取决于是否存在不典型增生和可见病灶。",
        ],
        "followup": [
            "按病理风险制定随访间隔；出现吞咽困难、体重下降或出血信号应尽快复核。",
        ],
    },
    "reflux_esophagitis_severe": {
        "name": "中重度反流性食管炎",
        "risk_level": "中风险",
        "priority": 64,
        "keywords": ["la-c", "la c", "la-d", "la d", "c级", "d级", "重度食管炎", "中重度", "反流性食管炎c", "反流性食管炎d"],
        "why": "报告提示中重度反流性食管炎，需要规范抑酸治疗、复查和并发症评估。",
        "attention": [
            "结合烧心、反酸、夜间症状、吞咽困难、裂孔疝和既往用药反应综合判断。",
            "若有吞咽困难、体重下降、贫血或出血，应提高复核优先级。",
        ],
        "medication": [
            "可与医生讨论PPI疗程、剂量、服药时间和复查计划；夜间症状可讨论辅助方案。",
        ],
        "procedure": [
            "药物效果差、客观反流证据明确或合并结构问题时，可由专科评估抗反流治疗适应证。",
        ],
        "followup": [
            "按医生建议复查胃镜或完善pH阻抗/食管测压。",
        ],
    },
    "reflux_esophagitis_mild": {
        "name": "轻中度反流性食管炎",
        "risk_level": "低风险",
        "priority": 55,
        "keywords": ["反流性食管炎", "la-a", "la a", "la-b", "la b", "a级", "b级", "轻度食管炎"],
        "why": "报告提示轻中度反流性食管炎时，重点是症状管理、规范抑酸和生活方式调整；没有报警信号时通常不直接进入手术路径。",
        "attention": [
            "记录烧心、反酸、夜间症状、吞咽不适和诱发食物，复诊时便于医生判断疗效。",
            "若出现吞咽困难、体重下降、贫血、黑便或呕血，应尽快复核，不能按普通反流观察。",
        ],
        "medication": [
            "可与医生讨论PPI或其他抑酸方案的疗程、服药时间和停药/减量计划。",
        ],
        "procedure": [
            "轻中度反流性食管炎通常先规范药物和生活方式管理；是否进一步检查由症状、复发和医生评估决定。",
        ],
        "followup": [
            "如症状反复、药物效果差或合并裂孔疝线索，可按医生建议完善pH阻抗、测压或复查内镜。",
        ],
    },
    "erosive_gastritis": {
        "name": "糜烂性胃炎/胃窦散在糜烂",
        "risk_level": "低风险",
        "priority": 52,
        "keywords": ["糜烂性胃炎", "糜烂", "散在糜烂", "胃窦糜烂", "充血糜烂", "点片状糜烂"],
        "why": "报告提示糜烂或充血糜烂，重点是病因控制、症状管理和必要复查，不应直接判为重病。",
        "attention": [
            "核对是否合并幽门螺杆菌阳性、胆汁反流、NSAIDs用药、饮酒或不规律饮食。",
            "如只是散在糜烂且无报警信号，通常按门诊随访和病因处理。",
        ],
        "medication": [
            "可与医生讨论抑酸药、黏膜保护剂、促动力药或幽门螺杆菌检测/根除方向。",
        ],
        "procedure": [
            "单纯糜烂性胃炎通常不需要手术；如反复出血、形态不典型或医生建议活检，则按医嘱处理。",
        ],
        "followup": [
            "若症状持续、黑便、贫血或体重下降，应复诊评估。",
        ],
    },
    "atrophy_metaplasia": {
        "name": "萎缩/肠化相关胃炎随访",
        "risk_level": "中风险",
        "priority": 60,
        "keywords": ["萎缩", "萎缩性胃炎", "肠化", "肠上皮化生", "胃黏膜萎缩", "腺体萎缩"],
        "why": "报告提示胃黏膜萎缩或肠化时，重点是病理分层、幽门螺杆菌管理和内镜随访，不应简单归为普通浅表性胃炎。",
        "attention": [
            "核对萎缩/肠化的部位和范围，是否合并异型增生、家族史或幽门螺杆菌阳性。",
            "普通萎缩或肠化不等于癌，但需要比普通胃炎更规范地随访和复核。",
        ],
        "medication": [
            "可与医生讨论幽门螺杆菌检测/根除、黏膜保护和症状控制；药物不能逆转所有病理风险。",
        ],
        "procedure": [
            "是否需要染色内镜、放大内镜、定期复查或再次活检，应由医生根据病理和范围决定。",
        ],
        "followup": [
            "建议保存病理报告并按医生建议复查；如出现体重下降、贫血、黑便或持续疼痛，应尽快复诊。",
        ],
    },
    "chronic_gastritis_pathology": {
        "name": "慢性胃炎/病理炎症",
        "risk_level": "低风险",
        "priority": 46,
        "keywords": ["慢性胃炎", "非萎缩性胃炎", "慢性非萎缩性胃炎", "浅表性胃炎", "慢性炎症", "病理提示慢性", "炎细胞浸润", "萎缩性胃炎"],
        "why": "报告或病理提示慢性炎症，通常需要结合症状、幽门螺杆菌和萎缩/肠化情况管理。",
        "attention": [
            "核对是否有萎缩、肠化、异型增生、幽门螺杆菌结果和家族史。",
            "普通慢性炎症不等于癌；但萎缩、肠化或不典型增生需要更规范随访。",
        ],
        "medication": [
            "可与医生讨论幽门螺杆菌检测/根除、黏膜保护、促动力或短期抑酸等方向。",
        ],
        "procedure": [
            "普通慢性胃炎通常不需要内镜治疗或手术；是否复查取决于萎缩/肠化、症状和医生建议。",
        ],
        "followup": [
            "规律饮食，避免酒精和长期自行叠加胃药；症状加重或出现报警信号需复诊。",
        ],
    },
    "hp_positive": {
        "name": "幽门螺杆菌阳性",
        "risk_level": "低风险",
        "priority": 44,
        "keywords": ["hp阳性", "hp(+)", "hp（+）", "hp +", "幽门螺杆菌阳性", "幽门螺旋杆菌阳性", "c13阳性", "c14阳性", "碳13阳性", "碳14阳性"],
        "why": "幽门螺杆菌阳性会影响胃炎、溃疡和复发风险，建议按医生方案规范处理。",
        "attention": [
            "告知医生过敏史、既往根除治疗史、抗生素使用史和同住家属情况。",
        ],
        "medication": [
            "根除方案需由医生结合当地耐药、过敏史和既往用药决定，不建议自行拼药或中断疗程。",
        ],
        "procedure": [
            "HP阳性本身通常不是手术指征；重点是规范根除和复查。",
        ],
        "followup": [
            "按医嘱在合适时间复查呼气试验或其他检测确认是否根除。",
        ],
    },
    "normal_or_mild": {
        "name": "未见明显异常/轻度改变",
        "risk_level": "常规复核",
        "priority": 20,
        "keywords": ["未见明显异常", "未见异常", "大致正常", "轻度", "少许", "散在"],
        "why": "报告未提示明确高危病变，建议以症状管理和常规随访为主。",
        "attention": [
            "如无报警症状，可按医生建议常规随访；若症状持续或加重，即使报告轻度也需复核。",
            "记录反酸、腹痛、黑便、吞咽困难、体重变化等症状。",
        ],
        "medication": [
            "偶发反酸或腹胀可与医生/药师讨论短期对症方案；不建议长期自行连续用药。",
        ],
        "procedure": [
            "通常不需要手术或内镜治疗；是否复查取决于症状和医生建议。",
        ],
        "followup": [
            "保持规律饮食，避免酒精、夜宵、过饱和诱发症状的食物。",
        ],
    },
}


def load_rules(path: str | Path = DEFAULT_RULES_PATH) -> dict[str, Any]:
    rules_path = Path(path)
    return json.loads(rules_path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _paddle_ocr() -> Any:
    from paddleocr import PaddleOCR

    try:
        return PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
    except TypeError:
        return PaddleOCR(lang="ch")


def _coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore")
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return "\n".join(_coerce_text(item) for item in value.values())
    if isinstance(value, (list, tuple, set)):
        return "\n".join(_coerce_text(item) for item in value)
    return str(value)


OCR_SYMBOL_TRANSLATION = str.maketrans(
    {
        "（": "(",
        "）": ")",
        "＋": "+",
        "－": "-",
        "—": "-",
        "–": "-",
        "﹣": "-",
        "：": ":",
        "；": ";",
        "，": ",",
        "。": ".",
        "　": " ",
    }
)


def _normalise_text(text: Any) -> str:
    text = _coerce_text(text)
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(OCR_SYMBOL_TRANSLATION)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _flatten_ocr_result(result: Any) -> list[str]:
    lines: list[str] = []
    if not result:
        return lines
    if isinstance(result, dict):
        for key in ("rec_texts", "texts"):
            values = result.get(key)
            if isinstance(values, list):
                lines.extend(str(v) for v in values if str(v).strip())
        return lines
    if isinstance(result, list):
        for item in result:
            if isinstance(item, dict):
                lines.extend(_flatten_ocr_result(item))
            elif isinstance(item, list):
                if len(item) >= 2 and isinstance(item[1], (tuple, list)) and item[1]:
                    lines.append(str(item[1][0]))
                else:
                    lines.extend(_flatten_ocr_result(item))
            elif isinstance(item, tuple) and item:
                lines.append(str(item[0]))
    return [line.strip() for line in lines if line and line.strip()]


def _image_from_bytes(file_bytes: bytes) -> Image.Image:
    return Image.open(BytesIO(file_bytes)).convert("RGB")


def _pdf_pages(file_bytes: bytes, max_pages: int = 3) -> list[Image.Image]:
    try:
        import fitz
    except Exception as exc:
        raise RuntimeError("PDF识别需要 PyMuPDF 组件，请重新运行一键安装或手动安装 pymupdf。") from exc
    pages: list[Image.Image] = []
    doc = fitz.open(stream=file_bytes, filetype="pdf")
    try:
        for page in doc[:max_pages]:
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            pages.append(img)
    finally:
        doc.close()
    return pages


def ocr_report_file(file_bytes: bytes, file_name: str) -> dict[str, Any]:
    """Run PaddleOCR over an uploaded image or PDF and return structured OCR text."""
    suffix = Path(file_name).suffix.lower()
    warnings: list[str] = []
    try:
        if suffix == ".pdf":
            images = _pdf_pages(file_bytes)
            if not images:
                return {"available": False, "text": "", "warnings": ["PDF没有可识别页面。"], "notice": OCR_NOTICE}
        else:
            images = [_image_from_bytes(file_bytes)]
    except Exception as exc:
        return {"available": False, "text": "", "warnings": [str(exc)], "notice": OCR_NOTICE}

    try:
        ocr = _paddle_ocr()
    except Exception as exc:
        return {
            "available": False,
            "text": "",
            "warnings": [f"PaddleOCR暂不可用：{exc}。仍可手动粘贴或修改报告文字后分析。"],
            "notice": OCR_NOTICE,
        }

    all_lines: list[str] = []
    for index, image in enumerate(images, 1):
        try:
            result = ocr.ocr(np.array(image), cls=True)
        except TypeError:
            result = ocr.ocr(np.array(image))
        except Exception as exc:
            warnings.append(f"第{index}页/图OCR失败：{exc}")
            continue
        lines = _flatten_ocr_result(result)
        if suffix == ".pdf" and len(images) > 1:
            all_lines.append(f"--- 第{index}页 ---")
        all_lines.extend(lines)

    text = _normalise_text("\n".join(all_lines))
    if not text:
        warnings.append("未识别到有效文字，可尝试更清晰的图片/PDF，或手动粘贴报告文字。")
    return {"available": bool(text), "text": text, "warnings": warnings, "notice": OCR_NOTICE}


def _first_match(text: str, patterns: list[str]) -> str:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return match.group(1).strip(" ：:，,；;。")
    return ""


def _section(text: str, labels: list[str], stop_labels: list[str]) -> str:
    label_pattern = "|".join(re.escape(label) for label in labels)
    stop_pattern = "|".join(re.escape(label) for label in stop_labels)
    pattern = rf"(?:{label_pattern})\s*[:：]?\s*(.+?)(?=\n?\s*(?:{stop_pattern})\s*[:：]?|$)"
    match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    value = re.sub(r"\s+", " ", match.group(1)).strip(" ：:，,；;。")
    return value[:600]


def extract_report_fields(text: Any) -> dict[str, str]:
    text = _normalise_text(text)
    fields = {
        "姓名": _first_match(text, [r"姓名\s*[:：]\s*([^\s，,；;]{1,12})", r"患者姓名\s*[:：]\s*([^\s，,；;]{1,12})"]),
        "年龄": _first_match(text, [r"年龄\s*[:：]?\s*(\d{1,3})\s*岁?", r"(\d{1,3})\s*岁"]),
        "检查项目": _first_match(text, [r"检查项目\s*[:：]\s*([^\n；;]{2,40})", r"项目\s*[:：]\s*([^\n；;]{2,40})"]),
        "检查所见": "",
        "诊断意见": "",
        "原始建议": "",
    }
    if not fields["检查项目"]:
        if any(token in text for token in ("胃镜", "上消化道内镜", "电子胃镜")):
            fields["检查项目"] = "电子胃镜/上消化道内镜"
        elif "肠镜" in text or "结肠镜" in text:
            fields["检查项目"] = "肠镜/结肠镜"
    fields["检查所见"] = _section(
        text,
        ["检查所见", "内镜所见", "镜下所见", "胃镜所见", "所见"],
        ["诊断意见", "内镜诊断", "诊断", "印象", "建议", "处理意见", "报告医师", "检查医生"],
    )
    fields["诊断意见"] = _section(
        text,
        ["诊断意见", "内镜诊断", "诊断", "印象"],
        ["建议", "处理意见", "报告医师", "检查医生", "报告日期", "备注"],
    )
    fields["原始建议"] = _section(
        text,
        ["建议", "处理意见", "医嘱", "意见"],
        ["报告医师", "检查医生", "报告日期", "备注", "声明"],
    )
    return fields


def apply_rules(text: Any, rules_payload: dict[str, Any] | None = None) -> dict[str, Any]:
    rules_payload = rules_payload or load_rules()
    clean_text = _normalise_text(text)
    matches: list[dict[str, Any]] = []
    suggestions: list[str] = []
    for rule in rules_payload.get("rules", []):
        matched = []
        for keyword in rule.get("keywords", []):
            if _keyword_hits(clean_text, [str(keyword)]):
                matched.append(str(keyword))
        if not matched:
            continue
        item = {
            "id": rule.get("id", ""),
            "name": rule.get("name", ""),
            "risk_level": rule.get("risk_level", "常规复核"),
            "priority": int(rule.get("priority", 0)),
            "matched_keywords": matched[:8],
            "suggestions": rule.get("suggestions", []),
        }
        matches.append(item)
        for suggestion in item["suggestions"]:
            if suggestion not in suggestions:
                suggestions.append(suggestion)
    matches.sort(key=lambda row: row["priority"], reverse=True)
    risk_level = "常规复核"
    if matches:
        risk_level = matches[0]["risk_level"]
    if not suggestions:
        suggestions = [
            "未命中明确高风险关键词，建议结合原始报告、症状和医生意见常规复核。",
            "如存在呕血、黑便、贫血、吞咽困难、体重下降或持续疼痛，应尽快就医。",
        ]
    return {
        "risk_level": risk_level,
        "matches": matches,
        "suggestions": suggestions,
        "notice": rules_payload.get("notice", OCR_NOTICE),
        "rules_version": rules_payload.get("version", ""),
    }


def _field_context(fields: dict[str, str]) -> str:
    values = [fields.get("检查所见", ""), fields.get("诊断意见", ""), fields.get("原始建议", "")]
    return "\n".join(value for value in values if value).strip()


NEGATION_TERMS = (
    "未见明显",
    "未发现明显",
    "未提示明显",
    "无明显",
    "未见活动性",
    "未发现活动性",
    "无活动性",
    "未见",
    "未发现",
    "未提示",
    "没有",
    "否认",
    "未查见",
    "未检出",
    "排除",
)

NEGATION_CANCEL_TERMS = ("不能排除", "不排除", "未能排除", "不能除外", "不除外")
NEGATION_BOUNDARY_PATTERN = re.compile(r"[。；;，,：:\n\r!?！？.]")
POST_NEGATION_TERMS = ("未见", "未发现", "未提示", "未检出", "未查见", "阴性", "(-)", "无")
POST_NEGATION_BOUNDARY_PATTERN = re.compile(r"[。；;，,\n\r!?！？.]")


def _is_negated_keyword(text: str, start: int) -> bool:
    prefix = text[max(0, start - 24) : start].lower()
    boundary_matches = list(NEGATION_BOUNDARY_PATTERN.finditer(prefix))
    if boundary_matches:
        prefix = prefix[boundary_matches[-1].end() :]
    prefix = re.sub(r"\s+", "", prefix)
    if not prefix:
        return False
    if any(term in prefix for term in NEGATION_CANCEL_TERMS):
        return False
    if prefix.endswith(("无", "非")):
        return True
    return any(term in prefix for term in NEGATION_TERMS)


def _is_post_negated_keyword(text: str, end: int) -> bool:
    suffix = text[end : end + 24].lower()
    boundary = POST_NEGATION_BOUNDARY_PATTERN.search(suffix)
    if boundary:
        suffix = suffix[: boundary.start()]
    suffix = unicodedata.normalize("NFKC", suffix).translate(OCR_SYMBOL_TRANSLATION)
    suffix = re.sub(r"\s+", "", suffix).lstrip(":：-—–()（）[]【】")
    if not suffix:
        return False
    if any(suffix.startswith(term) for term in NEGATION_CANCEL_TERMS):
        return False
    return any(suffix.startswith(term) for term in POST_NEGATION_TERMS)


def _keyword_regex(keyword: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(keyword).lower()).translate(OCR_SYMBOL_TRANSLATION)
    chars = [re.escape(char) for char in normalized if not char.isspace()]
    return r"\s*".join(chars)


def _next_nonspace(text: str, start: int, count: int) -> str:
    tail = re.sub(r"\s+", "", text[start:])
    return tail[:count]


def _keyword_hits(text: str, keywords: list[str]) -> list[str]:
    haystack = text.lower()
    hits: list[str] = []
    for keyword in keywords:
        needle = unicodedata.normalize("NFKC", str(keyword).lower()).translate(OCR_SYMBOL_TRANSLATION)
        pattern = _keyword_regex(needle)
        if not pattern:
            continue
        for match in re.finditer(pattern, haystack):
            if _is_negated_keyword(haystack, match.start()):
                continue
            if _is_post_negated_keyword(haystack, match.end()):
                continue
            if needle == "癌" and _next_nonspace(haystack, match.end(), 1) == "前":
                continue
            if needle == "出血" and _next_nonspace(haystack, match.end(), 2) == "风险":
                continue
            if keyword not in hits:
                hits.append(keyword)
            break
    return hits


def detect_report_scenario(text: Any, fields: dict[str, str]) -> dict[str, Any]:
    """Classify the report into one clinical review scenario."""
    clean_text = _normalise_text(text)
    field_context = _field_context(fields)
    context = "\n".join(value for value in (field_context, clean_text) if value)
    if len(re.sub(r"\s+", "", context)) < 8:
        scenario = SCENARIO_ADVICE["insufficient_text"]
        return {
            "id": "insufficient_text",
            "name": scenario["name"],
            "risk_level": scenario["risk_level"],
            "priority": scenario["priority"],
            "confidence": "低",
            "matched_keywords": [],
            "why": scenario["why"],
        }

    candidates: list[dict[str, Any]] = []
    for scenario_id, scenario in SCENARIO_ADVICE.items():
        if scenario_id == "insufficient_text":
            continue
        hits = _keyword_hits(context, scenario.get("keywords", []))
        if not hits:
            continue
        score = int(scenario["priority"]) + min(len(hits), 5) * 2
        if scenario_id == "polyp_resected" and _keyword_hits(context, ["未切除", "待切除", "建议切除"]):
            score -= 10
        if scenario_id == "polyp_unresected" and _keyword_hits(context, ["已切除", "已钳除", "钳除", "切除送检"]):
            score -= 20
        candidates.append(
            {
                "id": scenario_id,
                "name": scenario["name"],
                "risk_level": scenario["risk_level"],
                "priority": scenario["priority"],
                "score": score,
                "matched_keywords": hits[:10],
                "why": scenario["why"],
            }
        )
    if not candidates:
        scenario = SCENARIO_ADVICE["normal_or_mild"]
        return {
            "id": "normal_or_mild",
            "name": scenario["name"],
            "risk_level": scenario["risk_level"],
            "priority": scenario["priority"],
            "confidence": "低",
            "matched_keywords": [],
            "why": "未命中明确疾病场景，按常规复核路径处理；建议补充完整诊断意见提高准确性。",
        }

    candidates.sort(key=lambda row: row["score"], reverse=True)
    primary = candidates[0]
    primary["confidence"] = "高" if len(primary["matched_keywords"]) >= 2 else "中"
    primary["secondary"] = candidates[1:4]
    return primary


def build_report_scene_advice(scenario_id: str, fields: dict[str, str], matches: list[dict[str, Any]]) -> dict[str, Any]:
    scenario = SCENARIO_ADVICE.get(scenario_id, SCENARIO_ADVICE["normal_or_mild"])
    evidence: list[str] = []
    for key in ("诊断意见", "检查所见", "原始建议"):
        value = fields.get(key, "")
        if value:
            evidence.append(f"{key}：{value[:180]}")
    if matches:
        top = matches[0]
        evidence.append(f"规则命中：{top.get('name', '')}（关键词：{'、'.join(top.get('matched_keywords', []))}）")
    if not evidence:
        evidence.append("未提取到足够结构化字段，建议补充报告文字后重新分析。")

    suggestions = []
    for key in ("attention", "medication", "procedure", "followup"):
        suggestions.extend(scenario.get(key, []))
    return {
        "scenario_id": scenario_id,
        "scenario_name": scenario["name"],
        "risk_level": scenario["risk_level"],
        "why": scenario["why"],
        "evidence": evidence,
        "attention": scenario.get("attention", []),
        "medication": scenario.get("medication", []),
        "procedure": scenario.get("procedure", []),
        "followup": scenario.get("followup", []),
        "suggestions": suggestions,
    }


def build_structured_report_text(analysis: dict[str, Any]) -> str:
    scene = analysis.get("scene", {})
    advice = analysis.get("advice_sections", {})
    fields = analysis.get("fields", {})
    lines = [
        "# 报告OCR识别与结构化建议",
        "",
        f"- 主要场景：{scene.get('name', '未识别')}",
        f"- 风险等级：{analysis.get('risk_level', '常规复核')}",
        f"- 判断可信度：{scene.get('confidence', '低')}",
        f"- 判断依据：{scene.get('why', '')}",
        "",
        "## 结构化字段",
    ]
    for key, value in fields.items():
        lines.append(f"- {key}：{value or '未提取'}")
    lines.extend(["", "## 证据"])
    for item in advice.get("evidence", []):
        lines.append(f"- {item}")
    sections = [
        ("注意什么", "attention"),
        ("用药沟通方向", "medication"),
        ("内镜/手术处理判断", "procedure"),
        ("复查与随访", "followup"),
    ]
    for title, key in sections:
        lines.extend(["", f"## {title}"])
        for item in advice.get(key, []):
            lines.append(f"- {item}")
    lines.extend(["", f"> {analysis.get('notice', OCR_NOTICE)}"])
    return "\n".join(lines)


def analyze_report_text(text: Any, rules_path: str | Path = DEFAULT_RULES_PATH) -> dict[str, Any]:
    clean_text = _normalise_text(text)
    fields = extract_report_fields(clean_text)
    rule_result = apply_rules(clean_text, load_rules(rules_path))
    scene = detect_report_scenario(clean_text, fields)
    advice = build_report_scene_advice(scene["id"], fields, rule_result["matches"])
    risk_level = scene["risk_level"]
    if risk_level == "无法分层":
        risk_level = "无法分层"
    result = {
        "text": clean_text,
        "fields": fields,
        "risk_level": risk_level,
        "matches": rule_result["matches"],
        "scene": scene,
        "advice_sections": advice,
        "suggestions": advice["suggestions"] or rule_result["suggestions"],
        "notice": rule_result["notice"],
        "rules_version": rule_result["rules_version"],
    }
    result["structured_report"] = build_structured_report_text(result)
    return result


build_scene_advice = build_report_scene_advice
