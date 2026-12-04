from src.fusion_engine import fuse_analysis_signals
from src.scene_advice import SCENE_ADVICE, build_scene_advice


REQUIRED_SCENES = {
    "normal",
    "gastritis",
    "erosion",
    "ulcer",
    "bleeding",
    "polyp",
    "tumor_suspected",
    "barrett_reflux",
    "varices",
    "low_quality",
}


def test_scene_advice_covers_required_multidisease_labels():
    assert REQUIRED_SCENES <= set(SCENE_ADVICE)

    summaries = set()
    for scene_id in REQUIRED_SCENES:
        advice = build_scene_advice(scene_id, confidence=0.82)
        summaries.add(advice["summary"])
        assert advice["scene_id"] == scene_id
        assert advice["risk_level"]
        assert advice["review_priority"]
        assert advice["attention"]
        assert advice["medication_discussion"]
        assert advice["procedure_or_surgery"]
        assert advice["follow_up"]
        assert "不作为独立诊断结论" in advice["disclaimer"]

    assert len(summaries) == len(REQUIRED_SCENES)


def test_high_risk_scene_advice_is_not_generic():
    bleeding = build_scene_advice("bleeding", confidence=0.91)
    tumor = build_scene_advice("tumor_suspected", confidence=0.88)
    varices = build_scene_advice("varices", confidence=0.86)

    assert bleeding["risk_level"] == "高风险"
    assert tumor["review_priority"] == "高优先级复核"
    assert varices["risk_level"] == "高风险"
    assert any("急诊" in item or "内镜止血" in item for item in bleeding["procedure_or_surgery"])
    assert any("病理" in item or "活检" in item for item in tumor["attention"] + tumor["procedure_or_surgery"])
    assert any("套扎" in item or "门脉高压" in item for item in varices["procedure_or_surgery"] + varices["attention"])
    assert bleeding["summary"] != tumor["summary"] != varices["summary"]


def test_low_quality_scene_advice_refuses_disease_severity_judgment():
    advice = build_scene_advice("low_quality", confidence=0.12)
    joined = "\n".join(advice["attention"] + advice["procedure_or_surgery"] + advice["recommendations"])

    assert advice["risk_level"] == "无法分层"
    assert advice["review_priority"] == "需补充资料"
    assert "不建议给出疾病轻重判断" in advice["summary"]
    assert "硬判为重病" in joined


def test_fusion_uses_structured_image_scene_recommendations():
    structured_advice = build_scene_advice("ulcer", confidence=0.84)
    result = fuse_analysis_signals(
        multiclass_result={
            "available": True,
            "label_id": "ulcer",
            "label": "胃/十二指肠溃疡",
            "risk_level": "中风险",
            "confidence": 0.84,
            "confidence_level": "高",
            "structured_advice": structured_advice,
        },
        quality={"needs_crop": False},
    )

    assert result["final_scene"] == "胃/十二指肠溃疡"
    assert result["risk_level"] == "中风险"
    assert any("溃疡" in item or "活检" in item for item in result["recommendations"])
