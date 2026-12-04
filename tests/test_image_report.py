from src.clinical_advice import build_image_clinical_advice
from src.image_module import heuristic_image_assessment, interpret_image_prediction, report_sheet_interpretation
from src.image_report import build_image_analysis_report, build_printable_html_report
from src.ocr_report import analyze_report_text
from src.scene_advice import build_scene_advice


def test_image_analysis_report_contains_core_advice_sections():
    descriptors = {
        "redness_ratio": 0.22,
        "white_patch_ratio": 0.11,
        "dark_lumen_ratio": 0.04,
        "yellow_bile_ratio": 0.01,
        "texture_score": 0.05,
        "brightness": 0.55,
        "contrast": 0.2,
    }
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction("中度/重度 (LA C-D)", {"中度/重度 (LA C-D)": 0.91}, descriptors)
    advice = build_image_clinical_advice("中度/重度 (LA C-D)", descriptors, interpretation)

    report = build_image_analysis_report(
        "case.png",
        descriptors,
        rule,
        interpretation,
        advice,
        predicted_label="中度/重度 (LA C-D)",
        probabilities={"中度/重度 (LA C-D)": 0.91},
    )

    assert "结论摘要" in report
    assert "新疆消化内镜AI医生复核报告" in report
    assert "医生复核栏" in report
    assert "可与医生讨论的药物类别" in report
    assert "PPI" in report
    assert "YOLO疑似息肉检测" in report
    assert "是否需要手术或内镜处理" in report
    assert "危险信号" in report


def test_image_analysis_report_includes_yolo_findings():
    descriptors = {
        "redness_ratio": 0.12,
        "white_patch_ratio": 0.03,
        "dark_lumen_ratio": 0.05,
        "yellow_bile_ratio": 0.0,
        "texture_score": 0.03,
        "brightness": 0.5,
        "contrast": 0.16,
    }
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction("正常/轻度 (LA A-B)", {}, descriptors)
    advice = build_image_clinical_advice("正常/轻度 (LA A-B)", descriptors, interpretation)

    report = build_image_analysis_report(
        "polyp.jpg",
        descriptors,
        rule,
        interpretation,
        advice,
        yolo_detection={
            "available": True,
            "findings": [
                {
                    "label": "疑似息肉",
                    "confidence": 0.76,
                    "risk_level": "高可信疑似",
                    "box": [12, 20, 88, 96],
                }
            ],
            "result_image": "outputs/polyp_detected.jpg",
            "json": "outputs/polyp_result.json",
        },
    )

    assert "疑似息肉" in report
    assert "76.0%" in report
    assert "高可信疑似" in report


def test_report_sheet_exports_are_not_identical_for_different_reports():
    base_descriptors = {
        "redness_ratio": 0.03,
        "white_patch_ratio": 0.72,
        "dark_lumen_ratio": 0.02,
        "yellow_bile_ratio": 0.0,
        "texture_score": 0.02,
        "brightness": 0.82,
        "contrast": 0.05,
        "report_sheet_like": 1.0,
    }
    desc_a = {
        **base_descriptors,
        "report_variant_seed": 11,
        "color_content_ratio": 0.004,
        "content_redness_ratio": 0.01,
        "content_white_patch_ratio": 0.01,
        "content_dark_lumen_ratio": 0.01,
        "content_texture_score": 0.01,
    }
    desc_b = {
        **base_descriptors,
        "report_variant_seed": 22,
        "color_content_ratio": 0.075,
        "content_redness_ratio": 0.29,
        "content_white_patch_ratio": 0.04,
        "content_dark_lumen_ratio": 0.02,
        "content_texture_score": 0.06,
    }
    rule = {"attention_level": "低关注"}
    quality = {"quality_level": "报告单截图", "warnings": ["建议结合文字复核"], "suggestions": []}
    advice = {
        "urgency": "按报告单辅助复核。",
        "attention": ["结合报告文字。"],
        "diet_lifestyle": ["清淡饮食。"],
        "medication_discussion": ["如有症状与医生讨论。"],
        "procedure_or_surgery": ["不凭截图决定手术。"],
        "red_flags": ["呕血黑便及时就医。"],
        "disclaimer": "AI辅助，不替代医生。",
    }

    report_a = build_image_analysis_report(
        "a.jpg",
        desc_a,
        rule,
        report_sheet_interpretation(desc_a, "a.jpg"),
        advice,
        predicted_label="报告图-待人工判读",
        quality=quality,
    )
    report_b = build_image_analysis_report(
        "b.jpg",
        desc_b,
        rule,
        report_sheet_interpretation(desc_b, "b.jpg"),
        advice,
        predicted_label="报告图-待人工判读",
        quality=quality,
    )

    assert report_a != report_b
    assert "AI辅助数值" in report_a
    assert "AI辅助数值" in report_b


def test_image_report_includes_structured_text_scene_and_html_export():
    descriptors = {
        "redness_ratio": 0.08,
        "white_patch_ratio": 0.04,
        "dark_lumen_ratio": 0.03,
        "yellow_bile_ratio": 0.0,
        "texture_score": 0.03,
        "brightness": 0.52,
        "contrast": 0.18,
    }
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction("报告图-待人工判读", {}, descriptors)
    advice = build_image_clinical_advice("报告图-待人工判读", descriptors, interpretation)
    structured = analyze_report_text("检查所见：胃角可见溃疡A1期。诊断意见：胃角溃疡A1期。")

    report = build_image_analysis_report(
        "ulcer_report.jpg",
        descriptors,
        rule,
        interpretation,
        advice,
        structured_text_analysis=structured,
        multiclass_result={
            "available": True,
            "label": "胃/十二指肠溃疡",
            "confidence": 0.83,
            "confidence_level": "高",
            "risk_level": "中风险",
            "review_priority": "建议复核",
            "suggestion": "重点核对溃疡部位、大小和是否活检。",
            "top_predictions": [{"label": "胃/十二指肠溃疡", "confidence": 0.83}],
        },
        fusion_result={
            "final_scene": "胃/十二指肠溃疡",
            "risk_level": "中风险",
            "review_priority": "建议复核",
            "confidence": "高",
            "primary_basis": "报告OCR/手动文字",
            "evidence": ["报告文字与图像结论一致。"],
            "conflicts": [],
            "limitations": [],
            "recommendations": ["建议医生核对溃疡部位、大小和是否活检。"],
        },
    )
    html = build_printable_html_report(report)

    assert "报告文字/OCR结构化分析" in report
    assert "图文融合结论" in report
    assert "报告文字与图像结论一致" in report
    assert "图像多病种分类" in report
    assert "胃/十二指肠溃疡" in report
    assert "医生复核栏" in report
    assert "<html" in html
    assert "新疆消化内镜AI医生复核报告" in html


def test_image_report_includes_material_gate_details():
    descriptors = {
        "redness_ratio": 0.01,
        "white_patch_ratio": 0.88,
        "dark_lumen_ratio": 0.01,
        "yellow_bile_ratio": 0.0,
        "texture_score": 0.005,
        "brightness": 0.91,
        "contrast": 0.01,
    }
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction("报告图-待人工判读", {}, descriptors)
    advice = build_image_clinical_advice("报告图-待人工判读", descriptors, interpretation)
    quality = {
        "quality_level": "建议重拍/裁剪",
        "warnings": ["图片包含大量白底纸张。"],
        "suggestions": ["建议裁剪关键内镜小图。"],
        "material_gate": {
            "material_type": "报告单截图/纸质报告照片",
            "analysis_route": "OCR文字优先",
            "image_model_allowed": False,
            "reasons": ["整张图不适合直接进入图像病种模型。"],
            "suggestions": ["请先用报告OCR识别。"],
        },
        "quality_model": {
            "source": "heuristic_material_gate",
            "label": "报告单截图/纸质报告照片",
            "confidence": 0.72,
            "confidence_level": "中",
            "analysis_route": "OCR文字优先",
            "used_fallback": True,
        },
    }

    report = build_image_analysis_report(
        "report_sheet.jpg",
        descriptors,
        rule,
        interpretation,
        advice,
        predicted_label="报告图-待人工判读",
        quality=quality,
    )

    assert "材料类型：**报告单截图/纸质报告照片**" in report
    assert "推荐流程：**OCR文字优先**" in report
    assert "图像模型门控：**已跳过/降权**" in report
    assert "整张图不适合直接进入图像病种模型" in report
    assert "图片质量模型/兜底" in report
    assert "heuristic_material_gate" in report
    assert "是否使用兜底：是" in report


def test_image_report_exports_structured_scene_advice_for_multiclass_result():
    descriptors = {
        "redness_ratio": 0.11,
        "white_patch_ratio": 0.05,
        "dark_lumen_ratio": 0.03,
        "yellow_bile_ratio": 0.0,
        "texture_score": 0.03,
        "brightness": 0.53,
        "contrast": 0.17,
    }
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction("报告图/待人工判读", {}, descriptors)
    advice = build_image_clinical_advice("报告图/待人工判读", descriptors, interpretation)
    scene_advice = build_scene_advice("polyp", confidence=0.87)

    report = build_image_analysis_report(
        "polyp_case.jpg",
        descriptors,
        rule,
        interpretation,
        advice,
        multiclass_result={
            "available": True,
            "label_id": "polyp",
            "label": "息肉/隆起病变",
            "confidence": 0.87,
            "confidence_level": "高",
            "risk_level": "中风险",
            "review_priority": "建议复核",
            "suggestion": scene_advice["summary"],
            "top_predictions": [{"label": "息肉/隆起病变", "confidence": 0.87}],
            "structured_advice": scene_advice,
        },
    )

    assert "结构化医生复核建议" in report
    assert "息肉风险分层依赖病理类型" in report
    assert "药物通常不能消除息肉" in report
    assert "内镜下切除" in report


def test_image_report_exports_structured_advice_when_multiclass_is_skipped():
    descriptors = {
        "redness_ratio": 0.01,
        "white_patch_ratio": 0.88,
        "dark_lumen_ratio": 0.01,
        "yellow_bile_ratio": 0.0,
        "texture_score": 0.005,
        "brightness": 0.91,
        "contrast": 0.01,
    }
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction("报告图/待人工判读", {}, descriptors)
    advice = build_image_clinical_advice("报告图/待人工判读", descriptors, interpretation)
    scene_advice = build_scene_advice(
        "low_quality",
        confidence=0.0,
        source="quality_gate",
        extra_evidence=["整张报告单截图不适合直接进入图像病种模型。"],
    )

    report = build_image_analysis_report(
        "report_sheet.jpg",
        descriptors,
        rule,
        interpretation,
        advice,
        multiclass_result={
            "available": False,
            "reason": "质量门控已跳过：整张报告单截图",
            "label_id": "quality_gate_skipped",
            "label": "图片质量/材料类型不足，已跳过图像分类",
            "risk_level": "无法分层",
            "review_priority": "需补充资料",
            "structured_advice": scene_advice,
        },
    )

    assert "多病种图像分类暂不可用" in report
    assert "结构化医生复核建议" in report
    assert "当前材料质量或类型不足" in report
    assert "不建议给出疾病轻重判断" in report
    assert "优先使用OCR" in report


def test_image_report_exports_unavailable_structured_advice_without_reason():
    descriptors = {
        "redness_ratio": 0.01,
        "white_patch_ratio": 0.20,
        "dark_lumen_ratio": 0.01,
        "yellow_bile_ratio": 0.0,
        "texture_score": 0.005,
        "brightness": 0.85,
        "contrast": 0.02,
    }
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction("报告图/待人工判读", {}, descriptors)
    advice = build_image_clinical_advice("报告图/待人工判读", descriptors, interpretation)
    scene_advice = build_scene_advice("model_pending", confidence=0.0)

    report = build_image_analysis_report(
        "pending.jpg",
        descriptors,
        rule,
        interpretation,
        advice,
        multiclass_result={
            "available": False,
            "label_id": "model_pending",
            "label": "多病种模型待训练",
            "risk_level": "无法分层",
            "review_priority": "需补充模型",
            "structured_advice": scene_advice,
        },
    )

    assert "当前未运行图像病种分类" in report
    assert "结构化医生复核建议" in report
    assert "多病种图像模型尚未可用" in report


def test_image_report_ignores_malformed_structured_advice_without_crashing():
    descriptors = {
        "redness_ratio": 0.01,
        "white_patch_ratio": 0.20,
        "dark_lumen_ratio": 0.01,
        "yellow_bile_ratio": 0.0,
        "texture_score": 0.005,
        "brightness": 0.85,
        "contrast": 0.02,
    }
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction("报告图/待人工判读", {}, descriptors)
    advice = build_image_clinical_advice("报告图/待人工判读", descriptors, interpretation)

    report = build_image_analysis_report(
        "malformed.jpg",
        descriptors,
        rule,
        interpretation,
        advice,
        multiclass_result={
            "available": False,
            "reason": "上游结构化建议格式异常",
            "label": "多病种模型待训练",
            "structured_advice": "not-a-dict",
        },
    )

    assert "上游结构化建议格式异常" in report
    assert "结构化医生复核建议" not in report


def test_image_report_normalizes_malformed_nested_advice_fields():
    descriptors = {
        "redness_ratio": 0.01,
        "white_patch_ratio": 0.20,
        "dark_lumen_ratio": 0.01,
        "yellow_bile_ratio": 0.0,
        "texture_score": 0.005,
        "brightness": 0.85,
        "contrast": 0.02,
    }
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction("报告图/待人工判读", {}, descriptors)
    advice = build_image_clinical_advice("报告图/待人工判读", descriptors, interpretation)

    report = build_image_analysis_report(
        "nested-malformed.jpg",
        descriptors,
        rule,
        interpretation,
        advice,
        multiclass_result={
            "available": True,
            "label": "息肉/隆起病变",
            "confidence": 0.81,
            "confidence_level": "高",
            "risk_level": "中风险",
            "review_priority": "建议复核",
            "suggestion": "建议复核息肉病理。",
            "top_predictions": "not-a-list",
            "trained_labels": "polyp",
            "is_pilot_model": True,
            "structured_advice": {
                "summary": "建议核对息肉大小和病理。",
                "attention": "核对大小、数量、部位。",
                "medication_discussion": None,
                "procedure_or_surgery": "医生评估内镜下切除或活检。",
                "follow_up": "按病理结果随访。",
            },
        },
        fusion_result={
            "final_scene": "息肉/隆起病变",
            "risk_level": "中风险",
            "review_priority": "建议复核",
            "confidence": "高",
            "primary_basis": "图像模型",
            "evidence": "图像提示隆起病变。",
            "conflicts": None,
            "limitations": "试验模型。",
            "recommendations": "结合病理复核。",
        },
    )

    assert "核对大小、数量、部位。" in report
    assert "医生评估内镜下切除或活检。" in report
    assert "图像提示隆起病变。" in report
    assert "not-a-list" not in report


def test_image_report_normalizes_scalar_matched_terms_and_missing_yolo_box():
    descriptors = {
        "redness_ratio": 0.04,
        "white_patch_ratio": 0.02,
        "dark_lumen_ratio": 0.01,
        "yellow_bile_ratio": 0.0,
        "texture_score": 0.02,
        "brightness": 0.70,
        "contrast": 0.08,
    }
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction("报告图/待人工判读", {}, descriptors)
    advice = build_image_clinical_advice("报告图/待人工判读", descriptors, interpretation)

    report = build_image_analysis_report(
        "dirty-yolo.jpg",
        descriptors,
        rule,
        interpretation,
        advice,
        text_assessment={"label": "轻度", "reason": "脏数据测试", "matched_terms": 7},
        yolo_detection={
            "available": True,
            "findings": [
                {
                    "label": "疑似息肉",
                    "confidence": 0.77,
                    "risk_level": "高可信疑似",
                    "box": None,
                }
            ],
        },
    )

    assert "命中关键词：7" in report
    assert "疑似息肉" in report
    assert "box=[]" in report
