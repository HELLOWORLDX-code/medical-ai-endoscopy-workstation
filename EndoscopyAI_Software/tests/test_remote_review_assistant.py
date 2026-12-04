from __future__ import annotations

import json
import unittest
from urllib.error import HTTPError
from urllib.request import Request
from unittest.mock import patch

from core.remote_review_assistant import (
    DEEPSEEK_BASE_URL,
    DEEPSEEK_DEFAULT_MODEL,
    _NoRedirectHandler,
    RemoteAssistantConfig,
    RemoteReviewError,
    build_minimized_evidence,
    request_remote_review,
)


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


class RemoteReviewAssistantTests(unittest.TestCase):
    def test_minimized_evidence_excludes_identity_raw_text_and_source_paths(self) -> None:
        evidence = build_minimized_evidence(
            {
                "raw_text": "张三 患者号P-001，检查所见：胃窦黏膜充血。",
                "fields": {
                    "姓名": "张三",
                    "年龄": "55岁",
                    "检查项目": "电子胃镜",
                    "检查所见": "胃窦黏膜充血。",
                    "诊断意见": "慢性胃炎待复核。",
                },
                "risk_level": "中等复核",
                "disease_scene": "胃炎相关",
                "matched_rules": ["gastritis"],
                "case_evidence": {"locations": ["胃窦"]},
                "json_path": "C:/private/report.json",
            },
            {"image": "C:/private/frame.jpg", "status": "POLYP_REVIEW", "findings": []},
        )
        serialized = json.dumps(evidence, ensure_ascii=False)
        self.assertNotIn("张三", serialized)
        self.assertNotIn("P-001", serialized)
        self.assertNotIn("C:/private", serialized)
        self.assertNotIn("raw_text", serialized)
        self.assertEqual(evidence["report"]["检查所见"], "胃窦黏膜充血。")

    def test_deepseek_defaults_use_https_and_current_model(self) -> None:
        config = RemoteAssistantConfig("deepseek", "test-key")
        self.assertEqual(config.base_url, DEEPSEEK_BASE_URL)
        self.assertEqual(config.model, DEEPSEEK_DEFAULT_MODEL)
        self.assertEqual(config.endpoint(), "https://api.deepseek.com/chat/completions")

    def test_full_chat_completion_endpoint_is_not_appended_twice(self) -> None:
        config = RemoteAssistantConfig(
            "custom",
            "test-key",
            "https://example.test/v1/chat/completions/",
            "model",
        )
        self.assertEqual(config.endpoint(), "https://example.test/v1/chat/completions")

    def test_non_https_endpoint_is_blocked_before_request(self) -> None:
        config = RemoteAssistantConfig("custom", "test-key", "http://example.test", "model")
        with self.assertRaises(RemoteReviewError) as raised:
            config.endpoint()
        self.assertEqual(raised.exception.code, "REMOTE_ENDPOINT_INVALID")

    def test_response_is_structured_and_api_key_never_enters_result(self) -> None:
        config = RemoteAssistantConfig("deepseek", "secret-key")
        response = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "review_summary": "这段自由文本不得直接展示。",
                                "review_focus_codes": ["ocr_findings", "pathology"],
                                "data_gap_codes": ["pathology_missing"],
                                "urgency": "priority",
                            },
                            ensure_ascii=False,
                        )
                    }
                }
            ]
        }
        with patch(
            "core.remote_review_assistant._open_no_redirect", return_value=_FakeResponse(response)
        ) as opener:
            result = request_remote_review(config, {"report": {"检查所见": "胃窦充血"}})
        request = opener.call_args.args[0]
        sent = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request.full_url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-key")
        self.assertEqual(sent["response_format"], {"type": "json_object"})
        self.assertNotIn("secret-key", json.dumps(result, ensure_ascii=False))
        self.assertIn("医生复核参考", result["notice"])
        self.assertIn("优先安排医生复核", result["review_summary"])
        self.assertNotIn("自由文本", json.dumps(result, ensure_ascii=False))

    def test_remote_free_text_is_never_displayed_verbatim(self) -> None:
        config = RemoteAssistantConfig("deepseek", "secret-key")
        response = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "review_summary": "建议每日口服某药，并且无需手术。",
                                "review_focus_codes": ["emr", "ocr_diagnosis"],
                                "data_gap_codes": ["unknown_gap"],
                                "urgency": "routine",
                            },
                            ensure_ascii=False,
                        )
                    }
                }
            ]
        }
        with patch("core.remote_review_assistant._open_no_redirect", return_value=_FakeResponse(response)):
            result = request_remote_review(config, {"report": {"检查所见": "胃窦充血"}})
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("每日口服", serialized)
        self.assertNotIn("无需手术", serialized)
        self.assertEqual(result["review_focus"], ["请医生核对报告中的诊断意见是否与完整检查记录一致。"])

    def test_embedded_identity_in_allowed_report_field_is_redacted(self) -> None:
        evidence = build_minimized_evidence(
            {
                "fields": {
                    "姓名": "张三",
                    "检查所见": "患者号：P-001；姓名：张三；电话 13800138000；胃窦黏膜充血。",
                    "诊断意见": "身份证号 11010519491231002X；建议复核。",
                }
            },
            sensitive_values=("P-001",),
        )
        serialized = json.dumps(evidence, ensure_ascii=False)
        for value in ("张三", "P-001", "13800138000", "11010519491231002X"):
            self.assertNotIn(value, serialized)

    def test_unlabelled_leading_name_and_identifier_are_redacted(self) -> None:
        evidence = build_minimized_evidence(
            {
                "fields": {
                    "检查所见": "张三胃窦黏膜充血，记录号 AB-2048。",
                }
            }
        )
        serialized = json.dumps(evidence, ensure_ascii=False)
        self.assertNotIn("张三", serialized)
        self.assertNotIn("AB-2048", serialized)

    def test_anatomical_terms_are_not_mistaken_for_unlabelled_names(self) -> None:
        evidence = build_minimized_evidence(
            {
                "fields": {
                    "检查所见": "胃窦黏膜充血，食管黏膜光滑，十二指肠降部未见明显异常。",
                }
            }
        )
        self.assertEqual(
            evidence["report"]["检查所见"],
            "胃窦黏膜充血，食管黏膜光滑，十二指肠降部未见明显异常。",
        )

    def test_redirect_handler_rejects_redirect_without_second_request(self) -> None:
        handler = _NoRedirectHandler()
        request = Request("https://api.deepseek.com/chat/completions")
        with self.assertRaises(HTTPError) as raised:
            handler.redirect_request(request, None, 302, "found", {}, "http://example.test")
        self.assertEqual(raised.exception.code, 302)


if __name__ == "__main__":
    unittest.main()
