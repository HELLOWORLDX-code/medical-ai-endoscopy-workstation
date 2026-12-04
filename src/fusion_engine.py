"""Fuse image, OCR, YOLO and quality signals into one review conclusion."""

from __future__ import annotations

from typing import Any


NOTICE = "AI融合结论仅供医生复核参考，不作为独立诊断结论。"

RISK_RANK = {
    "无法分层": 0,
    "常规复核": 1,
    "清洁度复核": 1,
    "低风险": 2,
    "中风险": 3,
    "高风险": 4,
    "图文不一致，需医生复核": 4,
}

HIGH_RISK_IMAGE_LABELS = {"bleeding", "tumor_suspected", "varices"}
MEDIUM_RISK_IMAGE_LABELS = {"polyp", "ulcer", "barrett_reflux"}
LOW_RISK_IMAGE_LABELS = {"gastritis", "erosion"}
NORMAL_TEXT_SCENES = {"normal_or_mild"}
INSUFFICIENT_TEXT_SCENES = {"insufficient_text"}
TEXT_IMAGE_COMPATIBLE_LABELS = {
    "normal_or_mild": {"normal"},
    "erosive_gastritis": {"erosion", "gastritis"},
    "chronic_gastritis_pathology": {"gastritis", "erosion"},
    "atrophy_metaplasia": {"gastritis"},
    "gastric_duodenal_ulcer": {"ulcer"},
    "active_bleeding_ulcer": {"bleeding", "ulcer"},
    "polyp_resected": {"polyp"},
    "polyp_unresected": {"polyp"},
    "tumor_suspected": {"tumor_suspected"},
    "precancerous_pathology": {"tumor_suspected"},
    "barrett": {"barrett_reflux"},
    "reflux_esophagitis_severe": {"barrett_reflux"},
    "reflux_esophagitis_mild": {"barrett_reflux"},
    "varices": {"varices"},
}
POLYP_TEXT_SCENES = {"polyp_resected", "polyp_unresected"}


def _risk_rank(risk_level: str | None) -> int:
    return RISK_RANK.get(str(risk_level or ""), 1)


def _risk_from_yolo(yolo_detection: dict[str, Any]) -> tuple[str, float, list[str]]:
    findings = yolo_detection.get("findings", []) if yolo_detection.get("available") else []
    if not findings:
        return "常规复核", 0.0, []
    max_conf = max(float(item.get("confidence", 0.0)) for item in findings)
    engine = str(yolo_detection.get("engine") or "YOLO")
    polyp_findings = [
        item
        for item in findings
        if str(item.get("class_name", "")).lower() == "polyp" or "息肉" in str(item.get("label", ""))
    ]
    residue_findings = [
        item
        for item in findings
        if str(item.get("class_name", "")).lower() == "residue" or any(token in str(item.get("label", "")) for token in ("残渣", "泡沫", "遮挡"))
    ]
    evidence: list[str] = []
    if polyp_findings:
        polyp_conf = max(float(item.get("confidence", 0.0)) for item in polyp_findings)
        evidence.append(f"{engine}发现 {len(polyp_findings)} 个疑似息肉/隆起复核区域，最高可信度 {polyp_conf * 100:.1f}%")
    if residue_findings:
        residue_conf = max(float(item.get("confidence", 0.0)) for item in residue_findings)
        evidence.append(f"{engine}发现 {len(residue_findings)} 个残渣/泡沫/遮挡复核区域，最高可信度 {residue_conf * 100:.1f}%")
    if not evidence:
        evidence.append(f"{engine}发现 {len(findings)} 个待复核区域，最高可信度 {max_conf * 100:.1f}%")
    if polyp_findings and max_conf >= 0.70:
        return "中风险", max_conf, evidence
    if polyp_findings and max_conf >= 0.40:
        return "低风险", max_conf, evidence
    if residue_findings:
        return "清洁度复核", max_conf, evidence
    return "常规复核", max_conf, evidence


def _text_available(structured_text_analysis: dict[str, Any] | None) -> bool:
    if not structured_text_analysis:
        return False
    scene_id = structured_text_analysis.get("scene", {}).get("id")
    return bool(scene_id and scene_id not in INSUFFICIENT_TEXT_SCENES)


def _image_available(multiclass_result: dict[str, Any] | None) -> bool:
    return bool(multiclass_result and multiclass_result.get("available"))


def _quality_blocks_image(quality: dict[str, Any] | None, multiclass_result: dict[str, Any] | None) -> bool:
    quality = quality or {}
    material_gate = quality.get("material_gate") or {}
    if material_gate.get("image_model_allowed") is False or material_gate.get("yolo_allowed") is False:
        return True
    if quality.get("needs_crop"):
        return True
    if multiclass_result and multiclass_result.get("label_id") == "low_quality":
        return True
    return False


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _text_mentions_polyp(structured_text_analysis: dict[str, Any], text_scene_id: str | None) -> bool:
    if text_scene_id in POLYP_TEXT_SCENES:
        return True
    scene_name = str(structured_text_analysis.get("scene", {}).get("name", ""))
    text = str(structured_text_analysis.get("text", ""))
    return "息肉" in scene_name or "息肉" in text or "隆起" in text


def _source_status(
    *,
    has_text: bool,
    has_image: bool,
    yolo_detection: dict[str, Any],
    quality: dict[str, Any],
    image_blocked: bool,
) -> dict[str, Any]:
    material_gate = quality.get("material_gate") or {}
    findings = yolo_detection.get("findings", []) if yolo_detection.get("available") else []
    return {
        "report_text": "可用" if has_text else "缺失/不足",
        "image_model": "门控跳过" if image_blocked else ("可用" if has_image else "未启用/不可用"),
        "yolo": f"可用，疑似区域 {len(findings)} 个" if yolo_detection.get("available") else "未启用/不可用",
        "material_type": material_gate.get("material_type", quality.get("material_type", "未评估")),
        "analysis_route": material_gate.get("analysis_route", quality.get("analysis_route", "未评估")),
    }


def _primary_text_conclusion(structured_text_analysis: dict[str, Any]) -> dict[str, Any]:
    scene = structured_text_analysis.get("scene", {})
    advice = structured_text_analysis.get("advice_sections", {})
    evidence = list(advice.get("evidence") or [])
    if scene.get("why"):
        evidence.append("报告文字依据：" + str(scene["why"]))
    return {
        "scene_id": scene.get("id", "report_text"),
        "scene": scene.get("name", "报告文字辅助结论"),
        "risk_level": structured_text_analysis.get("risk_level", scene.get("risk_level", "常规复核")),
        "confidence": scene.get("confidence", "中"),
        "primary_basis": "报告OCR/手动文字",
        "evidence": evidence,
        "recommendations": list(structured_text_analysis.get("suggestions") or advice.get("suggestions") or []),
    }


def _primary_image_conclusion(multiclass_result: dict[str, Any], yolo_detection: dict[str, Any]) -> dict[str, Any]:
    yolo_risk, yolo_conf, yolo_evidence = _risk_from_yolo(yolo_detection)
    label_id = str(multiclass_result.get("label_id", ""))
    image_risk = str(multiclass_result.get("risk_level", "常规复核"))
    if label_id == "polyp" and _risk_rank(yolo_risk) > _risk_rank(image_risk):
        image_risk = yolo_risk
    evidence = [
        f"图像分类：{multiclass_result.get('label', '未识别')}，可信度 {float(multiclass_result.get('confidence', 0.0)) * 100:.1f}%",
    ]
    evidence.extend(yolo_evidence)
    structured_advice = multiclass_result.get("structured_advice") or {}
    advice_recommendations = list(structured_advice.get("recommendations") or [])
    if not advice_recommendations:
        advice_recommendations = [multiclass_result.get("suggestion", "建议结合医生意见复核。")]
    if structured_advice.get("evidence"):
        evidence.extend(list(structured_advice.get("evidence", []))[:2])
    return {
        "scene_id": label_id or "image_model",
        "scene": multiclass_result.get("label", "图像辅助结论"),
        "risk_level": image_risk,
        "confidence": multiclass_result.get("confidence_level", "低"),
        "primary_basis": "图像模型/YOLO",
        "evidence": evidence,
        "recommendations": advice_recommendations,
        "yolo_confidence": yolo_conf,
    }


def fuse_analysis_signals(
    *,
    structured_text_analysis: dict[str, Any] | None = None,
    multiclass_result: dict[str, Any] | None = None,
    yolo_detection: dict[str, Any] | None = None,
    quality: dict[str, Any] | None = None,
    text_assessment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a single conservative review conclusion from all available signals."""
    structured_text_analysis = structured_text_analysis or {}
    multiclass_result = multiclass_result or {}
    yolo_detection = yolo_detection or {}
    quality = quality or {}
    text_assessment = text_assessment or {}

    has_text = _text_available(structured_text_analysis)
    has_image = _image_available(multiclass_result)
    image_blocked = _quality_blocks_image(quality, multiclass_result)
    yolo_risk, yolo_conf, yolo_evidence = _risk_from_yolo(yolo_detection)

    conflicts: list[str] = []
    limitations: list[str] = []
    evidence: list[str] = []

    if image_blocked:
        limitations.append("图片质量或材料类型不足，图像模型结果只作弱参考；建议裁剪清晰内镜图或补充报告文字。")
    if multiclass_result.get("is_pilot_model"):
        labels = "、".join(multiclass_result.get("trained_labels", []))
        limitations.append(f"多病种图像分类为试验版，仅覆盖已训练标签：{labels}。未训练疾病不能据此排除。")
    if not yolo_detection.get("available") and yolo_detection.get("reason"):
        limitations.append("YOLO检测未启用：" + str(yolo_detection["reason"]))

    if has_text:
        result = _primary_text_conclusion(structured_text_analysis)
    elif has_image and not image_blocked:
        result = _primary_image_conclusion(multiclass_result, yolo_detection)
    elif yolo_evidence and not image_blocked:
        status = str(yolo_detection.get("status", ""))
        if status in {"RESIDUE_HIGH", "CLEANLINESS_REVIEW"}:
            scene = "V24清洁度/遮挡复核"
            recommendations = ["建议医生确认残渣、泡沫、遮挡是否影响观察；必要时结合完整内镜过程判断是否需要重新观察或补充图像。"]
        else:
            scene = "V24疑似息肉/隆起区域"
            recommendations = ["建议医生结合原始内镜图、大小、部位和病理需求复核。"]
        result = {
            "scene_id": "yolo_polyp",
            "scene": scene,
            "risk_level": yolo_risk,
            "confidence": "中" if yolo_conf >= 0.4 else "低",
            "primary_basis": str(yolo_detection.get("engine") or "YOLO检测"),
            "evidence": yolo_evidence,
            "recommendations": recommendations,
        }
    else:
        result = {
            "scene_id": "insufficient_material",
            "scene": "资料不足，无法可靠判断",
            "risk_level": "无法分层",
            "confidence": "低",
            "primary_basis": "资料质量控制",
            "evidence": ["未获得足够可靠的报告文字或清晰图像证据。"],
            "recommendations": ["请补充清晰内镜图片，或粘贴检查所见、诊断意见、病理/建议文字后重新分析。"],
        }

    evidence.extend(result.get("evidence", []))
    text_scene_id = structured_text_analysis.get("scene", {}).get("id")
    text_scene_name = structured_text_analysis.get("scene", {}).get("name", "")
    text_risk = structured_text_analysis.get("risk_level")
    image_label_id = str(multiclass_result.get("label_id", ""))
    image_label_name = str(multiclass_result.get("label", ""))
    image_confidence = _float(multiclass_result.get("confidence", 0.0))
    image_risk = multiclass_result.get("risk_level")
    compatible_image_labels = TEXT_IMAGE_COMPATIBLE_LABELS.get(str(text_scene_id or ""), set())

    image_high_signal = (
        image_label_id in HIGH_RISK_IMAGE_LABELS
        or (image_label_id in MEDIUM_RISK_IMAGE_LABELS and image_confidence >= 0.75)
        or yolo_conf >= 0.70
    )
    image_evidence = ""
    if has_image:
        image_evidence = f"图像模型辅助：{image_label_name or image_label_id}，可信度 {image_confidence * 100:.1f}%"
        evidence.append(image_evidence)

    text_image_direct_match = False
    if has_text and has_image and not image_blocked and compatible_image_labels:
        text_image_direct_match = image_label_id in compatible_image_labels
    if has_text and yolo_conf >= 0.40 and _text_mentions_polyp(structured_text_analysis, text_scene_id):
        text_image_direct_match = True

    if has_text and text_scene_id in NORMAL_TEXT_SCENES and image_high_signal and not image_blocked:
        conflicts.append("报告文字偏常规/未见明显异常，但图像或YOLO提示疑似病灶；不直接判重病，建议医生复核原图和报告。")
        result["risk_level"] = "图文不一致，需医生复核"
        result["primary_basis"] = "图文冲突复核"
        result["scene"] = "图文不一致，需医生复核"
        result["confidence"] = "中"
    elif has_text and yolo_conf >= 0.70 and not _text_mentions_polyp(structured_text_analysis, text_scene_id) and not image_blocked:
        conflicts.append("报告文字未提示息肉/隆起，但YOLO发现高可信疑似息肉区域；建议医生核对是否为同一病例、同一部位并复核原图。")
        if _risk_rank(str(text_risk)) <= 2:
            result["risk_level"] = "图文不一致，需医生复核"
            result["primary_basis"] = "图文冲突复核"
            result["scene"] = "图文不一致，需医生复核"
            result["confidence"] = "中"
    elif has_text and has_image and _risk_rank(str(image_risk)) >= 4 and _risk_rank(str(text_risk)) <= 2 and not image_blocked:
        conflicts.append("图像模型风险高于报告文字分层，建议医生核对是否上传了对应同一病例/同一部位图像。")
        result["risk_level"] = "图文不一致，需医生复核"
        result["primary_basis"] = "图文冲突复核"
        result["confidence"] = "中"
    elif has_text and has_image and _risk_rank(str(text_risk)) >= 4 and image_label_id == "normal" and image_confidence >= 0.70 and not image_blocked:
        conflicts.append("报告文字提示高风险场景，但图像模型倾向正常；不应用单张图像否定报告/病理文字，建议核对资料是否对应。")
    elif has_text and has_image and compatible_image_labels and not text_image_direct_match and image_confidence >= 0.75 and not image_blocked:
        conflicts.append(
            f"报告文字场景为{text_scene_name or text_scene_id}，图像模型提示{image_label_name or image_label_id}；"
            "两者疾病场景不同，建议医生核对原图、报告和病例是否匹配。"
        )

    if has_text and yolo_evidence:
        evidence.extend(yolo_evidence)
        if "息肉" in str(structured_text_analysis.get("scene", {}).get("name", "")):
            result["confidence"] = "高"
            evidence.append("报告文字与YOLO均提示息肉/隆起相关线索，结论一致性较高。")
    if text_image_direct_match and has_text and (has_image or yolo_evidence) and not conflicts:
        result["confidence"] = "高"
        evidence.append("报告文字、图像模型或YOLO线索指向一致，建议仍由医生结合原始资料确认。")

    if conflicts:
        concordance_status = "图文不一致，需医生复核"
    elif text_image_direct_match:
        concordance_status = "图文一致"
    elif has_text and (has_image or yolo_evidence):
        concordance_status = "图文证据需人工核对"
    elif has_text:
        concordance_status = "仅报告文字"
    elif has_image or yolo_evidence:
        concordance_status = "仅图像"
    else:
        concordance_status = "资料不足"

    review_priority = "常规复核"
    if result["risk_level"] in {"高风险", "图文不一致，需医生复核"}:
        review_priority = "高优先级复核"
    elif result["risk_level"] in {"中风险", "低风险"}:
        review_priority = "建议复核"
    if result["risk_level"] == "无法分层":
        review_priority = "需补充资料"

    recommendations = list(dict.fromkeys(str(item) for item in result.get("recommendations", []) if item))
    if conflicts:
        recommendations.insert(0, "先由医生核对图像、报告文字和病例是否一致，再决定进一步检查或处理。")
    if image_blocked and not has_text:
        recommendations.insert(0, "当前资料质量不足，不建议给出疾病轻重判断；请重新上传清晰内镜图或粘贴报告文字。")

    return {
        "final_scene": result["scene"],
        "risk_level": result["risk_level"],
        "review_priority": review_priority,
        "confidence": result["confidence"],
        "primary_basis": result["primary_basis"],
        "concordance_status": concordance_status,
        "source_status": _source_status(
            has_text=has_text,
            has_image=has_image,
            yolo_detection=yolo_detection,
            quality=quality,
            image_blocked=image_blocked,
        ),
        "evidence": list(dict.fromkeys(evidence))[:8],
        "conflicts": conflicts,
        "limitations": limitations,
        "recommendations": recommendations[:6],
        "notice": NOTICE,
    }
