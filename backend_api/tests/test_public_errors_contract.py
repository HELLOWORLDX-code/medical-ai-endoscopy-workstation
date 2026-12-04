from __future__ import annotations

from backend_api.public_errors import public_message
from backend_api.legacy_bridge import normalize_ocr_result


def test_public_message_hides_windows_drive_path() -> None:
    value = public_message("cannot open C:\\Users\\doctor\\case.png")

    assert "C:\\Users" not in value
    assert "<local-path>" in value


def test_public_message_hides_unc_path_and_newlines() -> None:
    value = public_message("failure at \\\\server\\share\\report.pdf\nretry")

    assert "\\\\server" not in value
    assert "\n" not in value
    assert "<local-path>" in value


def test_ocr_response_redacts_path_like_corrected_text() -> None:
    result = normalize_ocr_result(
        {
            "raw_text": "检查所见：C:\\Users\\doctor\\report.jpg",
            "fields": {"检查所见": "见 C:\\Users\\doctor\\report.jpg"},
            "matched_rules": ["规则 C:\\Users\\doctor\\rule.json"],
            "report_suggestion": ["复核 C:\\Users\\doctor\\report.jpg"],
        },
        "request-id",
        "C:\\Users\\doctor\\source.jpg",
    )

    serialized = str(result)
    assert "C:\\Users" not in serialized
    assert "<local-path>" in serialized
