from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping, Sequence


DISCLAIMER = "AI结果仅供医生复核参考，不作为独立诊断结论。"
SCHEMA_VERSION = "1.0"

_AI_CLINICAL_FIELDS = {
    "advice",
    "ai_advice",
    "ai_suggestion",
    "clinical_conclusion",
    "conclusion",
    "diagnosis",
    "diagnostic_opinion",
    "doctor_advice",
    "medication",
    "medications",
    "prescription",
    "recommendation",
    "recommendations",
    "surgery",
    "surgery_advice",
    "treatment",
    "treatment_plan",
}
_AI_CLINICAL_ASSERTION_TERMS = (
    "确诊",
    "处方",
    "开药",
    "服用",
    "用药剂量",
    "必须手术",
    "无需手术",
    "治疗方案",
)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _first(mapping: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return ""


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return _text(value).casefold() in {"1", "true", "yes", "y", "signed", "已签署", "是"}


def _as_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    if value in (None, ""):
        return []
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return list(value)
    return [value]


_SCORE_STATUS_CLASSES = {
    "HIGH_PRIORITY_POLYP": "polyp",
    "MEDIUM_PRIORITY_POLYP": "polyp",
    "POLYP_REVIEW": "polyp",
    "LIKELY_FALSE_POSITIVE": "polyp",
    "RESIDUE_HIGH": "residue",
    "CLEANLINESS_REVIEW": "residue",
}

_DOCTOR_RESULT_LABELS = {
    "true_polyp": "确认息肉",
    "false_positive": "排除息肉",
    "no_abnormality": "未见明确异常",
    "uncertain": "不确定，需继续复核",
    "not_documented": "未记录医生结果",
}


def _verified_primary_score(ai_evidence: Mapping[str, Any], status_code: str) -> Any:
    """Return a score only when its declared scope matches the displayed status."""
    expected_class = _SCORE_STATUS_CLASSES.get(status_code)
    if not expected_class:
        return ""
    if _text(ai_evidence.get("primary_class")) != expected_class:
        return ""
    if _text(ai_evidence.get("score_scope")) != expected_class:
        return ""
    if not _truthy(ai_evidence.get("score_verified")):
        return ""
    if not _truthy(ai_evidence.get("model_trigger_score_available")):
        return ""
    return _first(ai_evidence, "model_trigger_score")


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _sha256_payload(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _escape(value: Any) -> str:
    return html.escape(_text(value), quote=True)


def _mask_patient_id(value: Any) -> str:
    patient_id = _text(value)
    if not patient_id:
        return "未提供"
    if "*" in patient_id:
        return patient_id
    if len(patient_id) == 1:
        return "*"
    if len(patient_id) == 2:
        return f"{patient_id[0]}*"
    if len(patient_id) <= 4:
        return f"{patient_id[0]}{'*' * (len(patient_id) - 2)}{patient_id[-1]}"
    return f"{patient_id[:2]}{'*' * min(8, len(patient_id) - 4)}{patient_id[-2:]}"


def _mask_name(value: Any) -> str:
    name = _text(value)
    if not name:
        return ""
    if "*" in name:
        return name
    return f"{name[0]}{'*' * max(1, len(name) - 1)}"


def _safe_filename(value: Any) -> str:
    name = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "_", _text(value))
    name = re.sub(r"\s+", "_", name).strip(" ._")
    return name[:80] or "未编号检查"


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    os.replace(temporary, path)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_exam(exam_info: Mapping[str, Any]) -> dict[str, str]:
    patient_id = _first(exam_info, "masked_patient_id", "patient_id", "患者脱敏ID", "患者ID")
    return {
        "patient_masked_id": _mask_patient_id(patient_id),
        "exam_number": _text(
            _first(
                exam_info,
                "exam_number",
                "accession_number",
                "exam_id",
                "检查号",
                "检查编号",
            )
        )
        or "未提供",
        "exam_type": _text(
            _first(exam_info, "exam_type", "check_type", "examination_item", "检查类型", "检查项目")
        )
        or "未提供",
        "exam_date": _text(
            _first(exam_info, "exam_date", "exam_time", "check_date", "检查日期", "检查时间")
        )
        or "未提供",
    }


def _normalize_ocr(ocr_fields: Mapping[str, Any]) -> dict[str, str]:
    normalized = {
        "patient_name_masked": _mask_name(
            _first(ocr_fields, "patient_name", "name", "姓名", "患者姓名")
        ),
        "age": _text(_first(ocr_fields, "age", "年龄")),
        "examination_item": _text(
            _first(ocr_fields, "examination_item", "exam_item", "检查项目")
        ),
        "findings": _text(
            _first(ocr_fields, "findings", "examination_findings", "检查所见")
        ),
        "diagnostic_opinion": _text(
            _first(ocr_fields, "diagnostic_opinion", "diagnosis_opinion", "诊断意见")
        ),
        "original_advice": _text(
            _first(
                ocr_fields,
                "original_advice",
                "source_advice",
                "原始建议",
                "医嘱建议",
            )
        ),
        "pathology_result": _text(_first(ocr_fields, "pathology_result", "病理结果")),
        "hp_result": _text(_first(ocr_fields, "hp_result", "HP结果")),
        "source_hash": _sha256_payload(dict(ocr_fields)) if ocr_fields else "",
    }
    return normalized


def _normalize_structured_lesions(value: Any) -> list[dict[str, str]]:
    """Keep only explicitly documented doctor lesion fields; never infer values."""
    lesions: list[dict[str, str]] = []
    for item in _as_list(value):
        source = _as_mapping(item)
        if source:
            morphology = _text(
                _first(
                    source,
                    "morphology_description",
                    "morphology",
                    "description",
                    "finding",
                    "appearance",
                    "形态",
                    "描述",
                )
            )
            max_diameter = _text(
                _first(
                    source,
                    "max_diameter",
                    "maximum_diameter",
                    "largest_diameter",
                    "max_size",
                    "size",
                    "最大径",
                    "最大直径",
                    "大小",
                )
            )
            handling = _text(
                _first(
                    source,
                    "disposition",
                    "handling",
                    "action",
                    "treatment",
                    "处置",
                    "处置记录",
                    "处理记录",
                )
            )
            size_parts = []
            count = _text(
                _first(source, "count", "quantity", "number", "lesion_count", "数量")
            )
            if count:
                size_parts.append(f"数量 {count}")
            if max_diameter:
                size_parts.append(f"最大径 {max_diameter}")
            lesions.append(
                {
                    "location": _text(_first(source, "location", "site", "部位")),
                    "count": count,
                    "max_diameter": max_diameter,
                    "morphology_description": morphology,
                    "handling": handling,
                    # Legacy renderer/JSON consumers can continue using these aliases.
                    "description": morphology,
                    "size": "；".join(size_parts),
                    "doctor_assessment": _text(
                        _first(source, "doctor_assessment", "assessment", "review_result", "医生判断")
                    ),
                }
            )
        elif _text(item):
            # Older records sometimes stored a free-text lesion description only.
            lesions.append(
                {
                    "location": "",
                    "count": "",
                    "max_diameter": "",
                    "morphology_description": _text(item),
                    "handling": "",
                    "description": _text(item),
                    "size": "",
                    "doctor_assessment": "",
                }
            )
    return lesions


def _normalize_review_text(doctor_review: Mapping[str, Any], *keys: str) -> str:
    return _text(_first(doctor_review, *keys))


def _identity_service_verified(source: Mapping[str, Any]) -> bool:
    """Accept an electronic-signature label only with explicit service evidence."""
    service = _as_mapping(
        _first(source, "hospital_identity_service", "identity_service", "identity_provider")
    )
    direct = _truthy(
        _first(
            source,
            "hospital_identity_verified",
            "identity_service_verified",
            "identity_verified",
            "electronic_signature_verified",
        )
    )
    if direct:
        return True
    return bool(
        service
        and _truthy(_first(service, "connected", "is_connected", "available"))
        and _truthy(_first(service, "verified", "identity_verified", "signature_verified"))
    )


def _normalize_lesions(value: Any) -> list[dict[str, str]]:
    lesions: list[dict[str, str]] = []
    for item in _as_list(value):
        if isinstance(item, Mapping):
            lesions.append(
                {
                    "location": _text(_first(item, "location", "site", "部位")) or "未注明",
                    "description": _text(
                        _first(item, "description", "morphology", "finding", "描述", "形态")
                    )
                    or "未注明",
                    "size": _text(_first(item, "size", "尺寸", "大小")) or "未注明",
                    "doctor_assessment": _text(
                        _first(item, "doctor_assessment", "assessment", "review_result", "医生判断")
                    )
                    or "未填写",
                    "handling": _text(
                        _first(item, "handling", "disposition", "action", "处理记录")
                    )
                    or "未填写",
                }
            )
        else:
            description = _text(item)
            if description:
                lesions.append(
                    {
                        "location": "未注明",
                        "description": description,
                        "size": "未注明",
                        "doctor_assessment": "未填写",
                        "handling": "未填写",
                    }
                )
    return lesions


def _normalize_recommendations(value: Any) -> list[str]:
    recommendations: list[str] = []
    for item in _as_list(value):
        text = _text(item)
        if text:
            recommendations.append(text)
    return recommendations


def _external_ai_display_fields(content: str) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "conclusion": "",
        "evidence": "",
        "recommendations": [],
        "information_gaps": [],
        "follow_up": "",
    }
    label_map = {
        "AI结论草稿": "conclusion",
        "AI复核依据": "evidence",
        "AI建议": "recommendations",
        "信息缺口": "information_gaps",
        "AI随访提示": "follow_up",
    }
    for raw_line in content.splitlines():
        line = raw_line.strip()
        match = re.match(r"^-\s*\[([^\]]+)]\s*(.+)$", line)
        if not match:
            continue
        target = label_map.get(match.group(1).strip())
        text = match.group(2).strip()
        if not target or not text:
            continue
        if isinstance(fields[target], list):
            if text not in fields[target]:
                fields[target].append(text)
        elif not fields[target]:
            fields[target] = text
    if not any(fields.values()):
        fallback = [
            line.strip()
            for line in content.splitlines()
            if line.strip()
            and line.strip() != DISCLAIMER
            and not re.search(r"(?:事实引用|字段校验|字段未采用|external_ai_draft_|F-(?:IMG|DOC|OCR)-\d+)", line)
        ]
        if fallback:
            fields["recommendations"] = [fallback[0][:500]]
    return fields


def _normalize_external_ai_assistance(value: Any) -> list[dict[str, Any]]:
    assistance: list[dict[str, Any]] = []
    for item in _as_list(value)[:3]:
        source = _as_mapping(item)
        content = _text(source.get("content"))[:24000]
        draft_id = _text(source.get("draft_id"))[:160]
        if not content or not draft_id:
            continue
        state = _text(source.get("review_state"))
        assistance.append(
            {
                "draft_id": draft_id,
                "provider": _text(source.get("provider"))[:120] or "未标注服务商",
                "model": _text(source.get("model"))[:160] or "未标注模型",
                "prompt_version": _text(source.get("prompt_version"))[:160],
                "generated_at": _text(source.get("generated_at"))[:80],
                "content": content,
                "display": _external_ai_display_fields(content),
                "output_sha256": _text(source.get("output_sha256"))[:64],
                "review_state": state if state in {"doctor_quoted", "ai_reference_not_adopted"} else "ai_reference_not_adopted",
            }
        )
    return assistance


def _quality_text(doctor_review: Mapping[str, Any], media_evidence: Any) -> tuple[str, str]:
    doctor_quality = _first(
        doctor_review,
        "image_quality",
        "quality_assessment",
        "doctor_quality_assessment",
        "图像质量",
    )
    if isinstance(doctor_quality, Mapping):
        summary = _text(_first(doctor_quality, "summary", "level", "result", "结论", "等级"))
        issues = "；".join(_text(item) for item in _as_list(doctor_quality.get("issues")) if _text(item))
        doctor_quality = "；".join(item for item in (summary, issues) if item)
    if _text(doctor_quality):
        return _text(doctor_quality), "医生复核"

    media_items = _as_list(media_evidence.get("items") if isinstance(media_evidence, Mapping) and "items" in media_evidence else media_evidence)
    hints: list[str] = []
    for item in media_items:
        if not isinstance(item, Mapping):
            continue
        quality = item.get("quality") or item.get("quality_assessment")
        if isinstance(quality, Mapping):
            level = _text(_first(quality, "level", "summary", "result", "等级"))
            issues = [_text(value) for value in _as_list(quality.get("issues")) if _text(value)]
            hint = "；".join([level, *issues] if level else issues)
        else:
            hint = _text(quality)
        hint = _neutralize_ai_text(hint)
        if hint and hint not in hints:
            hints.append(hint)
    if hints:
        return "；".join(hints), "采集/AI质量提示，待医生确认"
    return "未填写", "待医生复核"


def _normalize_media(media_evidence: Any) -> list[dict[str, Any]]:
    if isinstance(media_evidence, Mapping) and "items" in media_evidence:
        items = _as_list(media_evidence.get("items"))
    else:
        items = _as_list(media_evidence)
    normalized: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        source = _text(_first(item, "source_path", "path", "image", "file"))
        visuals: list[dict[str, str]] = []
        for asset in _as_list(item.get("report_visual_assets")):
            if not isinstance(asset, Mapping):
                continue
            data_uri = _text(asset.get("data_uri"))
            if not data_uri.startswith("data:image/") or ";base64," not in data_uri or len(data_uri) > 3_000_000:
                continue
            expected_hash = _text(asset.get("sha256")).casefold()
            try:
                encoded = data_uri.split(";base64,", 1)[1]
                decoded = base64.b64decode(encoded, validate=True)
            except (IndexError, ValueError):
                continue
            if len(expected_hash) != 64 or hashlib.sha256(decoded).hexdigest() != expected_hash:
                continue
            visuals.append(
                {
                    "label": _text(asset.get("label")) or "影像证据",
                    "file_name": Path(_text(asset.get("file_name"))).name,
                    "sha256": expected_hash,
                    "data_uri": data_uri,
                }
            )
        normalized.append(
            {
                "media_id": _text(_first(item, "media_id", "id")),
                "media_type": _text(_first(item, "media_type", "type")) or "image",
                "source_name": Path(source).name if source else "",
                "source_sha256": _text(_first(item, "source_sha256", "sha256", "source_hash")),
                "dimensions": _text(_first(item, "dimensions", "image_size", "size")),
                "quality": _safe_technical_value(
                    item.get("quality") or item.get("quality_assessment") or ""
                ),
                "visual_assets": visuals,
            }
        )
    return normalized


def _neutralize_ai_text(value: Any) -> str:
    text = _text(value)
    if any(term in text for term in _AI_CLINICAL_ASSERTION_TERMS):
        return "[已排除非技术性AI临床文本]"
    return text


def _safe_technical_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            _text(key): _safe_technical_value(item)
            for key, item in value.items()
            if _text(key).casefold() not in _AI_CLINICAL_FIELDS
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_safe_technical_value(item) for item in value]
    if isinstance(value, Path):
        return value.name
    if isinstance(value, str):
        return _neutralize_ai_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _text(value)


def _normalize_fusion_summary(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    state = _text(value.get("state"))
    risk_level = _text(value.get("risk_level"))
    if state not in {"aligned", "mixed", "conflict", "insufficient"}:
        return {}
    if risk_level not in {"low", "review", "high"}:
        return {}

    def lines(key: str) -> list[str]:
        return [
            _text(item)[:500]
            for item in _as_list(value.get(key))[:8]
            if _text(item)
        ]

    return {
        "state": state,
        "risk_level": risk_level,
        "agreements": lines("agreements"),
        "conflicts": lines("conflicts"),
        "review_focus": lines("review_focus"),
        "missing_information": lines("missing_information"),
        "notice": DISCLAIMER,
    }


def _normalize_reconstruction_provenance(value: Any) -> dict[str, Any]:
    """Keep only auditable, non-clinical spatial-map provenance in a report.

    The current product produces a relative sparse point cloud, not a patient
    mesh.  This normalizer deliberately rejects arbitrary point arrays, lesion
    coordinates and free-text conclusions so a report cannot turn a visual
    preview into a localisation or measurement claim.
    """
    if not isinstance(value, Mapping):
        return {}
    if _text(value.get("state")) != "completed":
        return {}
    source_hash = _text(value.get("source_video_sha256") or value.get("source_hash")).lower()
    if len(source_hash) != 64 or any(character not in "0123456789abcdef" for character in source_hash):
        return {}
    try:
        start_ms = int(value.get("source_window_start_ms"))
        end_ms = int(value.get("source_window_end_ms"))
        frame_count = int(value.get("frame_count_used"))
        accepted_pairs = int(value.get("accepted_pairs"))
    except (TypeError, ValueError):
        return {}
    quality = value.get("reconstruction_quality")
    if (
        start_ms < 0
        or end_ms <= start_ms
        or frame_count < 8
        or accepted_pairs < 3
        or not isinstance(quality, Mapping)
        or _text(quality.get("state")) not in {"relative_map_candidate", "relative_map_only"}
        or bool(value.get("metric_scale_available"))
        or bool(value.get("mesh_generated"))
    ):
        return {}
    try:
        score = float(quality.get("score"))
        valid_frames = int(quality.get("valid_frames"))
        checked_frames = int(quality.get("checked_frames"))
    except (TypeError, ValueError):
        return {}
    if not 0.0 <= score <= 100.0 or valid_frames < 0 or checked_frames < valid_frames:
        return {}
    return {
        "representation": "relative_sparse_point_cloud",
        "source_video_sha256": source_hash,
        "source_window_start_ms": start_ms,
        "source_window_end_ms": end_ms,
        "frame_count_used": frame_count,
        "accepted_pairs": accepted_pairs,
        "calibration_used": bool(value.get("calibration_used")),
        "metric_scale_available": False,
        "mesh_generated": False,
        "quality_state": _text(quality.get("state")),
        "quality_score": round(score, 2),
        "valid_frames": valid_frames,
        "checked_frames": checked_frames,
        "localization_scope": "仅供连续视频的相对空间关系浏览；不可用于毫米测量、病灶大小、手术定位或独立诊断。",
        "notice": DISCLAIMER,
    }


def _normalize_ai(ai_evidence: Mapping[str, Any]) -> dict[str, Any]:
    source_type = _text(ai_evidence.get("source_type")) or "image_ai"
    source_labels = {
        "image_ai": "本地三模型 AI 辅助分析",
        "ocr_document": "报告 OCR 与规则分析",
        "video_keyframe_reviews": "视频关键帧医生复核",
    }
    status_code = _neutralize_ai_text(
        _first(ai_evidence, "status", "v24_status", "status_code", "presentation_status")
    ) or "未提供"
    findings: list[dict[str, Any]] = []
    for item in _as_list(_first(ai_evidence, "findings", "fused_results", "detections")):
        if not isinstance(item, Mapping):
            continue
        findings.append(
            {
                "candidate_label": _neutralize_ai_text(
                    _first(item, "class_name", "label", "class", "name")
                )
                or "未标注",
                "model_trigger_score": _first(
                    item,
                    "model_trigger_score",
                    "final_conf",
                ),
                "box": _safe_technical_value(_first(item, "box", "bbox", "xyxy")),
                "evidence_models": _safe_technical_value(
                    _first(item, "evidence_models", "models")
                ),
            }
        )
    omitted = sorted(
        _text(key)
        for key in ai_evidence
        if _text(key).casefold() in _AI_CLINICAL_FIELDS
    )
    video_keyframes = []
    for item in _as_list(ai_evidence.get("video_keyframe_reviews")):
        if not isinstance(item, Mapping):
            continue
        video_keyframes.append(
            {
                "frame_index": int(item.get("frame_index") or 0),
                "timestamp_ms": int(item.get("timestamp_ms") or 0),
                "label": _text(item.get("label")) or "未标注",
                "decision": _text(item.get("decision")) or "未记录",
            }
        )
    return {
        "source_type": source_type,
        "source_label": source_labels.get(source_type, "本地结构化证据"),
        "status_code": status_code,
        "model_trigger_score": _verified_primary_score(ai_evidence, status_code),
        "findings": findings,
        "finding_count": len(findings),
        "video_keyframes": video_keyframes,
        "quality": _safe_technical_value(ai_evidence.get("quality") or {}),
        "model_fingerprint": _safe_technical_value(
            ai_evidence.get("runtime_fingerprint")
            or ai_evidence.get("model_fingerprint")
            or {}
        ),
        "thresholds": _safe_technical_value(
            ai_evidence.get("thresholds")
            or ai_evidence.get("threshold_config")
            or ai_evidence.get("inference_parameters")
            or {}
        ),
        "fusion_summary": _normalize_fusion_summary(ai_evidence.get("local_fusion_summary")),
        "reconstruction_provenance": _normalize_reconstruction_provenance(
            ai_evidence.get("reconstruction_provenance")
        ),
        "source_evidence_hash": _sha256_payload(dict(ai_evidence)) if ai_evidence else "",
        "omitted_ai_clinical_fields": omitted,
    }


def _build_local_review_guidance(
    ai: Mapping[str, Any],
    review: Mapping[str, Any],
    ocr: Mapping[str, Any],
) -> dict[str, Any]:
    """Build evidence-bound review guidance without inventing clinical facts."""

    status = _text(ai.get("status_code")).upper()
    labels = " ".join(
        _text(item.get("candidate_label")).casefold()
        for item in _as_list(ai.get("findings"))
        if isinstance(item, Mapping)
    )
    is_polyp = status in {
        "HIGH_PRIORITY_POLYP",
        "MEDIUM_PRIORITY_POLYP",
        "POLYP_REVIEW",
        "LIKELY_FALSE_POSITIVE",
    } or any(term in labels for term in ("polyp", "息肉"))
    is_residue = status in {"RESIDUE_HIGH", "CLEANLINESS_REVIEW"} or any(
        term in labels for term in ("residue", "debris", "foam", "残渣", "泡沫")
    )
    is_no_clear_finding = status == "NO_CLEAR_FINDING" and not ai.get("findings")
    quality_text = json.dumps(ai.get("quality") or {}, ensure_ascii=False).casefold()
    quality_limited = any(
        term in quality_text
        for term in ("poor", "invalid", "blur", "dark", "glare", "不足", "模糊", "过暗", "反光")
    )

    if is_polyp:
        priority = (
            "本地模型在本次影像中标出了息肉候选区域；当前状态表示复核优先级较高，"
            "不等同于恶性风险分级或病理诊断。"
            if status == "HIGH_PRIORITY_POLYP"
            else "本地模型在本次影像中标出了息肉候选区域，需由医生结合原图和检查上下文确认。"
        )
        verification = [
            "先在原图与 AI 标注图之间切换，逐一确认候选框是否覆盖真实黏膜隆起，并排除皱襞切线、残渣、泡沫、镜面反光及运动模糊造成的伪影。",
            "如存在连续视频或邻近帧，核对候选区域是否在不同视角持续存在；仅在单帧出现、随冲洗或视角改变消失的区域应优先考虑干扰。",
            "结合白光观察；具备 NBI、染色或放大图像时，再核对表面结构、血管模式、边界及是否存在凹陷、溃疡或接触性出血等需重点关注的表现。",
        ]
        documentation = [
            "记录病灶所在肠段、距解剖标志的位置、数量和观察到的形态；可评估时按本单位规范记录 Paris 形态分类。",
            "尺寸只能在有可靠标尺、器械参照或医生现场估测时填写；AI 候选框像素范围不能直接换算为毫米。",
            "记录肠道准备质量、视野遮挡、是否完成充分冲洗吸引、进镜范围及退镜观察完整性，便于判断漏检风险。",
        ]
        next_steps = [
            "若医生确认息肉样病变，应综合部位、大小、形态、表面/血管特征、患者合并症及抗栓用药情况，评估活检、内镜切除或进一步专科评估的适宜性。",
            "若存在边界不规则、明显凹陷或溃疡、异常血管、质地僵硬或抬举征异常等可疑表现，应由内镜专科医生进一步分层评估；软件不据此自动决定手术方式。",
            "如完成活检或切除，最终性质及后续复查间隔应以病理结果、切除完整性、病灶数量与质量控制记录为依据。",
            "若复核后排除该候选区域，建议记录排除依据（皱襞、残渣、反光、正常结构或其他原因），用于后续模型复核与质量改进。",
        ]
        missing_defaults = [
            "病灶准确部位、数量、可靠尺寸参照和形态描述",
            "邻近帧或完整退镜视频，以及白光/NBI等补充影像",
            "肠道准备质量、进镜范围和退镜观察完整性",
            "病理结果、既往息肉史、家族史及影响处置的用药/合并症",
        ]
    elif is_residue:
        priority = (
            "本地模型主要提示残渣、泡沫或遮挡相关候选区域；该结果用于提示检查质量复核，"
            "不代表已经发现病灶。"
        )
        verification = [
            "核对遮挡是否覆盖关键黏膜区域，并区分残渣、泡沫、液体反光与真实隆起。",
            "回看冲洗、吸引前后的连续画面，确认遮挡去除后黏膜是否得到再次完整观察。",
            "结合完整视频判断盲区、快速扫过区和视野不稳定区，避免仅凭单张关键帧评价检查完整性。",
        ]
        documentation = [
            "按本单位采用的肠道准备评分记录各肠段清洁度，并注明无法充分观察的肠段。",
            "记录冲洗吸引后的视野改善情况、进镜范围和退镜观察完整性。",
        ]
        next_steps = [
            "若清洁度影响病灶排查，应由医生结合检查目的和实际观察范围决定是否需要补充观察或重新安排检查。",
            "清洁度提示不能替代病灶判断；在可疑区域清洁后仍应重新观察并单独记录。",
        ]
        missing_defaults = [
            "分肠段肠道准备评分与冲洗吸引后的复查画面",
            "进镜范围、退镜时长和无法充分观察的部位",
        ]
    elif is_no_clear_finding:
        priority = (
            "本地模型在已分析画面中未记录明确候选区域；该结果不能排除视野外、遮挡处、"
            "快速扫过区域或模型能力范围之外的病变。"
        )
        verification = [
            "确认检查覆盖范围、退镜观察完整性及图像质量，重点回看盲区、转弯处和清洁度不足区域。",
            "结合完整视频和医生现场观察核对是否存在模型未覆盖的平坦病变、炎症、出血或其他黏膜异常。",
        ]
        documentation = [
            "记录肠道准备质量、进镜范围、退镜观察情况及任何限制本次判断的因素。",
            "报告结论应写明医生实际观察结果，不能直接以“AI 未检出”替代“未见异常”。",
        ]
        next_steps = [
            "后续安排应根据检查指征、症状、既往史、家族史和本次检查质量由医生综合决定。",
            "若临床风险与影像结果不一致，应优先补充检查资料或进行针对性复核，而非仅依赖模型阴性结果。",
        ]
        missing_defaults = [
            "完整检查范围与质量记录",
            "检查指征、症状、既往史和家族史",
        ]
    else:
        priority = "当前本地证据不足以形成明确的病灶类型提示，建议先完成资料质量与来源核对。"
        verification = [
            "确认导入资料类型、图像方向和检查部位正确，并核对原图是否清晰、完整且属于当前病例。",
            "结合连续画面或报告所见复核局部异常，避免根据单张低质量图像作出扩大解释。",
        ]
        documentation = [
            "记录可确认的检查部位、图像质量、观察范围和资料限制；无法获得的字段保持“未提供”。",
        ]
        next_steps = [
            "补充原始报告、完整视频或更清晰影像后重新分析，并由医生依据完整资料形成最终复核意见。",
        ]
        missing_defaults = [
            "可核对的检查部位、完整影像或报告所见",
            "医生现场观察与检查质量记录",
        ]

    if quality_limited:
        verification.insert(
            0,
            "当前证据包含图像质量受限提示，应先核对清晰度、曝光、反光和遮挡；质量不足的画面不用于确认病灶。",
        )

    missing = []
    if not (_text(ocr.get("findings")) or _text(ocr.get("diagnostic_opinion"))):
        missing.append("内镜操作医生的检查所见或初步印象")
    if not review.get("lesions"):
        missing.extend(missing_defaults)
    else:
        lesion_values = " ".join(
            _text(value)
            for lesion in review.get("lesions") or []
            if isinstance(lesion, Mapping)
            for value in lesion.values()
        )
        if not any(character.isdigit() for character in lesion_values):
            missing.append("经可靠参照获得的病灶尺寸记录")

    return {
        "summary": priority,
        "verification": verification,
        "documentation": documentation,
        "next_steps": next_steps,
        "missing_information": list(dict.fromkeys(missing)),
        "notice": DISCLAIMER,
    }


def _normalize_signature(
    doctor_review: Mapping[str, Any], signature_info: Mapping[str, Any]
) -> dict[str, Any]:
    nested = _as_mapping(doctor_review.get("signature"))
    source = {**nested, **dict(signature_info)}
    doctor_name = _text(
        _first(source, "doctor_name", "reviewer", "signer", "医生姓名", "复核医生")
        or _first(doctor_review, "reviewer", "doctor_name", "复核医生")
    )
    signed_at = _text(_first(source, "signed_at", "signature_time", "签署时间"))
    requested = _truthy(_first(source, "signed", "is_signed", "signature_status", "签署状态"))
    signed = bool(requested and doctor_name and signed_at)
    # This desktop package has no hospital identity-service integration or
    # verifiable signature evidence. Never upgrade caller-supplied flags to an
    # electronic-signature claim until such an integration is implemented.
    identity_verified = False
    confirmation_status = (
        "医院身份服务电子签署"
        if identity_verified
        else "本地医生复核确认"
        if signed
        else "未完成本地医生复核确认"
    )
    confirmation_limitation = _text(
        _first(source, "confirmation_limitation", "local_confirmation_limitation")
    )
    if signed and not identity_verified and not confirmation_limitation:
        confirmation_limitation = "本系统未接入医院身份服务；本地医生复核确认不构成正式电子签名。"
    return {
        "signed": signed,
        "identity_service_verified": identity_verified,
        "confirmation_type": (
            "hospital_identity_service_electronic_signature"
            if identity_verified
            else "local_doctor_review_confirmation"
        ),
        "doctor_name": doctor_name,
        "doctor_id": _text(_first(source, "doctor_id", "reviewer_id", "医生工号")),
        "department": _text(_first(source, "department", "科室")),
        "professional_title": _text(_first(source, "professional_title", "title", "职称")),
        "signed_at": signed_at,
        "signature_status": confirmation_status,
        "confirmation_limitation": confirmation_limitation,
        "incomplete_reason": (
            ""
            if signed
            else "缺少明确复核确认状态、复核医生姓名或确认时间，记录仅可作为复核草稿。"
        ),
    }


def _normalize_review(
    doctor_review: Mapping[str, Any], media_evidence: Any
) -> dict[str, Any]:
    conclusion = _text(
        _first(
            doctor_review,
            "final_conclusion",
            "doctor_conclusion",
            "review_conclusion",
            "最终复核结论",
            "复核结论",
        )
    )
    lesions = _normalize_structured_lesions(
        _first(
            doctor_review,
            "structured_lesions",
            "lesions",
            "lesion_list",
            "findings",
            "病灶列表",
        )
    )
    recommendations = _normalize_recommendations(
        _first(
            doctor_review,
            "follow_up_advice",
            "followup_advice",
            "follow_up_recommendations",
            "follow_up_plan",
            "随访建议",
            "recommendations",
            "doctor_recommendations",
            "follow_up_advice",
            "医生建议",
            "建议",
        )
    )
    doctor_result = _text(_first(doctor_review, "doctor_result", "review_result"))
    if doctor_result not in _DOCTOR_RESULT_LABELS:
        doctor_result = "not_documented"
    quality, quality_source = _quality_text(doctor_review, media_evidence)
    return {
        "final_conclusion": conclusion or "未填写医生复核结论",
        "doctor_result": doctor_result,
        "doctor_result_label": _DOCTOR_RESULT_LABELS[doctor_result],
        "lesions": lesions,
        "image_quality": quality,
        "image_quality_source": quality_source,
        "recommendations": recommendations,
        "review_basis": _normalize_review_text(
            doctor_review,
            "review_basis",
            "review_evidence",
            "basis",
            "复核依据",
        ),
        "disposition_record": _normalize_review_text(
            doctor_review,
            "disposition_record",
            "management_record",
            "handling_record",
            "treatment_record",
            "处置记录",
            "处理记录",
        ),
        "follow_up_advice": recommendations,
        "review_note": _text(
            _first(doctor_review, "review_note", "doctor_note", "复核备注", "医生备注")
        ),
        "external_ai_assistance": _normalize_external_ai_assistance(
            doctor_review.get("external_ai_assistance")
        ),
    }


def _require_signed_report_completeness(
    review: Mapping[str, Any],
    media: list[Mapping[str, Any]],
) -> None:
    """Keep signed report generation fail-closed outside the HTTP adapter too."""

    doctor_result = _text(review.get("doctor_result"))
    if doctor_result not in {"true_polyp", "false_positive", "no_abnormality", "uncertain"}:
        raise ValueError("已签署报告必须明确医生复核分类。")
    if not review.get("recommendations") and not _text(review.get("disposition_record")):
        raise ValueError("已签署报告必须记录至少一条医生建议或处置意见。")

    lesions = review.get("lesions")
    if doctor_result in {"true_polyp", "uncertain"} and not lesions:
        raise ValueError("确认或不确定息肉的已签署报告必须记录结构化病灶。")
    if lesions:
        missing: list[str] = []
        for index, lesion in enumerate(lesions, 1):
            if not _text(lesion.get("doctor_assessment")):
                missing.append(f"病灶{index}医生判断")
        if missing:
            raise ValueError("已签署报告必须填写：" + "、".join(missing))

    bound_media = [
        item for item in media
        if len(_text(item.get("source_sha256"))) == 64
        and all(character in "0123456789abcdef" for character in _text(item.get("source_sha256")).casefold())
    ]
    if not bound_media:
        raise ValueError("已签署报告必须包含绑定到原始图像、报告或视频的 SHA-256 记录。")


def _next_revision(output_dir: Path, exam_number: str) -> int:
    prefix = f"临床复核报告_{_safe_filename(exam_number)}_v"
    revisions: list[int] = []
    for path in output_dir.glob(f"{prefix}*.json"):
        match = re.fullmatch(rf"{re.escape(prefix)}(\d+)\.json", path.name)
        if match:
            revisions.append(int(match.group(1)))
    return max(revisions, default=0) + 1


def _format_value(value: Any) -> str:
    if value in (None, ""):
        return "未提供"
    if isinstance(value, float):
        return f"{value:.4f}"
    if isinstance(value, (dict, list)):
        return _canonical_json(value)
    return _text(value)


def _reported_value(value: Any) -> str:
    """Render a documented absence explicitly instead of inventing clinical content."""
    return _text(value) or "未填写"


def _render_review_sections_html(review: Mapping[str, Any]) -> str:
    legacy_note = _text(review.get("review_note"))
    legacy_html = (
        f"<h2>复核备注（旧版未拆分字段）</h2><p>{_escape(legacy_note)}</p>"
        if legacy_note
        else ""
    )
    return f"""
  <h2>复核依据</h2>
  <p>{_escape(_reported_value(review.get('review_basis')))}</p>
  <h2>处置记录</h2>
  <p>{_escape(_reported_value(review.get('disposition_record')))}</p>
  {legacy_html}
"""


def _render_review_sections_txt(review: Mapping[str, Any]) -> list[str]:
    lines = [
        "",
        "【复核依据】",
        _reported_value(review.get("review_basis")),
        "",
        "【处置记录】",
        _reported_value(review.get("disposition_record")),
    ]
    if _text(review.get("review_note")):
        lines.extend(["", "【复核备注（旧版未拆分字段）】", _text(review["review_note"])])
    return lines


def _reconstruction_provenance_html(value: Mapping[str, Any]) -> str:
    if not value:
        return ""
    calibration = "已使用匹配设备档案" if value["calibration_used"] else "未标定设备，仅相对空间"
    quality = "可生成相对地图候选" if value["quality_state"] == "relative_map_candidate" else "仅相对地图"
    return f"""
<section class="section reconstruction-provenance">
  <h2>连续视频空间重建记录</h2>
  <p class="quality-source">表示类型：相对稀疏点云，不是患者三维网格。</p>
  <table><tbody>
    <tr><th>来源视频 SHA-256</th><td>{_escape(value['source_video_sha256'])}</td></tr>
    <tr><th>来源帧时间窗口</th><td>{_escape(value['source_window_start_ms'])} ms 至 {_escape(value['source_window_end_ms'])} ms</td></tr>
    <tr><th>已用帧 / 接受匹配对</th><td>{_escape(value['frame_count_used'])} / {_escape(value['accepted_pairs'])}</td></tr>
    <tr><th>设备标定</th><td>{_escape(calibration)}</td></tr>
    <tr><th>质量门</th><td>{_escape(quality)}，评分 {_escape(value['quality_score'])}/100；有效帧 {_escape(value['valid_frames'])}/{_escape(value['checked_frames'])}</td></tr>
    <tr><th>尺度与网格</th><td>无毫米尺度；未生成网格。</td></tr>
    <tr><th>可用范围</th><td>{_escape(value['localization_scope'])}</td></tr>
  </tbody></table>
</section>"""


def _reconstruction_provenance_txt(value: Mapping[str, Any]) -> list[str]:
    if not value:
        return []
    calibration = "已使用匹配设备档案" if value["calibration_used"] else "未标定设备，仅相对空间"
    quality = "可生成相对地图候选" if value["quality_state"] == "relative_map_candidate" else "仅相对地图"
    return [
        "",
        "【连续视频空间重建记录】",
        "表示类型：相对稀疏点云，不是患者三维网格。",
        f"来源视频 SHA-256：{value['source_video_sha256']}",
        f"来源帧时间窗口：{value['source_window_start_ms']} ms 至 {value['source_window_end_ms']} ms",
        f"已用帧 / 接受匹配对：{value['frame_count_used']} / {value['accepted_pairs']}",
        f"设备标定：{calibration}",
        f"质量门：{quality}，评分 {value['quality_score']}/100；有效帧 {value['valid_frames']}/{value['checked_frames']}",
        "尺度与网格：无毫米尺度；未生成网格。",
        f"可用范围：{value['localization_scope']}",
    ]


def _render_html(document: Mapping[str, Any]) -> str:
    exam = document["exam"]
    review = document["clinical_review"]
    signature = document["signature"]
    ocr = document["ocr_structured_fields"]
    technical = document["technical_appendix"]
    is_signed = bool(signature["signed"])
    title = "消化内镜医生复核记录" if is_signed else "AI 辅助复核草稿"
    status_badge = signature["signature_status"] if is_signed else "未完成本地复核确认 · 草稿"
    document_class = "confirmed" if is_signed else "draft"

    lesion_rows = []
    for index, lesion in enumerate(review["lesions"], 1):
        lesion_rows.append(
            "<tr>"
            f"<td>{index}</td>"
            f"<td>{_escape(lesion['location'])}</td>"
            f"<td>{_escape(lesion['description'])}</td>"
            f"<td>{_escape(lesion['size'])}</td>"
            f"<td>{_escape(lesion['doctor_assessment'])}</td>"
            f"<td>{_escape(lesion['handling'])}</td>"
            "</tr>"
        )
    if not lesion_rows:
        lesion_rows.append("<tr><td colspan='6'>医生尚未填写病灶记录。</td></tr>")

    recommendation_items = "".join(
        f"<li>{_escape(item)}</li>" for item in review["recommendations"]
    )
    recommendation_section = (
        f"<h2>医生建议</h2><ul>{recommendation_items}</ul>"
        if recommendation_items
        else (
            "<h2>医生建议</h2><p>尚未录入，当前记录为复核草稿。</p>"
            if not is_signed
            else ""
        )
    )

    ocr_rows = []
    ocr_labels = (
        ("patient_name_masked", "患者姓名（OCR，已脱敏）"),
        ("age", "年龄（OCR）"),
        ("examination_item", "检查项目（OCR）"),
        ("findings", "检查所见（OCR来源文字）"),
        ("diagnostic_opinion", "诊断意见（OCR来源文字）"),
        ("original_advice", "原始建议（OCR来源文字）"),
        ("pathology_result", "病理结果（OCR来源文字）"),
        ("hp_result", "HP结果（OCR来源文字）"),
    )
    for key, label in ocr_labels:
        if ocr.get(key):
            ocr_rows.append(
                f"<tr><th>{_escape(label)}</th><td>{_escape(ocr[key])}</td></tr>"
            )
    if not ocr_rows:
        ocr_rows.append("<tr><td>未提供可展示的 OCR 结构化字段。</td></tr>")

    ai = technical["ai_evidence"]
    if is_signed and ai.get("source_type") == "video_keyframe_reviews":
        ai_source_label = "视频关键帧医生复核"
    elif is_signed:
        ai_source_label = "本地三模型 AI 辅助分析"
    else:
        ai_source_label = ai.get("source_label") or "本地结构化证据"
    fusion = ai.get("fusion_summary") or {}
    reconstruction = ai.get("reconstruction_provenance") or {}
    finding_rows = []
    # Signed reports deliberately retain only a minimal AI traceability summary.
    # The renderer must therefore tolerate the omitted draft-only finding list.
    for index, finding in enumerate(ai.get("findings", []), 1):
        finding_rows.append(
            "<tr>"
            f"<td>{index}</td>"
            f"<td>{_escape(finding['candidate_label'])}</td>"
            f"<td>{_escape(_format_value(finding['model_trigger_score']))}</td>"
            f"<td>{_escape(_format_value(finding['box']))}</td>"
            f"<td>{_escape(_format_value(finding['evidence_models']))}</td>"
            "</tr>"
        )
    if not finding_rows:
        finding_rows.append("<tr><td colspan='5'>未记录 AI 候选区域。</td></tr>")
    video_keyframe_rows = "".join(
        "<tr>"
        f"<td>{_escape(item.get('frame_index'))}</td>"
        f"<td>{_escape('{:.2f} 秒'.format(int(item.get('timestamp_ms') or 0) / 1000))}</td>"
        f"<td>{_escape(item.get('label') or '未标注')}</td>"
        f"<td>{_escape(item.get('decision') or '未记录')}</td>"
        "</tr>"
        for item in ai.get("video_keyframes") or []
    )
    video_keyframe_section = (
        "<h3>视频关键帧复核记录</h3><table><thead><tr><th>帧号</th><th>时间点</th><th>标签</th><th>复核判断</th></tr></thead>"
        f"<tbody>{video_keyframe_rows}</tbody></table>"
        if video_keyframe_rows
        else ""
    )

    cloud_ai_blocks = []
    for item in review.get("external_ai_assistance") or []:
        state_label = "已纳入待医生确认的复核草稿" if item["review_state"] == "doctor_quoted" else "仅供医生参考，尚未采用"
        display = item.get("display") or {}
        recommendations = "".join(
            f"<li>{_escape(text)}</li>" for text in display.get("recommendations") or []
        )
        gaps = "".join(
            f"<li>{_escape(text)}</li>" for text in display.get("information_gaps") or []
        )
        rows = []
        if display.get("conclusion"):
            rows.append(f"<h3>AI 初步结论</h3><p>{_escape(display['conclusion'])}</p>")
        if display.get("evidence"):
            rows.append(f"<h3>复核依据</h3><p>{_escape(display['evidence'])}</p>")
        if recommendations:
            rows.append(f"<h3>建议医生复核事项</h3><ul>{recommendations}</ul>")
        if gaps:
            rows.append(f"<h3>仍需补充的信息</h3><ul>{gaps}</ul>")
        if display.get("follow_up"):
            rows.append(f"<h3>随访与后续复核提示</h3><p>{_escape(display['follow_up'])}</p>")
        cloud_ai_blocks.append(
            "<article class='ai-assistance'>"
            f"<div class='quality-source'>智能辅助整理状态：{state_label}</div>"
            f"{''.join(rows) if rows else '<p>本次智能服务未形成可展示的病例专属建议。</p>'}"
            "</article>"
        )
    cloud_ai_section = (
        "<section class='section ai-highlight'><h2>智能辅助整合意见</h2>"
        "<p class='quality-source'>根据脱敏后的本地证据整理，仅展示医学可读摘要；完整来源与校验记录保留在本机审计数据中。</p>"
        f"{''.join(cloud_ai_blocks)}<p class='quality-source'>{_escape(DISCLAIMER)}</p></section>"
        if cloud_ai_blocks else
        "<section class='section ai-highlight'><h2>智能辅助整合意见</h2>"
        "<p>本报告已根据本地模型、OCR/视频状态及结构化规则完成病例专属整理；"
        "具体核对步骤、检查记录要求和后续处置讨论路径见下方“病例专属医生复核清单”。</p>"
        "<p class='quality-source'>当前未引用外部智能服务文字，不影响本地证据与复核清单的完整展示。</p></section>"
    )
    local_guidance = technical.get("local_review_guidance") or {}
    guidance_groups = []
    for key, label in (
        ("verification", "影像真实性与病灶核对"),
        ("documentation", "建议补全的检查记录"),
        ("next_steps", "后续处置讨论路径"),
        ("missing_information", "当前信息缺口"),
    ):
        items = "".join(f"<li>{_escape(text)}</li>" for text in local_guidance.get(key) or [])
        if items:
            guidance_groups.append(f"<h3>{_escape(label)}</h3><ul>{items}</ul>")
    local_guidance_section = (
        "<section class='section guidance-section'><h2>病例专属医生复核清单</h2>"
        f"<div class='guidance-summary'>{_escape(local_guidance.get('summary'))}</div>"
        f"{''.join(guidance_groups)}"
        "<p class='quality-source'>以上路径根据当前本地证据类型与模型状态生成；未提供的尺寸、病理、部位及处置结论不会由系统推测填写。</p>"
        f"<p class='quality-source'>{_escape(DISCLAIMER)}</p></section>"
        if local_guidance
        else ""
    )
    if is_signed:
        ai_summary_section = f"""
<section class="section ai-highlight">
  <h2>{_escape(ai_source_label)}（证据追溯）</h2>
  <table><tbody>
    <tr><th>AI 原始状态码</th><td>{_escape(ai.get('status_code') or '未提供')}</td></tr>
    <tr><th>证据输入 SHA-256</th><td>{_escape(ai.get('source_evidence_hash') or '未提供')}</td></tr>
    <tr><th>空间追溯记录</th><td>{_escape('已关联' if reconstruction else '未关联')}</td></tr>
  </tbody></table>
  {video_keyframe_section}
  <p class="quality-source">仅用于追溯医生复核时参考的本地 AI 证据，不替代医生复核结论。</p>
</section>"""
    else:
        ai_summary_section = f"""
<section class="section ai-highlight">
  <h2>{_escape(ai_source_label)}</h2>
  <table><tbody>
    <tr><th>证据来源</th><td>{_escape(ai_source_label)}</td></tr>
    <tr><th>融合状态码</th><td>{_escape(ai.get('status_code') or '未提供')}</td></tr>
    <tr><th>模型触发分数</th><td>{_escape(_format_value(ai.get('model_trigger_score')))}</td></tr>
    <tr><th>候选区域数量</th><td>{_escape(ai.get('finding_count', len(ai.get('findings') or [])))}</td></tr>
    <tr><th>证据输入 SHA-256</th><td>{_escape(ai.get('source_evidence_hash') or '未提供')}</td></tr>
  </tbody></table>
  {video_keyframe_section}
  <p class="quality-source">模型结果用于定位和排序复核重点，不直接形成确诊或处置决定。</p>
</section>"""

    watermark = "<div class='watermark'>复核草稿</div>" if not is_signed else ""
    draft_notice = (
        ""
        if is_signed
        else "<div class='draft-notice'>本记录尚未完成本地医生复核确认，不得作为归档复核记录使用。</div>"
    )
    conclusion = _escape(review["final_conclusion"])
    technical_json = _escape(
        json.dumps(
            {
                "AI原始状态码": ai.get("status_code", ""),
                "模型触发分数": ai.get("model_trigger_score"),
                "模型指纹": ai.get("model_fingerprint", {}),
                "推理阈值": ai.get("thresholds", {}),
                "AI证据输入哈希": ai.get("source_evidence_hash", ""),
                "本地多源融合摘要": fusion,
                "连续视频空间重建记录": reconstruction,
                "已排除的AI临床输出字段": ai.get("omitted_ai_clinical_fields", []),
                "媒体证据": technical["media_evidence"],
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )
    technical_section = ""
    if not is_signed:
        technical_section = f"""
<details class=\"section\">
  <summary>技术附录（AI原始状态、模型指纹、阈值与媒体证据）</summary>
  <p>本附录仅记录可追溯的辅助证据，不自动形成确诊、处方、治疗或手术结论。</p>
  <table><thead><tr><th>序号</th><th>AI候选标签</th><th>模型触发分数</th><th>候选框</th><th>证据模型</th></tr></thead><tbody>{''.join(finding_rows)}</tbody></table>
  <pre>{technical_json}</pre>
</details>"""
    visual_rows = []
    for media in technical.get("media_evidence") or []:
        for asset in media.get("visual_assets") or []:
            visual_rows.append(
                "<figure><img src=\""
                f"{_escape(asset.get('data_uri'))}\" alt=\"{_escape(asset.get('label'))}\" />"
                f"<figcaption>{_escape(asset.get('label'))} · SHA-256 { _escape(asset.get('sha256')) }</figcaption></figure>"
            )
    visual_section = (
        "<section class=\"section visual-evidence\"><h2>影像证据（原图与AI标注）</h2>"
        "<p class=\"quality-source\">影像仅来自本次已校验的本地媒体；AI标注用于复核定位，不构成独立诊断结论。</p>"
        f"<div class=\"visual-grid\">{''.join(visual_rows)}</div></section>"
        if visual_rows else ""
    )
    fusion_section = ""
    if not is_signed and fusion:
        state_labels = {
            "aligned": "来源一致",
            "mixed": "部分一致或证据不完整",
            "conflict": "存在来源冲突",
            "insufficient": "信息不足",
        }
        risk_labels = {"low": "低", "review": "待复核", "high": "高"}
        fusion_groups = []
        for key, label in (
            ("agreements", "一致证据"),
            ("conflicts", "来源冲突"),
            ("review_focus", "建议复核重点"),
            ("missing_information", "信息缺口与能力边界"),
        ):
            items = "".join(f"<li>{_escape(item)}</li>" for item in fusion.get(key, []))
            if items:
                fusion_groups.append(f"<h3>{_escape(label)}</h3><ul>{items}</ul>")
        fusion_section = f"""
<section class="section fusion-source">
  <h2>本地多源证据核对</h2>
  <p class="quality-source">状态：{_escape(state_labels.get(fusion.get('state'), '信息不足'))} · 风险提示：{_escape(risk_labels.get(fusion.get('risk_level'), '待复核'))}</p>
  {''.join(fusion_groups)}
  <p class="quality-source">{_escape(DISCLAIMER)}</p>
</section>"""
    ocr_section = f"""
<section class="section ocr-source">
  <h2>OCR 结构化来源信息</h2>
  <p class="quality-source">以下内容来自原报告 OCR/人工校对字段，不等同于本系统生成的临床结论。</p>
  <table><tbody>{''.join(ocr_rows)}</tbody></table>
</section>"""

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_escape(title)}</title>
<style>
body{{margin:0;background:#eef2f5;color:#17212b;font-family:"Microsoft YaHei","Noto Sans CJK SC",Arial,sans-serif}}
.page{{position:relative;max-width:1080px;margin:24px auto;background:#fff;border:1px solid #cbd5df;padding:32px;box-sizing:border-box}}
.watermark{{position:fixed;left:22%;top:42%;transform:rotate(-28deg);font-size:86px;font-weight:800;color:rgba(165,28,48,.10);z-index:0;pointer-events:none}}
.header,.section,.footer{{position:relative;z-index:1}}
h1{{margin:0;color:#123b5d;font-size:28px}} h2{{margin:26px 0 12px;color:#123b5d;font-size:19px;border-bottom:2px solid #dce6ee;padding-bottom:7px}}
.subtitle{{margin-top:6px;color:#52606d}} .badge{{display:inline-block;background:#e8eef3;border:1px solid #bac7d3;padding:5px 10px;font-weight:700}}
.warning{{margin:18px 0;padding:13px 16px;border:2px solid #a51c30;background:#fff4f5;color:#7b1020;font-size:17px;font-weight:800}}
.draft-notice{{margin:12px 0;padding:11px 14px;background:#fff3cd;border-left:5px solid #c28600;font-weight:700}}
.meta{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border-top:1px solid #cbd5df;border-left:1px solid #cbd5df}}
.meta div{{padding:10px;border-right:1px solid #cbd5df;border-bottom:1px solid #cbd5df;overflow-wrap:anywhere}} .meta b{{display:block;color:#52606d;font-size:13px;margin-bottom:4px}}
.conclusion{{padding:16px;border-left:6px solid #1d5f86;background:#f2f7fa;font-size:18px;line-height:1.75}}
.ai-highlight{{border-left:4px solid #22b8cf;padding-left:16px}} .ai-assistance{{margin:14px 0;padding:14px;border:1px solid #b9dfe5;background:#f4fbfc}} .ai-assistance pre{{background:#eef7f8;color:#17212b;border:1px solid #c8e5e9;line-height:1.7}}
.guidance-section{{border:1px solid #bfd6df;background:#f8fcfd;padding:0 18px 16px}} .guidance-summary{{padding:14px 16px;border-left:5px solid #158a9a;background:#eaf7f9;font-size:16px;font-weight:700;line-height:1.7}} .guidance-section h3{{margin:20px 0 8px;color:#174a63;font-size:16px}}
table{{width:100%;border-collapse:collapse;table-layout:fixed}} th,td{{border:1px solid #cbd5df;padding:9px;text-align:left;vertical-align:top;overflow-wrap:anywhere}} th{{background:#edf3f7;color:#29465b}}
li{{margin:8px 0;line-height:1.6}} .quality-source{{font-size:13px;color:#52606d}}
.visual-grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}} figure{{margin:0;border:1px solid #cbd5df;padding:8px}} figure img{{display:block;width:100%;height:auto;background:#111}} figcaption{{margin-top:7px;font-size:12px;color:#52606d;overflow-wrap:anywhere}}
details{{margin-top:28px;border:1px solid #b9c7d3;background:#f8fafb;padding:14px}} summary{{cursor:pointer;font-weight:800;color:#123b5d}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#17212b;color:#f4f7f9;padding:14px;font-size:12px}}
.signature{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}} .signature div{{border-bottom:1px solid #8997a5;padding:10px 4px;min-height:28px}}
.footer{{margin-top:28px;padding-top:12px;border-top:1px solid #cbd5df;color:#52606d;font-size:12px;overflow-wrap:anywhere}}
@media(max-width:760px){{.page{{margin:0;padding:18px}}.meta,.signature,.visual-grid{{grid-template-columns:1fr}}table{{font-size:12px}}}}
@media print{{body{{background:#fff}}.page{{border:0;margin:0;max-width:none}}details{{break-before:page}}}}
</style>
</head>
<body class="{document_class}">
<main class="page">
{watermark}
<header class="header">
  <h1>{_escape(title)}</h1>
  <div class="subtitle">消化内镜 AI 辅助医生复核报告 · 检查级医生复核文档 · <span class="badge">{_escape(status_badge)}</span> · 修订版 {_escape(document['revision'])}</div>
  <div class="warning">{_escape(DISCLAIMER)}</div>
  {draft_notice}
  <div class="meta">
    <div><b>患者脱敏ID</b>{_escape(exam['patient_masked_id'])}</div>
    <div><b>检查号</b>{_escape(exam['exam_number'])}</div>
    <div><b>检查类型</b>{_escape(exam['exam_type'])}</div>
    <div><b>检查日期</b>{_escape(exam['exam_date'])}</div>
  </div>
</header>
<section class="section">
  <h2>医生最终复核结论</h2>
  <div class="conclusion">{conclusion}</div>
  <h2>医生复核分类</h2>
  <p>{_escape(review['doctor_result_label'])}</p>
  <h2>病灶列表（医生复核）</h2>
  <table><thead><tr><th>序号</th><th>部位</th><th>描述</th><th>大小</th><th>医生判断</th><th>处理记录</th></tr></thead><tbody>{''.join(lesion_rows)}</tbody></table>
  <h2>图像质量</h2>
  <p>{_escape(review['image_quality'])}</p><div class="quality-source">来源：{_escape(review['image_quality_source'])}</div>
  {recommendation_section}
  {_render_review_sections_html(review)}
  <h2>复核确认状态</h2>
  <div class="signature">
    <div><b>状态：</b>{_escape(signature['signature_status'])}</div>
    <div><b>复核医生：</b>{_escape(signature['doctor_name'] or '未填写')}</div>
    <div><b>确认时间：</b>{_escape(signature['signed_at'] or '未填写')}</div>
  </div>
  <p>{_escape(signature['incomplete_reason'])}</p>
  <p class="quality-source">{_escape(signature['confirmation_limitation'])}</p>
</section>
{cloud_ai_section}
{local_guidance_section}
{visual_section}
{_reconstruction_provenance_html(reconstruction)}
{ocr_section}
{fusion_section}
{technical_section}
{ai_summary_section}
<footer class="footer">
  <div>内容哈希（SHA-256）：{_escape(document['content_hash'])}</div>
  <div>生成时间：{_escape(document['generated_at'])} · 修订版：{_escape(document['revision'])}</div>
  <div>{_escape(DISCLAIMER)}</div>
</footer>
</main>
</body>
</html>
"""


def _render_txt(document: Mapping[str, Any]) -> str:
    exam = document["exam"]
    review = document["clinical_review"]
    signature = document["signature"]
    technical = document["technical_appendix"]
    reconstruction = technical["ai_evidence"].get("reconstruction_provenance") or {}
    title = "消化内镜医生复核记录" if signature["signed"] else "AI 辅助复核草稿"
    lines = [
        title,
        "消化内镜 AI 辅助医生复核报告",
        "=" * 36,
        DISCLAIMER,
    ]
    if not signature["signed"]:
        lines.append("本记录尚未完成本地医生复核确认，不得作为归档复核记录使用。")
    lines.extend(
        [
            "",
            f"患者脱敏ID：{exam['patient_masked_id']}",
            f"检查号：{exam['exam_number']}",
            f"检查类型：{exam['exam_type']}",
            f"检查日期：{exam['exam_date']}",
            "",
            "【医生最终复核结论】",
            review["final_conclusion"],
            "",
            "【医生复核分类】",
            review["doctor_result_label"],
            "",
            "【病灶列表（医生复核）】",
        ]
    )
    if review["lesions"]:
        for index, lesion in enumerate(review["lesions"], 1):
            lines.append(
                f"{index}. 部位：{lesion['location']}；描述：{lesion['description']}；"
                f"大小：{lesion['size']}；医生判断：{lesion['doctor_assessment']}；"
                f"处理记录：{lesion['handling']}"
            )
    else:
        lines.append("医生尚未填写病灶记录。")
    lines.extend(
        [
            "",
            "【图像质量】",
            f"{review['image_quality']}（来源：{review['image_quality_source']}）",
            "",
        ]
    )
    if review["recommendations"]:
        lines.extend(["", "【医生建议】", *[f"- {item}" for item in review["recommendations"]]])
    elif not signature["signed"]:
        lines.extend(["", "【医生建议】", "尚未录入，当前记录为复核草稿。"])
    lines.extend(_render_review_sections_txt(review))
    ai = technical["ai_evidence"]
    if signature["signed"] and ai.get("source_type") == "video_keyframe_reviews":
        text_ai_source_label = "视频关键帧医生复核"
    elif signature["signed"]:
        text_ai_source_label = "本地三模型 AI 辅助分析"
    else:
        text_ai_source_label = ai.get("source_label") or "本地结构化证据"
    lines.extend(
        [
            "",
            f"【{text_ai_source_label}】",
            f"证据来源：{text_ai_source_label}",
            f"融合状态码：{ai.get('status_code') or '未提供'}",
            f"模型触发分数：{_format_value(ai.get('model_trigger_score'))}",
            f"候选区域数量：{ai.get('finding_count', len(ai.get('findings') or []))}",
            f"证据输入 SHA-256：{ai.get('source_evidence_hash') or '未提供'}",
            "模型结果用于定位和排序复核重点，不直接形成确诊或处置决定。",
        ]
    )
    for item in ai.get("video_keyframes") or []:
        lines.append(
            "视频关键帧："
            f"帧 {item.get('frame_index', 0)}，"
            f"时间 {int(item.get('timestamp_ms') or 0) / 1000:.2f} 秒，"
            f"标签 {item.get('label') or '未标注'}，"
            f"复核判断 {item.get('decision') or '未记录'}"
        )
    lines.extend(["", "【智能辅助整合意见】"])
    if review.get("external_ai_assistance"):
        for item in review["external_ai_assistance"]:
            state_label = "已纳入待医生确认的复核草稿" if item["review_state"] == "doctor_quoted" else "仅供医生参考，尚未采用"
            display = item.get("display") or {}
            lines.append(f"智能辅助整理状态：{state_label}")
            if display.get("conclusion"):
                lines.append(f"AI 初步结论：{display['conclusion']}")
            if display.get("evidence"):
                lines.append(f"复核依据：{display['evidence']}")
            lines.extend(f"- 建议医生复核：{text}" for text in display.get("recommendations") or [])
            lines.extend(f"- 仍需补充：{text}" for text in display.get("information_gaps") or [])
            if display.get("follow_up"):
                lines.append(f"随访与后续复核提示：{display['follow_up']}")
    else:
        lines.append("本版未关联可展示的病例专属 AI 建议；报告仍包含当前本地结构化分析结果。")
    local_guidance = technical.get("local_review_guidance") or {}
    if local_guidance:
        lines.extend(
            [
                "",
                "【病例专属医生复核清单】",
                _text(local_guidance.get("summary")),
            ]
        )
        for key, label in (
            ("verification", "影像真实性与病灶核对"),
            ("documentation", "建议补全的检查记录"),
            ("next_steps", "后续处置讨论路径"),
            ("missing_information", "当前信息缺口"),
        ):
            items = local_guidance.get(key) or []
            if items:
                lines.extend(["", f"【{label}】", *[f"- {text}" for text in items]])
        lines.append("未提供的尺寸、病理、部位及处置结论不会由系统推测填写。")
    lines.append(DISCLAIMER)
    lines.extend(
        [
            "",
            "【复核确认状态】",
            f"状态：{signature['signature_status']}",
            f"复核医生：{signature['doctor_name'] or '未填写'}",
            f"确认时间：{signature['signed_at'] or '未填写'}",
            signature["incomplete_reason"],
            signature["confirmation_limitation"],
        ]
    )
    ocr = document["ocr_structured_fields"]
    visual_assets = [
        asset
        for media in technical.get("media_evidence") or []
        for asset in media.get("visual_assets") or []
    ]
    if visual_assets:
        lines.extend(["", "【影像证据（原图与AI标注）】"])
        lines.extend(
            f"- {asset.get('label') or '影像证据'}：{asset.get('file_name') or '内嵌影像'}；SHA-256：{asset.get('sha256') or '未提供'}"
            for asset in visual_assets
        )
    lines.extend(_reconstruction_provenance_txt(reconstruction))
    if not signature["signed"]:
        lines.extend(
            [
                "",
                "【OCR结构化来源信息】",
                "以下内容来自原报告 OCR/人工校对字段，不等同于本系统生成的临床结论。",
            ]
        )
        for key, label in (
            ("patient_name_masked", "患者姓名（已脱敏）"),
            ("age", "年龄"),
            ("examination_item", "检查项目"),
            ("findings", "检查所见"),
            ("diagnostic_opinion", "诊断意见"),
            ("original_advice", "原始建议"),
            ("pathology_result", "病理结果"),
            ("hp_result", "HP结果"),
        ):
            if ocr.get(key):
                lines.append(f"{label}：{ocr[key]}")
    if signature["signed"]:
        lines.extend(
            [
                "",
                "内部追溯数据：已写入同版 JSON 记录，不在正式文本报告中展示。",
                f"内容哈希（SHA-256）：{document['content_hash']}",
                f"修订版：{document['revision']}",
                f"生成时间：{document['generated_at']}",
                DISCLAIMER,
            ]
        )
    else:
        ai = technical["ai_evidence"]
        fusion = ai.get("fusion_summary") or {}
        if fusion:
            state_labels = {
                "aligned": "来源一致",
                "mixed": "部分一致或证据不完整",
                "conflict": "存在来源冲突",
                "insufficient": "信息不足",
            }
            risk_labels = {"low": "低", "review": "待复核", "high": "高"}
            lines.extend(
                [
                    "",
                    "【本地多源证据核对】",
                    f"状态：{state_labels.get(fusion.get('state'), '信息不足')}",
                    f"风险提示：{risk_labels.get(fusion.get('risk_level'), '待复核')}",
                ]
            )
            for key, label in (
                ("agreements", "一致证据"),
                ("conflicts", "来源冲突"),
                ("review_focus", "建议复核重点"),
                ("missing_information", "信息缺口与能力边界"),
            ):
                if fusion.get(key):
                    lines.append(f"{label}：")
                    lines.extend(f"- {item}" for item in fusion[key])
        lines.extend(
            [
                "",
                "【技术附录】",
                "本附录仅记录可追溯的辅助证据，不自动形成确诊、处方、治疗或手术结论。",
                f"AI原始状态码：{ai['status_code']}",
                f"模型触发分数：{_format_value(ai['model_trigger_score'])}",
                f"模型指纹：{_format_value(ai['model_fingerprint'])}",
                f"推理阈值：{_format_value(ai['thresholds'])}",
                f"AI证据输入哈希：{ai['source_evidence_hash']}",
                f"已排除的AI临床输出字段：{_format_value(ai['omitted_ai_clinical_fields'])}",
                "",
                f"内容哈希（SHA-256）：{document['content_hash']}",
                f"修订版：{document['revision']}",
                f"生成时间：{document['generated_at']}",
                DISCLAIMER,
            ]
        )
    return "\n".join(line for line in lines if line is not None).rstrip() + "\n"


def generate_clinical_report(
    output_dir: str | Path,
    exam_info: Mapping[str, Any],
    media_evidence: Any,
    ai_evidence: Mapping[str, Any],
    ocr_fields: Mapping[str, Any],
    doctor_review: Mapping[str, Any],
    signature_info: Mapping[str, Any] | None = None,
    *,
    revision: int | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Generate a traceable exam-level doctor-review report in HTML, JSON and TXT.

    Clinical conclusions, lesions and final recommendations are sourced only
    from ``doctor_review``. Audited AI assistance is displayed separately with
    provider, model, provenance and doctor-adoption state.
    A record is locally confirmed only when an explicit confirmation flag,
    reviewer name and confirmation time are all present. This package never
    represents that local confirmation as a hospital electronic signature.
    """

    if not isinstance(exam_info, Mapping):
        raise TypeError("exam_info 必须是字典结构")
    if not isinstance(ai_evidence, Mapping):
        raise TypeError("ai_evidence 必须是字典结构")
    if not isinstance(ocr_fields, Mapping):
        raise TypeError("ocr_fields 必须是字典结构")
    if not isinstance(doctor_review, Mapping):
        raise TypeError("doctor_review 必须是字典结构")
    if signature_info is not None and not isinstance(signature_info, Mapping):
        raise TypeError("signature_info 必须是字典结构")

    destination = Path(output_dir).expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    exam = _normalize_exam(exam_info)
    if revision is None:
        requested_revision = _first(doctor_review, "revision", "修订版")
        if _text(requested_revision):
            try:
                revision = int(requested_revision)
            except (TypeError, ValueError) as exc:
                raise ValueError("revision 必须是正整数") from exc
        else:
            revision = _next_revision(destination, exam["exam_number"])
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise ValueError("revision 必须是正整数")

    signature = _normalize_signature(doctor_review, signature_info or {})
    clinical_review = _normalize_review(doctor_review, media_evidence)
    result_code = _text(_first(doctor_review, "doctor_result", "review_result"))
    if signature["signed"] and result_code in {"true_polyp", "uncertain"}:
        lesions = clinical_review["lesions"]
        missing: list[str] = []
        if not lesions:
            missing.append("病灶记录")
        else:
            for index, lesion in enumerate(lesions, 1):
                if not lesion.get("doctor_assessment"):
                    missing.append(f"病灶{index}医生判断")
        if missing:
            raise ValueError("本地复核确认前必须填写：" + "、".join(missing))
    normalized_media = _normalize_media(media_evidence)
    if signature["signed"]:
        _require_signed_report_completeness(clinical_review, normalized_media)
    normalized_ai = _normalize_ai(ai_evidence)
    normalized_ocr = _normalize_ocr(ocr_fields)
    technical = {
        "media_evidence": normalized_media,
        "ai_evidence": normalized_ai,
        "local_review_guidance": _build_local_review_guidance(
            normalized_ai,
            clinical_review,
            normalized_ocr,
        ),
    }
    report_technical = technical
    if signature["signed"]:
        # Confirmed records retain traceability, not development diagnostics or
        # media filenames. Full runtime details remain in the controlled AI run.
        signed_ai_evidence = {
            "status_code": technical["ai_evidence"].get("status_code", ""),
            "source_evidence_hash": technical["ai_evidence"].get(
                "source_evidence_hash", ""
            ),
            "reconstruction_provenance": technical["ai_evidence"].get(
                "reconstruction_provenance", {}
            ),
        }
        if technical["ai_evidence"].get("source_type") == "video_keyframe_reviews":
            signed_ai_evidence["source_type"] = "video_keyframe_reviews"
            signed_ai_evidence["video_keyframes"] = technical["ai_evidence"].get(
                "video_keyframes", []
            )
        report_technical = {
            "media_evidence": [
                {
                    "media_id": item.get("media_id", ""),
                    "media_type": item.get("media_type", "image"),
                    "source_sha256": item.get("source_sha256", ""),
                    "visual_assets": item.get("visual_assets", []),
                }
                for item in technical["media_evidence"]
            ],
            "ai_evidence": signed_ai_evidence,
            "local_review_guidance": technical.get("local_review_guidance", {}),
        }
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "revision": revision,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "report_status": signature["signature_status"] if signature["signed"] else "复核草稿",
        "exam": exam,
        "clinical_review": clinical_review,
        # Include only the explicitly bound structured fields. Raw OCR text and
        # source images remain in the local case record and are not duplicated.
        "ocr_structured_fields": normalized_ocr,
        "ocr_source_hash": _sha256_payload(dict(ocr_fields)) if ocr_fields else "",
        "signature": signature,
        "technical_appendix": report_technical,
        "disclaimer": DISCLAIMER,
    }
    content_hash = _sha256_payload(payload)
    document = {**payload, "hash_algorithm": "SHA-256", "content_hash": content_hash}

    stem = f"临床复核报告_{_safe_filename(exam['exam_number'])}_v{revision}"
    paths = {
        "html_path": destination / f"{stem}.html",
        "json_path": destination / f"{stem}.json",
        "txt_path": destination / f"{stem}.txt",
    }
    existing = [path for path in paths.values() if path.exists()]
    if existing and not overwrite:
        raise FileExistsError(f"该修订版报告已存在，未覆盖：{existing[0]}")

    _atomic_write(paths["html_path"], _render_html(document))
    _atomic_write(
        paths["json_path"],
        json.dumps(document, ensure_ascii=False, indent=2, default=str) + "\n",
    )
    _atomic_write(paths["txt_path"], _render_txt(document))
    return {
        **{key: str(path) for key, path in paths.items()},
        "html_file_hash": _file_sha256(paths["html_path"]),
        "json_file_hash": _file_sha256(paths["json_path"]),
        "txt_file_hash": _file_sha256(paths["txt_path"]),
        "content_hash": content_hash,
        "revision": revision,
        "report_status": document["report_status"],
        "signed": signature["signed"],
    }


__all__ = ["DISCLAIMER", "SCHEMA_VERSION", "generate_clinical_report"]
