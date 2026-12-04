from tools.evaluate_report_rules import DEFAULT_NOISE_CASES, build_markdown_report, evaluate_cases, load_cases


def test_default_report_rule_eval_cases_pass_and_are_differentiated():
    payload = load_cases()

    metrics = evaluate_cases(payload["cases"])

    assert metrics["acceptance"]["passed"] is True
    assert metrics["total"] >= 28
    assert metrics["failed"] == 0
    assert metrics["unique_scene_count"] >= 10
    assert metrics["unique_advice_signatures"] >= metrics["acceptance"]["min_unique_advice_signatures"]


def test_ocr_noise_report_rule_eval_cases_pass():
    payload = load_cases(DEFAULT_NOISE_CASES)

    metrics = evaluate_cases(payload["cases"])

    assert metrics["acceptance"]["passed"] is True
    assert metrics["total"] >= 13
    assert metrics["failed"] == 0


def test_report_rule_eval_exposes_scene_and_risk_mismatch():
    cases = [
        {
            "id": "wrong-expectation",
            "title": "故意错误预期",
            "text": "诊断意见：食管占位，考虑CA可能，已取活检。",
            "expected_scene": "normal_or_mild",
            "expected_risk": "常规复核",
        }
    ]

    metrics = evaluate_cases(cases)

    assert metrics["acceptance"]["passed"] is False
    assert metrics["failed"] == 1
    assert metrics["rows"][0]["predicted_scene"] == "tumor_suspected"
    assert metrics["rows"][0]["predicted_risk"] == "高风险"


def test_report_rule_eval_markdown_summarizes_results():
    payload = load_cases()
    metrics = evaluate_cases(payload["cases"][:2])

    report = build_markdown_report(metrics)

    assert "报告OCR规则差异化验收报告" in report
    assert "验收结论" in report
    assert "normal_clear" in report
