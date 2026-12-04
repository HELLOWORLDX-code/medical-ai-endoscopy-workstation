from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .safety_guard import DISCLAIMER, app_root, sanitize_medical_text


STATUS_ORDER = [
    "HIGH_PRIORITY_POLYP",
    "MEDIUM_PRIORITY_POLYP",
    "POLYP_REVIEW",
    "LIKELY_FALSE_POSITIVE",
    "RESIDUE_HIGH",
    "CLEANLINESS_REVIEW",
    "NO_CLEAR_FINDING",
]

STATUS_COLORS = {
    "HIGH_PRIORITY_POLYP": "#dc2626",
    "MEDIUM_PRIORITY_POLYP": "#ea580c",
    "POLYP_REVIEW": "#7e22ce",
    "LIKELY_FALSE_POSITIVE": "#64748b",
    "RESIDUE_HIGH": "#0284c7",
    "CLEANLINESS_REVIEW": "#0891b2",
    "NO_CLEAR_FINDING": "#16a34a",
    "QUALITY_CAUTION": "#b45309",
    "QUALITY_INSUFFICIENT": "#b91c1c",
    "ERROR": "#991b1b",
    "ERROR_MODEL": "#991b1b",
    "ERROR_UNREADABLE": "#991b1b",
}

NEGATION_MARKERS = [
    "未见",
    "未发现",
    "未提示",
    "未检出",
    "未查见",
    "无明显",
    "没有",
    "排除",
    "否认",
    "不考虑",
    "阴性",
]
UNCERTAIN_POSITIVE_MARKERS = ["不排除", "不能排除", "尚不能排除", "待排", "疑似", "可能"]
SEMANTIC_BOUNDARY_PATTERN = re.compile(
    r"[，,。；;！!？?\n\r]|但(?:是)?|然而|不过|而(?=见|有|提示|发现)",
    flags=re.IGNORECASE,
)
OCR_RULE_KEYS = {
    "tumor_like": "OCR_TUMOR_LIKE",
    "bleeding": "OCR_BLEEDING",
    "ulcer": "OCR_ULCER",
    "polyp": "OCR_POLYP",
    "residue": "OCR_RESIDUE",
    "erosion": "OCR_EROSION",
    "inflammation": "OCR_EROSION",
    "barrett": "OCR_BARRETT",
    "varices": "OCR_VARICES",
    "hp_positive": "OCR_HP_POSITIVE",
    "biopsy": "OCR_BIOPSY",
}
OCR_SCENE_PRIORITY = [
    "tumor_like",
    "bleeding",
    "ulcer",
    "polyp",
    "barrett",
    "varices",
    "erosion",
    "inflammation",
    "hp_positive",
    "biopsy",
    "residue",
]

KEYWORD_SCENES = {
    "tumor_like": ["肿物", "占位", "癌", "ca", "肿瘤"],
    "bleeding": ["出血", "血痂", "活动性出血", "黑便", "呕血"],
    "ulcer": ["溃疡", "a1期", "a2期", "h1期", "h2期", "s1期", "s2期"],
    "polyp": ["息肉", "隆起", "切除", "钳除"],
    "residue": ["残渣", "泡沫", "遮挡", "清洁度差"],
    "erosion": ["糜烂"],
    "inflammation": ["充血", "红斑"],
    "barrett": ["barrett", "巴雷特", "反流性食管炎", "la-a", "la-b", "la-c", "la-d"],
    "varices": ["静脉曲张"],
    "hp_positive": ["hp阳性", "幽门螺杆菌阳性", "hp(+)", "hp +"],
    "biopsy": ["活检", "病理"],
}

CLINICAL_ENTITY_TERMS = {
    "tumor_like": [
        "高级别上皮内瘤变",
        "低级别上皮内瘤变",
        "不典型增生",
        "异型增生",
        "新生物",
        "肿物",
        "肿块",
        "占位",
        "肿瘤",
        "恶性",
        "癌",
    ],
    "bleeding": ["活动性出血", "出血", "渗血", "血痂"],
    "ulcer": ["出血性溃疡", "深溃疡", "溃疡"],
    "polyp": ["多发息肉", "息肉样病变", "隆起性病变", "息肉", "隆起", "腺瘤"],
    "residue": ["清洁度差", "残渣", "泡沫", "遮挡"],
    "erosion": ["糜烂"],
    "inflammation": ["充血", "红斑"],
    "barrett": ["反流性食管炎", "barrett", "巴雷特"],
    "varices": ["静脉曲张"],
    "hp_positive": ["幽门螺杆菌阳性", "hp阳性", "hp(+)", "hp +"],
}

ANATOMY_TERMS = [
    "食管上段",
    "食管中段",
    "食管下段",
    "贲门",
    "胃底",
    "胃体",
    "胃角",
    "胃窦",
    "幽门",
    "十二指肠球部",
    "十二指肠降部",
    "回盲部",
    "升结肠",
    "横结肠",
    "降结肠",
    "乙状结肠",
    "直肠",
]


def load_medical_rules(path: str | Path | None = None) -> dict[str, Any]:
    source = Path(path) if path else app_root() / "configs" / "medical_rules.json"
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_endoscopy_rules(path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load the richer report-rule catalog without replacing legacy V24 rules."""

    configured = path or os.environ.get("ENDOSCOPY_AI_REPORT_RULES_PATH")
    candidates = [Path(configured)] if configured else [
        app_root() / "rules" / "endoscopy_rules.json",
        app_root().parent / "rules" / "endoscopy_rules.json",
    ]
    for source in candidates:
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except Exception:
            continue
        rules = payload.get("rules") if isinstance(payload, dict) else None
        if not isinstance(rules, list):
            continue
        normalized: list[dict[str, Any]] = []
        for item in rules:
            if not isinstance(item, dict):
                continue
            rule_id = str(item.get("id") or "").strip()
            keywords = [str(value).strip() for value in item.get("keywords") or [] if str(value).strip()]
            suggestions = [str(value).strip() for value in item.get("suggestions") or [] if str(value).strip()]
            if not rule_id or not keywords:
                continue
            try:
                priority = int(item.get("priority") or 0)
            except (TypeError, ValueError):
                priority = 0
            normalized.append({
                "id": rule_id,
                "name": sanitize_medical_text(str(item.get("name") or rule_id)),
                "risk_level": sanitize_medical_text(str(item.get("risk_level") or "常规复核")),
                "priority": priority,
                "keywords": keywords,
                "suggestions": [sanitize_medical_text(value) for value in suggestions],
            })
        return normalized
    return []


def load_report_priority_policy(path: str | Path | None = None) -> dict[str, Any]:
    configured = path or os.environ.get("ENDOSCOPY_AI_REPORT_RULES_PATH")
    candidates = [Path(configured)] if configured else [
        app_root() / "rules" / "endoscopy_rules.json",
        app_root().parent / "rules" / "endoscopy_rules.json",
    ]
    for source in candidates:
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
            policy = payload.get("priority_policy") if isinstance(payload, dict) else None
        except Exception:
            continue
        if not isinstance(policy, dict) or not str(policy.get("version") or "").strip():
            continue
        thresholds = policy.get("thresholds") if isinstance(policy.get("thresholds"), dict) else {}
        try:
            small = float(thresholds["small_single_polyp_max_mm_exclusive"])
            large = float(thresholds["large_polyp_review_mm_inclusive"])
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 < small < large <= 100:
            continue
        return {
            "catalog_version": sanitize_medical_text(str(payload.get("version") or "unversioned")),
            "id": sanitize_medical_text(str(policy.get("id") or "report-review-priority")),
            "version": sanitize_medical_text(str(policy["version"])),
            "validation_status": sanitize_medical_text(str(policy.get("validation_status") or "internal_validation_only")),
            "scope_code": sanitize_medical_text(str(policy.get("scope_code") or "review_priority_not_clinical_risk")),
            "scope": sanitize_medical_text(str(policy.get("scope") or "报告文字复核排序")),
            "source_basis": sanitize_medical_text(str(policy.get("source_basis") or "内部验证")),
            "thresholds": {
                "small_single_polyp_max_mm_exclusive": small,
                "large_polyp_review_mm_inclusive": large,
            },
        }
    return {
        "catalog_version": "configuration-missing",
        "id": "report-review-priority-fallback",
        "version": "fallback-unvalidated",
        "validation_status": "configuration_missing",
        "scope_code": "review_priority_not_clinical_risk",
        "scope": "仅用于报告文字复核排序，不构成临床风险评分",
        "source_basis": "规则配置缺失时的保守回退",
        "thresholds": {
            "small_single_polyp_max_mm_exclusive": 5.0,
            "large_polyp_review_mm_inclusive": 10.0,
        },
    }


def rule_for_status(status: str) -> dict[str, Any]:
    fallback = {
        "title": "待医生复核",
        "risk_level": "无法分层",
        "risk_notice": "当前状态未配置专用规则，请结合原始图像人工复核。",
        "suggestion": ["建议医生结合完整内镜检查过程和报告文字复核。"],
        "disclaimer": DISCLAIMER,
    }
    rule = load_medical_rules().get(status, fallback)
    if not isinstance(rule, dict):
        rule = fallback
    return {
        "title": sanitize_medical_text(str(rule.get("title") or fallback["title"])),
        "risk_level": sanitize_medical_text(str(rule.get("risk_level") or fallback["risk_level"])),
        "risk_notice": sanitize_medical_text(str(rule.get("risk_notice") or fallback["risk_notice"])),
        "suggestion": [
            sanitize_medical_text(str(item))
            for item in rule.get("suggestion", fallback["suggestion"])
            if str(item).strip()
        ],
        "disclaimer": DISCLAIMER,
    }


def advice_for_status(status: str) -> list[str]:
    advice = list(rule_for_status(status)["suggestion"])
    if DISCLAIMER not in advice:
        advice.append(DISCLAIMER)
    return advice


def status_title(status: str) -> str:
    return rule_for_status(status)["title"]


def status_risk_level(status: str) -> str:
    return rule_for_status(status)["risk_level"]


def status_risk_notice(status: str) -> str:
    return rule_for_status(status)["risk_notice"]


def status_color(status: str) -> str:
    return STATUS_COLORS.get(status, "#334155")


def _section(text: str, labels: list[str], next_labels: list[str]) -> str:
    label_group = "|".join(re.escape(label) for label in labels)
    next_group = "|".join(re.escape(label) for label in next_labels)
    end = rf"(?=\n\s*(?:{next_group})\s*[:：]|\Z)" if next_group else r"\Z"
    match = re.search(rf"(?:{label_group})\s*[:：]\s*([\s\S]*?){end}", text, flags=re.IGNORECASE)
    return re.sub(r"\n{2,}", "\n", match.group(1).strip())[:2000] if match else ""


def extract_report_fields(text: str) -> dict[str, str]:
    raw = str(text or "").replace("\r\n", "\n")
    labels = {
        "检查项目": ["检查项目", "检查部位", "检查类别"],
        "检查所见": ["检查所见", "内镜所见", "所见"],
        "诊断意见": ["诊断意见", "内镜诊断", "诊断"],
        "病理结果": ["病理结果", "病理"],
        "HP结果": ["HP结果", "HP", "幽门螺杆菌"],
        "原始建议": ["原始建议", "医嘱建议", "医嘱", "建议"],
    }
    ordered = list(labels)
    fields: dict[str, str] = {}
    for index, key in enumerate(ordered):
        following = [item for name in ordered[index + 1 :] for item in labels[name]]
        fields[key] = _section(raw, labels[key], following)

    name_match = re.search(
        r"(?:姓\s*名|患者姓名)\s*[:：]?\s*([\u4e00-\u9fff·*Xx某]{1,8}?)(?=[ \t\u3000,，;；|/]*(?:年\s*龄|年龄|性\s*别|性别|科\s*室|科室|门诊号|住院号|病历号|检\s*查(?:项目|部位|类别|号)?|$)|[ \t\u3000]*\n)",
        raw,
        flags=re.IGNORECASE,
    )
    age_match = re.search(
        r"(?:年\s*龄|年龄)\s*[:：]?\s*(\d{1,3})\s*岁?",
        raw,
        flags=re.IGNORECASE,
    )
    if not fields["检查项目"]:
        item_match = re.search(
            r"(无痛电子胃镜|无痛胃镜|电子胃镜|胃镜检查|胃镜|无痛肠镜|电子肠镜|肠镜检查|肠镜)",
            raw,
            flags=re.IGNORECASE,
        )
        fields["检查项目"] = item_match.group(1) if item_match else ""
    return {
        "姓名": name_match.group(1) if name_match else "",
        "年龄": age_match.group(1) + "岁" if age_match else "",
        **fields,
    }


def _term_matches(text: str, term: str) -> list[re.Match[str]]:
    if re.fullmatch(r"[a-z0-9+()_-]+", term, flags=re.IGNORECASE):
        pattern = rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])"
    else:
        pattern = re.escape(term)
    return list(re.finditer(pattern, text, flags=re.IGNORECASE))


def _semantic_clause_span(text: str, start: int, end: int) -> tuple[int, int]:
    clause_start = 0
    clause_end = len(text)
    for boundary in SEMANTIC_BOUNDARY_PATTERN.finditer(text):
        if boundary.end() <= start:
            clause_start = boundary.end()
            continue
        if boundary.start() >= end:
            clause_end = boundary.start()
            break
    return clause_start, clause_end


def _polarity_for_occurrence(text: str, start: int, end: int) -> str:
    clause_start, clause_end = _semantic_clause_span(text, start, end)
    prefix = text[clause_start:start].lower()[-24:]
    suffix = text[end:clause_end].lower().lstrip()[:16]

    if any(marker in prefix or suffix.startswith(marker) for marker in UNCERTAIN_POSITIVE_MARKERS):
        return "uncertain"
    if prefix.rstrip().endswith(("无", "非")):
        return "negative"
    # A clause-local qualifier can sit between "无" and the entity, such as
    # "无活动性渗血". Treat it as negation without letting a distant clause negate
    # a later, separate positive finding.
    if re.search(r"(?:^|[：:\s])无(?:明显|活动性|持续性|新鲜|再发)?$", prefix.rstrip()):
        return "negative"
    if any(marker in prefix or suffix.startswith(marker) for marker in NEGATION_MARKERS):
        return "negative"
    return "positive"


def _is_negated(text: str, start: int, end: int | None = None) -> bool:
    return _polarity_for_occurrence(text, start, start if end is None else end) == "negative"


def _risk_rank(value: str) -> int:
    text = str(value or "").lower()
    if "高" in text or "紧急" in text:
        return 3
    if "中" in text or "重点" in text or "建议" in text:
        return 2
    if "低" in text or "常规" in text:
        return 1
    return 0


def _catalog_rule_matches(text: str) -> list[dict[str, Any]]:
    normalized = re.sub(r"\s+", " ", text.lower())
    matches: list[dict[str, Any]] = []
    for rule in load_endoscopy_rules():
        positive_hits: list[str] = []
        for term in rule["keywords"]:
            occurrences = _term_matches(normalized, term.lower())
            if any(
                not _is_negated(normalized, occurrence.start(), occurrence.end())
                for occurrence in occurrences
            ):
                positive_hits.append(term)
        if positive_hits:
            matches.append({**rule, "matched_keywords": list(dict.fromkeys(positive_hits))})
    # Words such as "散在" and "少许" describe extent, not normality. When
    # an explicit abnormal scene is present, do not add the generic mild/normal
    # rule merely because one of those modifiers appears in the same report.
    if any(item.get("id") != "normal_or_mild" for item in matches):
        matches = [item for item in matches if item.get("id") != "normal_or_mild"]
    return sorted(matches, key=lambda item: int(item["priority"]), reverse=True)


LESION_MEASUREMENT_TERMS = (
    "息肉",
    "病灶",
    "隆起",
    "溃疡",
    "糜烂",
    "肿块",
    "占位",
    "结节",
    "腺瘤",
    "肿物",
    "肿瘤",
    "癌",
    "黏膜缺损",
)
NON_LESION_MEASUREMENT_TERMS = (
    "镜身",
    "内镜直径",
    "插入部",
    "先端部",
    "导管",
    "活检钳",
    "器械孔道",
    "工作孔道",
    "管腔直径",
    "管径",
    "口径",
)
SIZE_DESCRIPTOR_TERMS = ("大小", "尺寸", "直径", "长径", "短径", "最大", "约")
COUNT_UNIT_PATTERN = r"枚|个|处|颗|粒|块|灶"


def _is_lesion_measurement(text: str, start: int, end: int) -> bool:
    clause_separators = "，,。；;！!？?\n\r"
    left = max((text.rfind(mark, 0, start) for mark in clause_separators), default=-1) + 1
    right_candidates = [position for mark in clause_separators if (position := text.find(mark, end)) >= 0]
    right = min(right_candidates) if right_candidates else len(text)
    clause = text[left:right].lower()
    measurement_prefix = text[left:start].lower()

    if any(term in clause for term in NON_LESION_MEASUREMENT_TERMS):
        return False
    if re.search(r"(?:距|距离)[^，,。；;！!？?\n\r]{0,16}$", measurement_prefix):
        return False
    if any(term in clause for term in LESION_MEASUREMENT_TERMS):
        return True

    previous_left = max((text.rfind(mark, 0, max(0, left - 1)) for mark in "。；;！!？?\n\r"), default=-1) + 1
    previous_context = text[previous_left:left].lower()
    return (
        any(term in clause for term in SIZE_DESCRIPTOR_TERMS)
        and any(term in previous_context for term in LESION_MEASUREMENT_TERMS)
    )


def _sentence_span(text: str, start: int, end: int) -> tuple[int, int]:
    sentence_start = max((text.rfind(mark, 0, start) for mark in "。；;！!？?\n\r"), default=-1) + 1
    right_candidates = [
        position
        for mark in "。；;！!？?\n\r"
        if (position := text.find(mark, end)) >= 0
    ]
    sentence_end = min(right_candidates) if right_candidates else len(text)
    while sentence_start < sentence_end and text[sentence_start].isspace():
        sentence_start += 1
    while sentence_end > sentence_start and text[sentence_end - 1].isspace():
        sentence_end -= 1
    return sentence_start, sentence_end


def _chinese_number(value: str) -> int | None:
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if value in digits:
        return digits[value]
    if "十" in value:
        left, right = value.split("十", 1)
        tens = digits.get(left, 1) if left else 1
        ones = digits.get(right, 0) if right else 0
        return tens * 10 + ones
    return None


def _extract_count(context: str) -> dict[str, Any]:
    single_descriptor = re.search(r"单发|单个|单枚", context)
    multiple_descriptor = re.search(r"多发|多个|多枚|数个|数枚", context)
    exact_matches: list[tuple[int, int, str]] = []
    for match in re.finditer(rf"(?<!\d)(\d{{1,3}})\s*({COUNT_UNIT_PATTERN})", context):
        exact_matches.append((match.start(), int(match.group(1)), match.group(0)))
    for match in re.finditer(rf"([一二两三四五六七八九十]+)\s*({COUNT_UNIT_PATTERN})", context):
        value = _chinese_number(match.group(1))
        if value is not None:
            exact_matches.append((match.start(), value, match.group(0)))
    if exact_matches:
        _, value, source = min(exact_matches, key=lambda item: item[0])
        descriptor = "single" if single_descriptor else "multiple" if multiple_descriptor else None
        return {"type": "exact", "value": value, "text": source, "descriptor": descriptor}

    if single_descriptor:
        return {"type": "single", "value": 1, "text": single_descriptor.group(0), "descriptor": "single"}
    if multiple_descriptor:
        return {
            "type": "multiple",
            "value": None,
            "text": multiple_descriptor.group(0),
            "descriptor": "multiple",
        }
    return {"type": "unknown", "value": None, "text": "", "descriptor": None}


def _extract_max_size_mm(text: str, start: int, end: int) -> float | None:
    sizes: list[float] = []
    for match in re.finditer(
        r"(?<!\d)(\d+(?:\.\d+)?)\s*(mm|cm|毫米|厘米)(?![a-z])",
        text[start:end],
        flags=re.IGNORECASE,
    ):
        absolute_start = start + match.start()
        absolute_end = start + match.end()
        if not _is_lesion_measurement(text, absolute_start, absolute_end):
            continue
        value, unit = match.groups()
        millimeters = float(value) if unit.lower() in {"mm", "毫米"} else float(value) * 10
        sizes.append(round(millimeters, 2))
    return max(sizes) if sizes else None


def _nearest_location(text: str, start: int, end: int, entity_start: int) -> str | None:
    candidates: list[tuple[int, str]] = []
    for term in ANATOMY_TERMS:
        for match in _term_matches(text[start:end], term):
            absolute_start = start + match.start()
            if term == "幽门" and text[absolute_start:absolute_start + len("幽门螺杆菌")] == "幽门螺杆菌":
                continue
            candidates.append((abs(absolute_start - entity_start), term))
    return min(candidates, default=(0, None), key=lambda item: item[0])[1]


def _disposition_for_context(context: str) -> str:
    patterns = (
        ("未切除", ("未切除", "未予切除", "未行切除")),
        ("已切除", ("已切除", "完整切除", "予以切除", "钳除", "圈套切除")),
        ("活检", ("活检", "取材", "取病理", "送病理", "送检")),
        ("待病理", ("待病理", "病理待回报", "等待病理")),
    )
    for status, markers in patterns:
        if any(marker in context for marker in markers):
            return status
    return "未提及"


PATHOLOGY_STATUS_LABELS = {
    "benign": "良性",
    "low_grade": "低级别",
    "high_grade": "高级别",
    "malignant": "恶性",
    "pending": "待病理",
    "indeterminate": "病理结论不足",
    "none": "无病理结果",
}

PATHOLOGY_TERMS = {
    "malignant": ("恶性肿瘤", "腺癌", "鳞状细胞癌", "鳞癌", "癌变", "恶性", "癌"),
    "high_grade": ("高级别上皮内瘤变", "高级别异型增生", "重度异型增生", "high grade", "high-grade", "hgd"),
    "low_grade": ("低级别上皮内瘤变", "低级别异型增生", "轻度异型增生", "low grade", "low-grade", "lgd"),
    "benign": ("良性", "胃底腺息肉", "增生性息肉", "炎性息肉", "幼年性息肉"),
}


def _has_term_with_polarity(text: str, terms: tuple[str, ...], polarity: str) -> bool:
    for term in terms:
        for occurrence in _term_matches(text, term):
            if _polarity_for_occurrence(text, occurrence.start(), occurrence.end()) == polarity:
                return True
    return False


def _reported_pathology_text(text: str) -> str:
    pathology = extract_report_fields(text).get("病理结果", "").strip()
    if pathology:
        return pathology
    if any(marker in text for marker in ("病理已回报", "病理回报", "病理提示", "病理诊断")):
        return text
    return ""


def _has_unnegated_procedure(text: str) -> bool:
    for marker in ("已取活检", "已活检", "取活检送病理", "送病理", "送检"):
        for occurrence in _term_matches(text, marker):
            prefix = text[max(0, occurrence.start() - 2) : occurrence.start()]
            if not prefix.endswith(("未", "无", "不")):
                return True
    return False


def _pathology_status(text: str, context: str) -> str:
    pending_markers = ("待病理", "病理待回报", "等待病理", "病理未回", "病理结果待回")
    pathology = _reported_pathology_text(text)
    if pathology:
        for status in ("malignant", "high_grade", "low_grade", "benign"):
            if _has_term_with_polarity(pathology, PATHOLOGY_TERMS[status], "positive"):
                return status
        if any(marker in pathology for marker in pending_markers):
            return "pending"
        neoplasia_terms = (
            *PATHOLOGY_TERMS["malignant"],
            *PATHOLOGY_TERMS["high_grade"],
            *PATHOLOGY_TERMS["low_grade"],
            "异型增生",
        )
        if _has_term_with_polarity(pathology, neoplasia_terms, "negative"):
            return "indeterminate"

    combined = f"{context}\n{text}"
    if any(marker in combined for marker in pending_markers) or _has_unnegated_procedure(combined):
        return "pending"
    return "none"


def _fact_richness(fact: dict[str, Any]) -> int:
    count = fact["count"]
    return sum(
        (
            bool(fact["location"]),
            fact["max_size_mm"] is not None,
            count["type"] != "unknown",
            fact["disposition"] != "未提及",
            fact["pathology_status"] != "none",
        )
    )


def _extract_clinical_facts(text: str) -> list[dict[str, Any]]:
    mentions: list[tuple[int, int, str, str]] = []
    occupied: dict[str, list[tuple[int, int]]] = {}
    for scene, terms in CLINICAL_ENTITY_TERMS.items():
        occupied[scene] = []
        for term in sorted(terms, key=len, reverse=True):
            for match in _term_matches(text, term):
                span = (match.start(), match.end())
                if any(span[0] < used_end and used_start < span[1] for used_start, used_end in occupied[scene]):
                    continue
                occupied[scene].append(span)
                mentions.append((match.start(), match.end(), scene, match.group(0)))

    facts: list[dict[str, Any]] = []
    for start, end, scene, entity in sorted(mentions, key=lambda item: (item[0], item[1])):
        evidence_start, evidence_end = _sentence_span(text, start, end)
        context = text[evidence_start:evidence_end]
        count = _extract_count(context)
        pathology_status = _pathology_status(text, context)
        fact = {
            "scene": scene,
            "entity": entity,
            "polarity": _polarity_for_occurrence(text, start, end),
            "location": _nearest_location(text, evidence_start, evidence_end, start),
            "max_size_mm": _extract_max_size_mm(text, evidence_start, evidence_end),
            "count": count,
            "count_type": count["type"],
            "count_value": count["value"],
            "count_text": count["text"],
            "count_descriptor": count["descriptor"],
            "disposition": _disposition_for_context(context),
            "pathology_status": pathology_status,
            "pathology_status_label": PATHOLOGY_STATUS_LABELS[pathology_status],
            "entity_span": [start, end],
            "evidence": {
                "text": context,
                "span": [evidence_start, evidence_end],
            },
        }
        duplicate_index = next(
            (
                index
                for index, current in enumerate(facts)
                if current["scene"] == fact["scene"]
                and current["entity"].lower() == fact["entity"].lower()
                and current["polarity"] == fact["polarity"]
                and (current["location"] == fact["location"] or not current["location"] or not fact["location"])
            ),
            None,
        )
        if duplicate_index is None:
            facts.append(fact)
        elif _fact_richness(fact) > _fact_richness(facts[duplicate_index]):
            facts[duplicate_index] = fact
    return facts


def _extract_case_evidence(text: str) -> dict[str, Any]:
    locations = [term for term in ANATOMY_TERMS if term in text]
    sizes: list[dict[str, Any]] = []
    for match in re.finditer(
        r"(?<!\d)(\d+(?:\.\d+)?)\s*(mm|cm|毫米|厘米)(?![a-z])",
        text,
        flags=re.IGNORECASE,
    ):
        if not _is_lesion_measurement(text, match.start(), match.end()):
            continue
        value, unit = match.groups()
        normalized_unit = "mm" if unit.lower() in {"mm", "毫米"} else "cm"
        millimeters = float(value) if normalized_unit == "mm" else float(value) * 10
        sizes.append(
            {
                "text": f"{value}{normalized_unit}",
                "millimeters": round(millimeters, 2),
            }
        )
    grades: list[str] = []
    for pattern in (
        r"LA\s*[-－—]?\s*[ABCD]\s*级?",
        r"(?:A|H|S)[12]\s*期",
        r"巴黎分型\s*[:：]?\s*[0-9A-Za-z+\-]+",
    ):
        grades.extend(re.findall(pattern, text, flags=re.IGNORECASE))
    actions = [
        action
        for action in ("未切除", "已切除", "钳除", "活检", "取病理", "待病理", "止血处理")
        if action in text
    ]
    counts = [term for term in ("单发", "多发") if term in text]
    counts.extend(
        match.group(0)
        for match in re.finditer(rf"(?:\d{{1,3}}|[一二两三四五六七八九十]+)\s*(?:{COUNT_UNIT_PATTERN})", text)
    )
    return {
        "locations": list(dict.fromkeys(locations)),
        "sizes": sizes[:6],
        "grades": list(dict.fromkeys(grades))[:6],
        "actions": list(dict.fromkeys(actions)),
        "counts": counts,
    }


def _case_specific_suggestions(evidence: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    if evidence["locations"]:
        parts.append("部位=" + "、".join(evidence["locations"]))
    if evidence["sizes"]:
        parts.append("尺寸=" + "、".join(item["text"] for item in evidence["sizes"]))
    if evidence["grades"]:
        parts.append("分级/分期=" + "、".join(evidence["grades"]))
    if evidence["actions"]:
        parts.append("已记录处置=" + "、".join(evidence["actions"]))
    if evidence["counts"]:
        parts.append("数量描述=" + "、".join(evidence["counts"]))

    suggestions: list[str] = []
    if parts:
        suggestions.append(
            "本次报告个案复核依据："
            + "；".join(parts)
            + "。请逐项对照原始报告、完整内镜过程及病理结果核实。"
        )
    if any(float(item["millimeters"]) >= 10 for item in evidence["sizes"]):
        suggestions.append(
            "原文记录病灶尺寸达到或超过 10 mm；是否内镜处理及具体方式，应由医生结合形态、部位、用药史和病理综合评估。"
        )
    if any(action in evidence["actions"] for action in ("已切除", "钳除")):
        suggestions.append(
            "原文提示已实施切除/钳除，复核时应重点核对病理回报、切除完整性及医生制定的随访安排。"
        )
    elif any(action in evidence["actions"] for action in ("活检", "取病理", "待病理")):
        suggestions.append(
            "原文提示已活检或等待病理，当前性质不能仅凭图像确定，应以病理结果和医生复核意见为准。"
        )
    return suggestions


def _clinical_fact_suggestions(
    facts: list[dict[str, Any]],
    priority_policy: dict[str, Any] | None = None,
) -> list[str]:
    suggestions: list[str] = []
    policy = priority_policy or load_report_priority_policy()
    small_threshold = float(policy["thresholds"]["small_single_polyp_max_mm_exclusive"])
    polyps = [fact for fact in facts if fact["scene"] == "polyp" and fact["polarity"] != "negative"]
    for fact in polyps:
        count = fact["count"]
        size = fact["max_size_mm"]
        is_multiple = count["type"] == "multiple" or (
            isinstance(count["value"], int) and count["value"] >= 2
        )
        is_single = count["type"] == "single" or count["value"] == 1
        if fact["disposition"] == "未切除" and is_multiple:
            suggestions.append(
                "原文记录多发或明确多个息肉且尚未切除；建议由内镜专科医生逐一核对数量、最大尺寸、部位和形态，并结合完整报告制定复查或处理计划。"
            )
        elif fact["disposition"] == "未切除" and size is not None and size < small_threshold and is_single:
            suggestions.append(
                "原文记录单发、最大尺寸小于 5 mm 且未切除；建议医生核对病灶是否仍在、原始图像和报告处置计划，再决定复查或处理方式。"
            )
        elif fact["disposition"] == "未切除":
            suggestions.append(
                "原文提示息肉尚未切除；是否需要复查或内镜处理，应由医生结合尺寸、数量、形态、部位及患者情况评估。"
            )

        if fact["disposition"] == "已切除" and fact["pathology_status"] == "pending":
            suggestions.append(
                "原文提示息肉已切除且病理待回报；当前不能据此判断性质，建议重点核对病理结果、切除完整性及医生制定的随访安排。"
            )
        elif fact["disposition"] == "活检" and fact["pathology_status"] == "pending":
            suggestions.append(
                "原文提示已活检且病理待回报；当前不能仅凭文字或图像判断性质，应等待病理并由医生综合复核。"
            )
    return list(dict.fromkeys(suggestions))


def _fact_is_multiple(fact: dict[str, Any] | None) -> bool:
    if not fact:
        return False
    count = fact.get("count") or {}
    return count.get("type") == "multiple" or (
        isinstance(count.get("value"), int) and count["value"] >= 2
    )


def _fact_is_single(fact: dict[str, Any] | None) -> bool:
    if not fact:
        return False
    count = fact.get("count") or {}
    return count.get("type") == "single" or count.get("value") == 1


def _is_active_bleeding_fact(fact: dict[str, Any]) -> bool:
    if fact.get("scene") != "bleeding" or fact.get("polarity") != "positive":
        return False
    evidence = fact.get("evidence") or {}
    context = str(evidence.get("text") or "")
    evidence_span = evidence.get("span") or [0, len(context)]
    entity_span = fact.get("entity_span") or evidence_span
    try:
        relative_start = max(0, int(entity_span[0]) - int(evidence_span[0]))
        relative_end = max(relative_start, int(entity_span[1]) - int(evidence_span[0]))
        clause_start, clause_end = _semantic_clause_span(context, relative_start, relative_end)
        clause = context[clause_start:clause_end]
    except (IndexError, TypeError, ValueError):
        clause = context
    if any(marker in clause for marker in ("活动性出血", "活动性渗血", "喷射性出血", "搏动性出血", "持续渗血")):
        return True
    if any(marker in clause for marker in ("陈旧性出血", "陈旧出血", "出血点", "血痂")):
        return False
    return str(fact.get("entity")) == "渗血"


def _active_bleeding_has_source(facts: list[dict[str, Any]], source_scene: str) -> bool:
    """Return whether an active-bleeding statement belongs to the same sentence as a source finding."""
    active_spans = {
        tuple((fact.get("evidence") or {}).get("span") or [])
        for fact in facts
        if _is_active_bleeding_fact(fact)
    }
    if not active_spans:
        return False
    for fact in facts:
        if fact.get("scene") != source_scene or fact.get("polarity") != "positive":
            continue
        source_span = tuple((fact.get("evidence") or {}).get("span") or [])
        if source_span and source_span in active_spans:
            return True
    return False


def _format_size_mm(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return ""
    number = float(value)
    return f"{int(number) if number.is_integer() else number:g}mm"


def _fact_structure(fact: dict[str, Any] | None) -> dict[str, Any]:
    if not fact:
        return {}
    count = fact.get("count") or {}
    return {
        "lesion_type": fact.get("scene"),
        "location": fact.get("location"),
        "max_size_mm": fact.get("max_size_mm"),
        "count_type": count.get("type"),
        "count_value": count.get("value"),
        "count_descriptor": count.get("descriptor"),
        "disposition": fact.get("disposition"),
        "pathology_status": fact.get("pathology_status"),
        "polarity": fact.get("polarity"),
    }


def _structured_attention(fact: dict[str, Any] | None) -> str:
    if not fact:
        return "未提取到需要升级处置的阳性结构化病灶事实，请结合完整报告人工复核。"
    count = fact.get("count") or {}
    count_text = str(count.get("text") or "")
    if not count_text:
        if count.get("type") == "multiple":
            count_text = "多发"
        elif count.get("type") == "single":
            count_text = "单发"
    parts = [str(value) for value in (fact.get("location"), fact.get("entity"), count_text) if value]
    size_text = _format_size_mm(fact.get("max_size_mm"))
    if size_text:
        parts.append(f"最大径{size_text}")
    if fact.get("disposition") and fact["disposition"] != "未提及":
        parts.append(str(fact["disposition"]))
    pathology_label = str(
        fact.get("pathology_status_label")
        or PATHOLOGY_STATUS_LABELS.get(str(fact.get("pathology_status") or "none"), "未说明")
    )
    parts.append(f"病理状态：{pathology_label}")
    return "结构化复核要点：" + "、".join(parts) + "。"


def _derive_report_contract(
    text: str,
    facts: list[dict[str, Any]],
    matched: dict[str, list[str]],
    suggestions: list[str],
    priority_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    policy = priority_policy or load_report_priority_policy()
    small_threshold = float(policy["thresholds"]["small_single_polyp_max_mm_exclusive"])
    large_threshold = float(policy["thresholds"]["large_polyp_review_mm_inclusive"])
    positive_facts = [fact for fact in facts if fact.get("polarity") == "positive"]
    uncertain_facts = [fact for fact in facts if fact.get("polarity") == "uncertain"]
    positive_scenes = {str(fact.get("scene")) for fact in positive_facts}
    uncertain_scenes = {str(fact.get("scene")) for fact in uncertain_facts}
    polyp_fact = next((fact for fact in positive_facts if fact.get("scene") == "polyp"), None)
    uncertain_polyp_fact = next((fact for fact in uncertain_facts if fact.get("scene") == "polyp"), None)
    pathology_statuses = {str(fact.get("pathology_status")) for fact in positive_facts}
    pathology_status = next(
        (
            status
            for status in ("malignant", "high_grade", "low_grade", "benign", "pending")
            if status in pathology_statuses
        ),
        _pathology_status(text, text),
    )

    size = polyp_fact.get("max_size_mm") if polyp_fact else None
    is_multiple = _fact_is_multiple(polyp_fact)
    is_single = _fact_is_single(polyp_fact)
    disposition = str(polyp_fact.get("disposition")) if polyp_fact else "未提及"
    active_bleeding = any(_is_active_bleeding_fact(fact) for fact in positive_facts)

    if pathology_status == "malignant":
        scene_id, risk_code, risk_level, status = (
            "malignant_pathology", "high", "高风险", "pathology_confirmed_malignant"
        )
    elif pathology_status == "high_grade":
        scene_id, risk_code, risk_level, status = (
            "precancerous_pathology", "high", "高风险", "high_grade_pathology_review"
        )
    elif pathology_status == "low_grade":
        scene_id, risk_code, risk_level, status = (
            "precancerous_pathology", "medium_high", "中高风险", "low_grade_pathology_review"
        )
    elif pathology_status == "indeterminate":
        scene_id, risk_code, risk_level, status = (
            "pathology_indeterminate", "review", "建议复核", "pathology_not_definitive"
        )
    elif pathology_status == "benign" and polyp_fact:
        scene_id, risk_code, risk_level, status = (
            "polyp_pathology_benign", "low", "低风险", "pathology_confirmed_benign"
        )
    elif active_bleeding and _active_bleeding_has_source(positive_facts, "varices"):
        scene_id, risk_code, risk_level, status = (
            "active_variceal_bleeding", "high", "高风险", "urgent_variceal_bleeding_review"
        )
    elif active_bleeding and _active_bleeding_has_source(positive_facts, "ulcer"):
        scene_id, risk_code, risk_level, status = (
            "active_bleeding_ulcer", "high", "高风险", "urgent_bleeding_review"
        )
    elif active_bleeding:
        scene_id, risk_code, risk_level, status = (
            "active_bleeding_review", "high", "高风险", "urgent_bleeding_review"
        )
    elif "tumor_like" in positive_scenes:
        scene_id, risk_code, risk_level, status = (
            "tumor_suspected", "high", "高风险", "tumor_exclusion_required"
        )
    elif "ulcer" in positive_scenes:
        scene_id, risk_code, risk_level, status = (
            "ulcer_review", "medium_high", "中高风险", "ulcer_specialist_review"
        )
    elif "varices" in positive_scenes:
        scene_id, risk_code, risk_level, status = (
            "varices_review", "medium_high", "中高风险", "varices_specialist_review"
        )
    elif "barrett" in positive_scenes:
        scene_id, risk_code, risk_level, status = (
            "esophageal_reflux_or_barrett", "medium", "中风险", "esophageal_specialist_review"
        )
    elif "hp_positive" in positive_scenes:
        scene_id, risk_code, risk_level, status = (
            "hp_positive_review", "medium", "中风险", "hp_result_review"
        )
    elif "residue" in positive_scenes:
        scene_id, risk_code, risk_level, status = (
            "quality_limited", "review", "建议复核", "document_quality_limited"
        )
    elif "bleeding" in positive_scenes:
        scene_id, risk_code, risk_level, status = (
            "non_active_bleeding", "medium", "中风险", "non_active_bleeding_review"
        )
    elif "tumor_like" in uncertain_scenes:
        scene_id, risk_code, risk_level, status = (
            "tumor_uncertain", "review", "建议重点复核", "uncertain_tumor_review"
        )
    elif uncertain_polyp_fact:
        scene_id, risk_code, risk_level, status = (
            "polyp_uncertain", "review", "建议复核", "uncertain_polyp_review"
        )
    elif polyp_fact and pathology_status == "pending" and disposition == "活检":
        scene_id, risk_code, risk_level, status = (
            "biopsy_pending", "medium", "中风险", "pathology_pending_after_biopsy"
        )
    elif polyp_fact and disposition == "已切除":
        elevated = (isinstance(size, (int, float)) and float(size) >= large_threshold) or is_multiple
        scene_id = "polyp_resected"
        risk_code, risk_level = ("medium_high", "中高风险") if elevated and pathology_status == "pending" else ("medium", "中风险")
        status = "pathology_pending_after_resection" if pathology_status == "pending" else "post_resection_review"
    elif polyp_fact:
        low_risk = is_single and isinstance(size, (int, float)) and float(size) < small_threshold
        scene_id = "polyp_unresected"
        risk_code, risk_level = ("low", "低风险") if low_risk else ("medium", "中风险")
        status = "followup_or_treatment_review" if low_risk else "specialist_treatment_review"
    elif "erosion" in positive_scenes:
        scene_id, risk_code, risk_level, status = (
            "erosive_gastritis", "low", "低风险", "non_bleeding_inflammation_review"
        )
    elif "inflammation" in positive_scenes:
        scene_id, risk_code, risk_level, status = (
            "mucosal_inflammation", "low", "低风险", "mucosal_inflammation_review"
        )
    else:
        scene_id, risk_code, risk_level, status = (
            "normal_or_mild", "routine", "常规复核", "routine_report_review"
        )

    primary_fact = polyp_fact or next(iter(positive_facts), None) or next(iter(uncertain_facts), None)
    positive_keywords = list(dict.fromkeys(str(fact.get("entity")) for fact in positive_facts if fact.get("entity")))
    uncertain_keywords = list(dict.fromkeys(str(fact.get("entity")) for fact in uncertain_facts if fact.get("entity")))
    negative_keywords = list(
        dict.fromkeys(
            str(fact.get("entity"))
            for fact in facts
            if fact.get("polarity") == "negative" and fact.get("entity")
        )
    )
    matched_keywords = list(dict.fromkeys([term for values in matched.values() for term in values] + positive_keywords + uncertain_keywords))
    structure = _fact_structure(primary_fact)
    factors: list[str] = [f"pathology_status={pathology_status}"]
    if structure.get("max_size_mm") is not None:
        factors.append(f"max_size_mm={structure['max_size_mm']:g}")
    if structure.get("count_value") is not None:
        factors.append(f"count={structure['count_value']}")
    elif structure.get("count_type") not in (None, "unknown"):
        factors.append(f"count_type={structure['count_type']}")
    if structure.get("disposition") not in (None, "未提及"):
        factors.append(f"disposition={structure['disposition']}")

    attention = [_structured_attention(primary_fact)]
    procedure: list[str] = []
    followup: list[str] = []
    if pathology_status == "malignant":
        attention.insert(0, "病理提示恶性，应进入高风险专科复核流程。")
        procedure.append("建议尽快由消化内镜、病理及相关专科联合评估分期与后续治疗。")
        followup.append("按专科诊疗计划完成进一步检查和治疗随访。")
    elif pathology_status == "high_grade":
        attention.insert(0, "病理提示高级别上皮内瘤变，需重点复核病理诊断与切除完整性。")
        procedure.append("建议复核切缘状态，并由消化内镜专科评估是否需要追加处理。")
        followup.append("依据切缘、完整切除情况和专科意见安排复查。")
    elif pathology_status == "low_grade":
        attention.insert(0, "病理提示低级别上皮内瘤变，需结合病灶范围与切除完整性复核。")
        procedure.append("建议由消化内镜专科结合病理结果评估完整切除或后续处理。")
        followup.append("依据病理和处置结果制定个体化复查间隔。")
    elif pathology_status == "indeterminate":
        attention.insert(0, "病理文字仅说明未检出恶性或瘤变，不能据此等同于已证实良性。")
        procedure.append("建议核对取材部位、样本代表性、完整病理诊断及临床背景，由医生判断是否需要补充取材或随访。")
        followup.append("后续安排应依据完整病理结论和医生复核，不按良性病理直接降级。")
    elif scene_id == "polyp_pathology_benign" and disposition == "已切除":
        procedure.append("良性病理已回报且原文记录已切除，建议复核切除完整性，不应重复表述为尚未处理。")
        followup.append("结合病灶数量、切除完整性及已回报病理，由医生确定个体化复查安排。")
    elif scene_id == "polyp_pathology_benign":
        procedure.append("结合病灶数量、症状和既往处置，由医生判断是否需要进一步内镜处理。")
        followup.append("结合已回报的良性病理，由医生确定个体化复查安排。")
    elif scene_id == "biopsy_pending":
        procedure.append("活检后暂不依据文字单独判断病变性质，后续处置以病理和医生复核为准。")
        followup.append("建议追踪病理结果，并据病理结论确定复查或治疗计划。")
    elif scene_id == "polyp_resected" and pathology_status == "pending":
        procedure.append("复核切除完整性、送检标本与术后记录。")
        followup.append("等待病理结果，并结合病理与切除完整性确定复查间隔。")
    elif scene_id == "polyp_resected":
        procedure.append("复核切除完整性及已回报病理，确认是否需要追加处理。")
        followup.append("依据病理、数量和尺寸由医生确定复查间隔。")
    elif scene_id == "polyp_unresected" and is_single and isinstance(size, (int, float)) and float(size) < small_threshold:
        procedure.append("由内镜专科结合形态和患者情况决定随访或后续内镜处理。")
    elif scene_id == "polyp_unresected":
        procedure.append("建议消化内镜专科评估活检或切除方案，并核对数量、尺寸和部位。")
    elif scene_id == "tumor_suspected":
        procedure.append("建议尽快复核原始图像、活检计划及病理安排，排除恶性病变。")
        followup.append("如已取材，应追踪病理结果并由专科确定后续方案。")
    elif scene_id == "active_variceal_bleeding":
        procedure.append("原文提示静脉曲张相关活动性出血线索，建议及时由消化内镜及相关专科评估出血状态和处置需求。")
    elif scene_id in {"active_bleeding_ulcer", "active_bleeding_review"}:
        procedure.append("建议及时由医生评估出血状态及是否需要内镜止血处理。")
    elif scene_id == "non_active_bleeding":
        procedure.append("原文存在陈旧性出血点、血痂或非活动性出血线索，建议医生核对是否有近期出血证据；明确无活动性出血时不进入急诊止血分支。")
        followup.append("如出现呕血、黑便、头晕、乏力等新发危险信号，应及时就医。")
    elif scene_id in {"tumor_uncertain", "polyp_uncertain"}:
        procedure.append("当前仅为不确定文字线索，建议对照原始图像和完整报告人工复核，不按已确认病灶处理。")
    elif scene_id == "ulcer_review":
        procedure.append("建议消化专科复核溃疡部位、大小、分期、出血征象以及是否已取材，并据完整资料确定后续处置。")
        followup.append("复查安排应结合症状、病因、治疗反应及病理结果由医生制定。")
    elif scene_id == "varices_review":
        procedure.append("建议由消化专科复核静脉曲张范围、分级及出血风险，必要时评估进一步内镜处理。")
        followup.append("如出现呕血、黑便、头晕或乏力等表现，应及时就医。")
    elif scene_id == "esophageal_reflux_or_barrett":
        procedure.append("原文包含反流性食管炎或 Barrett 相关文字线索，需核对内镜分级、活检和病理资料，不能仅凭关键词确定性质。")
        followup.append("由消化专科结合完整报告和病理结果制定复查安排。")
    elif scene_id == "hp_positive_review":
        procedure.append("原文提示幽门螺杆菌阳性，建议由医生核对检测方法、既往治疗及禁忌后决定是否需要规范处置。")
        followup.append("后续是否复测及复测时间由医生结合治疗情况确定。")
    elif scene_id == "quality_limited":
        procedure.append("原文提示残渣、泡沫、遮挡或清洁度不足，本次观察范围可能受限；建议医生判断是否需要补充图像或重新检查。")
        followup.append("检查质量受限不等同于未见病变。")
    elif scene_id == "erosive_gastritis":
        followup.append("结合症状、用药和医生意见安排常规复核。")
    elif scene_id == "mucosal_inflammation":
        followup.append("原文仅提示充血或红斑等黏膜表现，建议结合症状和完整内镜报告由医生复核，不等同于糜烂诊断。")

    evidence = [
        "结构化事实："
        + "；".join(
            f"{key}={value}"
            for key, value in structure.items()
            if value not in (None, "", "unknown", "未提及")
        )
        + "。"
    ] if structure else []
    return {
        "scene_id": scene_id,
        "scene": {
            "id": scene_id,
            "matched_keywords": matched_keywords,
            "positive_keywords": positive_keywords,
            "uncertain_keywords": uncertain_keywords,
            "negative_keywords": negative_keywords,
            "details": structure,
        },
        "risk_level": risk_level,
        "risk_profile": {
            "code": risk_code,
            "level": risk_level,
            "status": status,
            "pathology_status": pathology_status,
            "factors": factors,
            "structure": structure,
            "policy": policy,
        },
        "advice_sections": {
            "attention": attention,
            "medication": [],
            "procedure": procedure,
            "followup": followup,
            "evidence": evidence,
            "suggestions": list(dict.fromkeys(suggestions)),
        },
    }


def parse_report_text(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    normalized = re.sub(r"\s+", " ", raw.lower())
    matched: dict[str, list[str]] = {}
    negated: dict[str, list[str]] = {}
    uncertain: dict[str, list[str]] = {}
    for scene, terms in KEYWORD_SCENES.items():
        positive_hits: list[str] = []
        negated_hits: list[str] = []
        uncertain_hits: list[str] = []
        for term in terms:
            occurrences = _term_matches(normalized, term.lower())
            polarities = {
                _polarity_for_occurrence(normalized, occurrence.start(), occurrence.end())
                for occurrence in occurrences
            }
            if "positive" in polarities or "uncertain" in polarities:
                positive_hits.append(term)
            if "negative" in polarities:
                negated_hits.append(term)
            if "uncertain" in polarities:
                uncertain_hits.append(term)
        if positive_hits:
            matched[scene] = positive_hits
        if negated_hits:
            negated[scene] = negated_hits
        if uncertain_hits:
            uncertain[scene] = uncertain_hits

    if "tumor_like" in matched or "bleeding" in matched:
        risk_level = "高优先复核"
        disease_scene = "高风险文字线索"
    elif any(scene in matched for scene in ("ulcer", "polyp", "barrett", "varices")):
        risk_level = "建议重点复核"
        disease_scene = "病变相关文字线索"
    elif any(scene in matched for scene in ("erosion", "inflammation", "hp_positive", "biopsy", "residue")):
        risk_level = "常规/建议复核"
        disease_scene = "炎症、随访或质量相关线索"
    elif negated:
        risk_level = "需人工核对否定语义"
        disease_scene = "否定性文字线索"
    else:
        risk_level = "资料不足"
        disease_scene = "未提取到明确关键词"

    catalog_matches = _catalog_rule_matches(raw)
    if catalog_matches:
        strongest = max(catalog_matches, key=lambda item: (_risk_rank(item["risk_level"]), int(item["priority"])))
        if _risk_rank(strongest["risk_level"]) > _risk_rank(risk_level):
            risk_level = str(strongest["risk_level"])
        disease_scene = f"{disease_scene}；{strongest['name']}"

    suggestions: list[str] = []
    for rule in catalog_matches:
        for item in rule["suggestions"]:
            if item not in suggestions:
                suggestions.append(item)
    for scene in OCR_SCENE_PRIORITY:
        if scene not in matched:
            continue
        for item in rule_for_status(OCR_RULE_KEYS[scene])["suggestion"]:
            if item not in suggestions:
                suggestions.append(item)
    if not suggestions:
        fallback_key = "OCR_NEGATED_ONLY" if negated else "OCR_NO_KEYWORDS"
        suggestions.extend(rule_for_status(fallback_key)["suggestion"])
    case_evidence = _extract_case_evidence(raw)
    clinical_facts = _extract_clinical_facts(raw)
    priority_policy = load_report_priority_policy()
    for item in _case_specific_suggestions(case_evidence):
        if item not in suggestions:
            suggestions.append(item)
    for item in _clinical_fact_suggestions(clinical_facts, priority_policy):
        if item not in suggestions:
            suggestions.append(item)
    review_priority = risk_level
    report_contract = _derive_report_contract(raw, clinical_facts, matched, suggestions, priority_policy)
    applied_policy = report_contract["risk_profile"]["policy"]
    for section in ("attention", "procedure", "followup"):
        for item in report_contract["advice_sections"][section]:
            if item not in suggestions:
                suggestions.append(item)
    if DISCLAIMER not in suggestions:
        suggestions.append(DISCLAIMER)
    report_contract["advice_sections"]["suggestions"] = list(suggestions)

    return {
        "schema_version": "2.0",
        "raw_text": raw,
        "fields": extract_report_fields(raw),
        "disease_scene": disease_scene,
        "review_priority": review_priority,
        "extracted_terms": matched,
        "matched_rules": [
            f"{item['name']}（命中：{'、'.join(item['matched_keywords'])}）"
            for item in catalog_matches
        ],
        "matches": catalog_matches,
        "negated_terms": negated,
        "uncertain_terms": uncertain,
        "case_evidence": case_evidence,
        "clinical_facts_schema_version": "2.0",
        "clinical_facts": clinical_facts,
        "report_suggestion": suggestions,
        "disclaimer": DISCLAIMER,
        "rules_version": f"desktop-core-2.0+{applied_policy['catalog_version']}+{applied_policy['version']}",
        **report_contract,
    }


def fuse_image_and_report(image_result: dict[str, Any], report_result: dict[str, Any] | None) -> dict[str, Any]:
    report_result = report_result or {}
    terms = report_result.get("extracted_terms") or {}
    image_has_polyp = image_result.get("status") in {
        "HIGH_PRIORITY_POLYP",
        "MEDIUM_PRIORITY_POLYP",
        "POLYP_REVIEW",
    }
    report_has_polyp = "polyp" in terms
    if not report_result.get("raw_text"):
        consistency = "OCR 未提供有效文字，仅显示图像模型结果"
    elif image_has_polyp and report_has_polyp:
        consistency = "图像提示与报告文字对息肉线索呈高一致性，仍需医生复核"
    elif image_has_polyp and not report_has_polyp:
        consistency = "图像模型提示疑似区域，但报告文字未提及，建议医生重点复核"
    elif report_has_polyp and not image_has_polyp:
        consistency = "报告文字提及息肉，但当前截图未发现，可能未覆盖对应病灶区域"
    else:
        consistency = "当前图像与报告文字均未形成明确息肉一致性提示"
    quality_issues = (image_result.get("quality") or {}).get("issues") or []
    if quality_issues:
        consistency += "；图像存在质量限制，图像侧提示需降权理解"
    return {
        "consistency": consistency,
        "image_status": image_result.get("status", ""),
        "report_scene": report_result.get("disease_scene", ""),
        "image_quality_issues": quality_issues,
        "disclaimer": DISCLAIMER,
    }
