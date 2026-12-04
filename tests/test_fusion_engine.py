from src.fusion_engine import fuse_analysis_signals
from src.ocr_report import analyze_report_text


def test_fusion_prefers_report_text_when_image_is_low_quality():
    text = analyze_report_text("检查所见：胃窦散在糜烂。诊断意见：糜烂性胃炎。")

    result = fuse_analysis_signals(
        structured_text_analysis=text,
        multiclass_result={"available": True, "label_id": "low_quality", "label": "质量差", "risk_level": "无法分层"},
        quality={"needs_crop": True, "quality_level": "质量差"},
    )

    assert result["final_scene"] == "糜烂性胃炎/胃窦散在糜烂"
    assert result["risk_level"] == "低风险"
    assert result["primary_basis"] == "报告OCR/手动文字"
    assert result["limitations"]


def test_fusion_flags_conflict_instead_of_calling_normal_report_severe():
    text = analyze_report_text("检查所见：未见明显异常。诊断意见：未见明显异常。")

    result = fuse_analysis_signals(
        structured_text_analysis=text,
        multiclass_result={
            "available": True,
            "label_id": "tumor_suspected",
            "label": "疑似肿瘤/占位",
            "risk_level": "高风险",
            "confidence": 0.81,
            "confidence_level": "高",
        },
        quality={"needs_crop": False, "quality_level": "可分析"},
    )

    assert result["risk_level"] == "图文不一致，需医生复核"
    assert result["review_priority"] == "高优先级复核"
    assert result["conflicts"]
    assert "不直接判重病" in result["conflicts"][0]


def test_fusion_uses_yolo_when_no_report_text_exists():
    result = fuse_analysis_signals(
        structured_text_analysis=None,
        multiclass_result={"available": False},
        yolo_detection={
            "available": True,
            "findings": [{"label": "疑似息肉", "confidence": 0.78, "box": [1, 2, 3, 4]}],
        },
        quality={"needs_crop": False},
    )

    assert result["final_scene"] == "YOLO疑似息肉/隆起区域"
    assert result["risk_level"] == "中风险"
    assert result["primary_basis"] == "YOLO检测"


def test_fusion_does_not_use_yolo_when_material_gate_blocks_image():
    result = fuse_analysis_signals(
        structured_text_analysis=None,
        multiclass_result={"available": False},
        yolo_detection={
            "available": True,
            "findings": [{"label": "疑似息肉", "confidence": 0.88, "box": [1, 2, 3, 4]}],
        },
        quality={
            "material_gate": {
                "image_model_allowed": False,
                "yolo_allowed": False,
                "material_type": "报告单截图/纸质报告照片",
            }
        },
    )

    assert result["final_scene"] == "资料不足，无法可靠判断"
    assert result["risk_level"] == "无法分层"
    assert result["primary_basis"] == "资料质量控制"
    assert result["limitations"]


def test_fusion_marks_pilot_model_limitation():
    result = fuse_analysis_signals(
        multiclass_result={
            "available": True,
            "label_id": "polyp",
            "label": "息肉/隆起病变",
            "risk_level": "中风险",
            "confidence": 0.82,
            "confidence_level": "高",
            "is_pilot_model": True,
            "trained_labels": ["low_quality", "normal", "polyp"],
            "suggestion": "建议核对大小、数量和病理。",
        },
        quality={"needs_crop": False},
    )

    assert result["final_scene"] == "息肉/隆起病变"
    assert result["risk_level"] == "中风险"
    assert any("试验版" in item for item in result["limitations"])


def test_fusion_flags_high_confidence_yolo_polyp_missing_from_low_risk_report():
    text = analyze_report_text("检查所见：胃窦散在糜烂。诊断意见：糜烂性胃炎。")

    result = fuse_analysis_signals(
        structured_text_analysis=text,
        multiclass_result={"available": False},
        yolo_detection={
            "available": True,
            "findings": [{"label": "疑似息肉", "confidence": 0.86, "box": [10, 20, 80, 120]}],
        },
        quality={"needs_crop": False, "quality_level": "可分析"},
    )

    assert result["risk_level"] == "图文不一致，需医生复核"
    assert result["review_priority"] == "高优先级复核"
    assert result["concordance_status"] == "图文不一致，需医生复核"
    assert any("报告文字未提示息肉" in item for item in result["conflicts"])
    assert any("YOLO发现 1 个疑似息肉" in item for item in result["evidence"])


def test_fusion_keeps_high_risk_report_when_image_looks_normal_but_flags_mismatch():
    text = analyze_report_text("检查所见：胃体占位，表面糜烂。诊断意见：疑似肿瘤，已活检送病理。")

    result = fuse_analysis_signals(
        structured_text_analysis=text,
        multiclass_result={
            "available": True,
            "label_id": "normal",
            "label": "正常/未见明显异常",
            "risk_level": "常规复核",
            "confidence": 0.83,
            "confidence_level": "高",
        },
        quality={"needs_crop": False, "quality_level": "可分析"},
    )

    assert result["risk_level"] == "高风险"
    assert result["review_priority"] == "高优先级复核"
    assert result["primary_basis"] == "报告OCR/手动文字"
    assert result["concordance_status"] == "图文不一致，需医生复核"
    assert any("单张图像否定报告" in item for item in result["conflicts"])


def test_fusion_marks_concordance_when_report_and_image_match():
    text = analyze_report_text("检查所见：胃窦散在糜烂。诊断意见：糜烂性胃炎。")

    result = fuse_analysis_signals(
        structured_text_analysis=text,
        multiclass_result={
            "available": True,
            "label_id": "erosion",
            "label": "糜烂性胃炎",
            "risk_level": "低风险",
            "confidence": 0.79,
            "confidence_level": "高",
        },
        quality={"needs_crop": False, "quality_level": "可分析"},
    )

    assert result["final_scene"] == "糜烂性胃炎/胃窦散在糜烂"
    assert result["risk_level"] == "低风险"
    assert result["confidence"] == "高"
    assert result["concordance_status"] == "图文一致"
    assert result["source_status"]["report_text"] == "可用"
    assert result["source_status"]["image_model"] == "可用"


def test_fusion_source_status_for_text_only_image_only_and_insufficient_material():
    text = analyze_report_text("检查所见：胃窦散在糜烂。诊断意见：糜烂性胃炎。")

    text_only = fuse_analysis_signals(structured_text_analysis=text)
    assert text_only["concordance_status"] == "仅报告文字"
    assert text_only["source_status"]["report_text"] == "可用"
    assert text_only["source_status"]["image_model"] == "未启用/不可用"

    image_only = fuse_analysis_signals(
        multiclass_result={
            "available": True,
            "label_id": "polyp",
            "label": "息肉/隆起病变",
            "risk_level": "中风险",
            "confidence": 0.82,
            "confidence_level": "高",
            "suggestion": "建议核对大小、数量和病理。",
        },
        quality={"needs_crop": False},
    )
    assert image_only["concordance_status"] == "仅图像"
    assert image_only["source_status"]["report_text"] == "缺失/不足"
    assert image_only["source_status"]["image_model"] == "可用"

    insufficient = fuse_analysis_signals(
        structured_text_analysis=None,
        multiclass_result={"available": False},
        quality={"material_gate": {"image_model_allowed": False, "yolo_allowed": False}},
    )
    assert insufficient["concordance_status"] == "资料不足"
    assert insufficient["risk_level"] == "无法分层"
    assert insufficient["source_status"]["image_model"] == "门控跳过"
