from src.data import FEATURE_COLUMNS, TARGET_COLUMN
from src.report_case import build_case_from_image_analysis, label_severity, parse_age_from_report_text


def test_parse_age_from_report_text():
    assert parse_age_from_report_text("姓名：张某 年龄：61岁 胃镜检查") == 61
    assert parse_age_from_report_text("年龄: 45 诊断：反流性食管炎") == 45


def test_report_case_row_can_be_added_to_case_library():
    descriptors = {
        "redness_ratio": 0.08,
        "white_patch_ratio": 0.62,
        "dark_lumen_ratio": 0.04,
        "texture_score": 0.04,
        "report_sheet_like": 1.0,
        "color_content_ratio": 0.08,
        "content_redness_ratio": 0.28,
        "content_white_patch_ratio": 0.10,
        "content_dark_lumen_ratio": 0.05,
        "content_texture_score": 0.06,
    }
    row = build_case_from_image_analysis(
        file_name="胃镜报告.jpg",
        report_text="年龄：58岁 诊断：反流性食管炎 LA-C",
        predicted_label="中度/重度 (LA C-D)",
        descriptors=descriptors,
        interpretation={"combined_score": 78.0},
        start_no=129,
    )

    assert len(row) == 1
    assert row.iloc[0]["patient_id"] == "XJ-IMG-0129"
    assert row.iloc[0]["case_sheet_no"] == "BLD-00129"
    assert row.iloc[0]["case_source"] == "病历单图片导入"
    assert row.iloc[0]["age"] == 58
    assert row.iloc[0][TARGET_COLUMN] == 1
    assert set(FEATURE_COLUMNS).issubset(row.columns)
    assert "反流性食管炎" in row.iloc[0]["case_sheet_summary"]


def test_report_sheet_visual_severity_is_conservative_when_content_is_weak():
    descriptors = {
        "report_sheet_like": 1.0,
        "color_content_ratio": 0.004,
        "content_redness_ratio": 0.0,
        "content_white_patch_ratio": 0.0,
        "content_dark_lumen_ratio": 0.0,
    }

    assert label_severity("报告图-待人工判读", descriptors) == "unknown"
