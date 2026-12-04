"""Deterministic, source-aware fusion of image AI and confirmed OCR evidence.

This module does not diagnose disease and does not change V24 model output. It
only compares two already verified local evidence sources after a clinician has
confirmed that they belong to the same examination.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any


NOTICE = "AI结果仅供医生复核参考，不作为独立诊断结论。"
_RISK_ORDER = {"low": 0, "review": 1, "high": 2}
_NEGATION_MARKERS = (
    "未发现",
    "未见",
    "不考虑",
    "未考虑",
    "不支持",
    "未支持",
    "不提示",
    "未提示",
    "否认",
    "已排除",
    "排除",
    "无",
)
_CLAUSE_BREAKS = re.compile(r"[，,。；;：:\n\r！？!?]")
_NEGATION_RESETS = re.compile(r"但|然而|不过|却|可见|另见|同时见|并见|仍见|发现|提示|考虑|支持|见")
_UNCERTAIN_EXCLUSION = re.compile(r"(?:不|不能|未能|尚不能|难以|待|需|建议)\s*排除$")
_CONCEPT_TERMS = {
    "polyp": ("息肉", "隆起", "腺瘤"),
    "obstruction": ("残渣", "泡沫", "遮挡", "清洁度差", "粪水"),
    "bleeding_or_ulcer": ("活动性出血", "出血", "血痂", "溃疡", "深溃疡"),
    "inflammation": ("胃炎", "食管炎", "结肠炎", "糜烂", "充血", "水肿"),
    "tumor_or_pathology": ("肿瘤", "占位", "癌", "恶性", "病理", "活检"),
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_items(value: Any) -> list[Mapping[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _risk(value: Any) -> str:
    normalized = _text(value).lower()
    return normalized if normalized in _RISK_ORDER else "low"


def _max_risk(*values: Any) -> str:
    return max((_risk(value) for value in values), key=_RISK_ORDER.__getitem__)


def _dedupe(values: Sequence[str], limit: int = 8) -> list[str]:
    result: list[str] = []
    for value in values:
        normalized = re.sub(r"\s+", " ", _text(value))
        if normalized and normalized not in result:
            result.append(normalized)
        if len(result) >= limit:
            break
    return result


def _is_locally_negated(text: str, term_start: int) -> bool:
    prefix = text[:term_start]
    clause_start = 0
    for match in _CLAUSE_BREAKS.finditer(prefix):
        clause_start = match.end()
    clause_prefix = prefix[clause_start:][-24:]
    candidates: list[tuple[int, int, str]] = []
    for marker in _NEGATION_MARKERS:
        for match in re.finditer(re.escape(marker), clause_prefix):
            candidates.append((match.start(), match.end(), marker))
    if not candidates:
        return False
    marker_start, marker_end, marker = max(candidates, key=lambda item: item[0])
    if marker.endswith("排除") and _UNCERTAIN_EXCLUSION.search(clause_prefix[:marker_end]):
        return False
    gap = clause_prefix[marker_end:]
    if len(gap) > 12 or _NEGATION_RESETS.search(gap):
        return False
    return marker_start >= 0


def _term_state(text: str, terms: Sequence[str]) -> str:
    """Return positive, negative, mixed, or absent for one concept.

    Negation is intentionally local and conservative. Ambiguous text becomes
    mixed so the workstation asks for review instead of silently deciding.
    """

    positive = False
    negative = False
    for term in terms:
        for match in re.finditer(re.escape(term), text, flags=re.IGNORECASE):
            if _is_locally_negated(text, match.start()):
                negative = True
            else:
                positive = True
    if positive and negative:
        return "mixed"
    if positive:
        return "positive"
    if negative:
        return "negative"
    return "absent"


def _ocr_text(ocr: Mapping[str, Any]) -> str:
    structured = ocr.get("structured") if isinstance(ocr.get("structured"), Mapping) else {}
    return "\n".join(
        _text(structured.get(key))
        for key in ("findings_text", "diagnosis_text", "original_recommendation")
        if _text(structured.get(key))
    )


def fuse_verified_evidence(
    image: Mapping[str, Any],
    ocr: Mapping[str, Any],
) -> dict[str, Any]:
    """Create a bounded, explainable fusion summary from normalized evidence."""

    image_status = _text(image.get("status")) or "quality_insufficient"
    findings = _as_items(image.get("findings"))
    image_concepts: set[str] = set()
    image_risks: list[str] = []
    for finding in findings:
        label = _text(finding.get("label"))
        if "息肉" in label:
            image_concepts.add("polyp")
        if any(term in label for term in ("残渣", "泡沫", "遮挡")):
            image_concepts.add("obstruction")
        image_risks.append(_risk(finding.get("risk_level")))

    report_text = _ocr_text(ocr)
    ocr_states = {
        concept: _term_state(report_text, terms)
        for concept, terms in _CONCEPT_TERMS.items()
    }
    matched_rule_ids = {_text(value) for value in (ocr.get("matched_rule_ids") or [])}
    if "large_or_multiple_polyps" in matched_rule_ids and ocr_states["polyp"] == "absent":
        ocr_states["polyp"] = "positive"
    if "active_bleeding_ulcer" in matched_rule_ids and ocr_states["bleeding_or_ulcer"] == "absent":
        ocr_states["bleeding_or_ulcer"] = "positive"

    agreements: list[str] = []
    conflicts: list[str] = []
    review_focus: list[str] = []
    missing: list[str] = []

    if image_status == "quality_insufficient":
        missing.append("图像质量不足，不能进行可靠的图像AI与OCR文字一致性比较。")
        review_focus.append("请先复核原图清晰度、照明、反光和可视范围，再决定是否重新采集图像。")
    else:
        for concept, label in (("polyp", "息肉"), ("obstruction", "残渣/遮挡")):
            image_positive = concept in image_concepts
            ocr_state = ocr_states[concept]
            if image_positive and ocr_state == "positive":
                agreements.append(f"图像AI与OCR结构化文字均提供{label}相关证据。")
            elif image_positive and ocr_state in {"negative", "mixed"}:
                conflicts.append(f"图像AI提供{label}相关候选区域，但OCR结构化文字包含否定或相互矛盾的{label}表述。")
                review_focus.append("请回看原图或完整检查视频，并核对报告所见对应的部位、图号和检查时点。")
            elif image_positive:
                missing.append(f"OCR结构化字段未提供{label}相关文字，暂不能核对该图像候选区域与报告所见是否一致。")
            elif ocr_state == "positive":
                review_focus.append(f"OCR文字含{label}相关描述，但当前单图AI未返回同类候选区域；单图结果不能否定报告文字。")

    if ocr_states["bleeding_or_ulcer"] in {"positive", "mixed"}:
        review_focus.append("OCR文字含出血或溃疡相关线索；当前图像模型不支持对此类病变作独立判断，需医生核对原始资料。")
    if ocr_states["inflammation"] in {"positive", "mixed"}:
        review_focus.append("OCR文字含炎症、糜烂或充血相关线索；当前图像模型不支持对此类病变作独立判断。")
    if ocr_states["tumor_or_pathology"] in {"positive", "mixed"}:
        review_focus.append("OCR文字含占位、肿瘤或病理相关线索；应直接核对正式病理和医生复核记录，不能由单图模型推断性质。")

    structured = ocr.get("structured") if isinstance(ocr.get("structured"), Mapping) else {}
    if not _text(structured.get("findings_text")) and not _text(structured.get("diagnosis_text")):
        missing.append("OCR未提取到有效的检查所见或诊断意见，融合结论仅能作为信息缺口提示。")
    confidence = ocr.get("text_confidence")
    if isinstance(confidence, (int, float)) and confidence < 0.65:
        missing.append("OCR文字可信度偏低，需先人工校对原文后重新分析。")
    missing.append("当前图像模型能力仅覆盖疑似息肉和残渣/泡沫/遮挡，不评价炎症、溃疡、出血或良恶性。")

    agreements = _dedupe(agreements)
    conflicts = _dedupe(conflicts)
    review_focus = _dedupe(review_focus)
    missing = _dedupe(missing)
    if image_status == "quality_insufficient":
        state = "insufficient"
    elif conflicts:
        state = "conflict"
    elif agreements and not review_focus:
        state = "aligned"
    elif agreements or review_focus:
        state = "mixed"
    else:
        state = "insufficient"

    risk_level = _max_risk(
        *(image_risks or ["low"]),
        ocr.get("risk_level"),
        "review" if conflicts else "low",
    )
    return {
        "state": state,
        "risk_level": risk_level,
        "agreements": agreements,
        "conflicts": conflicts,
        "review_focus": review_focus,
        "missing_information": missing,
        "image_concepts": sorted(image_concepts),
        "ocr_concepts": sorted(
            concept for concept, concept_state in ocr_states.items() if concept_state in {"positive", "mixed"}
        ),
        "notice": NOTICE,
    }


__all__ = ["NOTICE", "fuse_verified_evidence"]
