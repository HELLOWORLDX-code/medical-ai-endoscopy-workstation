from src.competition import build_competition_brief, competition_workflow, ppt_outline, readiness_items


def test_competition_materials_are_complete():
    assert len(competition_workflow()) >= 5
    assert len(readiness_items()) >= 5
    assert len(ppt_outline()) >= 12

    brief = build_competition_brief(
        {"结构化演示病例数": "600", "GERD风险模型ROC-AUC": "0.900"},
        ["age", "bmi", "de_meester_score"],
    )

    assert "人工智能+智慧医疗" in brief
    assert "核心演示链路" in brief
    assert "安全与合规说明" in brief
