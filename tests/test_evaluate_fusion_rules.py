from tools.evaluate_fusion_rules import build_markdown_report, evaluate_cases, load_cases


def test_default_fusion_eval_cases_pass_and_cover_routes():
    payload = load_cases()

    metrics = evaluate_cases(payload["cases"])

    assert metrics["acceptance"]["passed"] is True
    assert metrics["total"] >= 8
    assert metrics["failed"] == 0
    assert "图文不一致，需医生复核" in metrics["unique_concordance"]
    assert "资料不足" in metrics["unique_concordance"]
    assert "报告OCR/手动文字" in metrics["unique_primary_basis"]
    assert "图像模型/YOLO" in metrics["unique_primary_basis"]


def test_fusion_eval_exposes_expected_decision_mismatch():
    cases = [
        {
            "id": "wrong-fusion-expectation",
            "title": "故意错误融合预期",
            "report_text": "检查所见：未见明显异常。诊断意见：未见明显异常。",
            "image": {
                "available": True,
                "label_id": "tumor_suspected",
                "label": "疑似肿瘤/占位",
                "risk_level": "高风险",
                "confidence": 0.86,
                "confidence_level": "高",
            },
            "quality": {"needs_crop": False},
            "expected": {
                "risk_level": "常规复核",
                "primary_basis": "报告OCR/手动文字",
            },
        }
    ]

    metrics = evaluate_cases(cases)

    assert metrics["acceptance"]["passed"] is False
    assert metrics["failed"] == 1
    assert metrics["rows"][0]["actual_risk"] == "图文不一致，需医生复核"
    assert "risk_level" in metrics["rows"][0]["failed_checks"]


def test_fusion_eval_markdown_summarizes_routes():
    payload = load_cases()
    metrics = evaluate_cases(payload["cases"][:2])

    report = build_markdown_report(metrics)

    assert "图像与报告融合决策验收报告" in report
    assert "验收结论" in report
    assert "text_erosion_blocks_low_quality_image" in report
