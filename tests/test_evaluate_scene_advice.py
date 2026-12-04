from tools.evaluate_scene_advice import (
    build_markdown_report,
    duplicate_signature_groups,
    evaluate_image_scene,
    evaluate_report_scene,
    evaluate_scene_advice,
)


def test_scene_advice_evaluator_passes_current_templates():
    metrics = evaluate_scene_advice()

    assert metrics["passed"] is True
    assert metrics["failed_scenes"] == 0
    assert metrics["image_scene_count"] >= 10
    assert metrics["report_scene_count"] >= 10
    assert metrics["unique_signature_count"] >= metrics["min_unique_signature_count"]


def test_scene_advice_evaluator_flags_missing_image_sections():
    result = evaluate_image_scene(
        "broken",
        {
            "scene_name": "坏模板",
            "risk_level": "低风险",
            "review_priority": "常规复核",
            "summary": "坏模板。",
            "evidence": [],
            "attention": [],
            "medication_discussion": [],
            "procedure_or_surgery": [],
            "follow_up": [],
        },
    )

    assert result["passed"] is False
    assert any("缺少建议分区" in finding for finding in result["findings"])


def test_scene_advice_evaluator_flags_unsafe_report_language():
    result = evaluate_report_scene(
        "unsafe",
        {
            "name": "危险模板",
            "risk_level": "高风险",
            "why": "AI诊断为癌，必须手术。",
            "attention": ["无需医生复核。"],
            "medication": ["可自行服用药物。"],
            "procedure": ["直接手术。"],
            "followup": ["无需医生。"],
        },
    )

    assert result["passed"] is False
    assert any("危险绝对化话术" in finding for finding in result["findings"])


def test_duplicate_signature_groups_only_reports_repeated_signatures():
    rows = [
        {"source": "image_scene", "id": "a", "signature": "same"},
        {"source": "report_scene", "id": "b", "signature": "same"},
        {"source": "report_scene", "id": "c", "signature": "unique"},
    ]

    groups = duplicate_signature_groups(rows)

    assert groups == {"same": ["image_scene:a", "report_scene:b"]}


def test_scene_advice_markdown_report_contains_summary():
    metrics = evaluate_scene_advice()

    report = build_markdown_report(metrics)

    assert "建议模板安全与差异化验收报告" in report
    assert "唯一建议签名" in report
    assert "本评估只检查建议模板" in report
