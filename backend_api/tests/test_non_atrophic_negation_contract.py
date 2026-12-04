from __future__ import annotations

from EndoscopyAI_Software.core.rule_engine import parse_report_text
from src.ocr_report import analyze_report_text


REPORT = (
    "检查所见：胃窦黏膜散在充血，轻度水肿，未见溃疡及活动性出血。"
    "诊断意见：慢性非萎缩性胃炎。"
)


def test_legacy_report_engine_does_not_promote_non_atrophic_gastritis() -> None:
    result = analyze_report_text(REPORT)
    assert result["scene"]["id"] != "atrophy_metaplasia"
    assert "erosion_gastritis" in {item["id"] for item in result["matches"]}


def test_desktop_rule_engine_marks_non_atrophic_term_as_negated() -> None:
    result = parse_report_text(REPORT)
    assert "atrophy_metaplasia" not in {item["id"] for item in result["matches"]}
