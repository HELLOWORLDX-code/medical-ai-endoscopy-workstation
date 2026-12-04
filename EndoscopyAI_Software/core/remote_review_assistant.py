from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .safety_guard import DISCLAIMER


DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_DEFAULT_MODEL = "deepseek-v4-flash"
MAX_FIELD_LENGTH = 900
MAX_LIST_ITEMS = 6
REVIEW_FOCUS_CODES = {
    "ocr_findings": "请医生核对报告中的检查所见与原始报告。",
    "ocr_diagnosis": "请医生核对报告中的诊断意见是否与完整检查记录一致。",
    "pathology": "请医生核对是否已有病理资料及其与本次记录的一致性。",
    "hp": "请医生核对幽门螺杆菌相关资料是否完整。",
    "image_ai": "请医生核对本地图像 AI 关注区域与原始内镜图像。",
    "image_quality": "请医生先核对图像质量是否足以支持复核。",
    "image_report_consistency": "请医生核对图像摘要与报告文字是否属于同一次检查且相互一致。",
}
DATA_GAP_CODES = {
    "pathology_missing": "缺少病理资料或病理文字。",
    "hp_missing": "缺少幽门螺杆菌相关资料。",
    "full_report_missing": "缺少完整检查所见或诊断意见。",
    "image_quality_uncertain": "图像质量资料不足或需人工确认。",
    "image_report_unlinked": "图像与报告尚未完成同检查关联确认。",
}
_PII_LABEL_PATTERN = re.compile(
    r"(?:姓名|患者姓名|患者号|患者|病历号|住院号|门诊号|检查号|身份证(?:号)?|电话|联系方式)"
    r"\s*[:：#]?\s*[A-Za-z0-9\u4e00-\u9fff_-]{2,32}",
    flags=re.IGNORECASE,
)
_PHONE_PATTERN = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_IDENTITY_PATTERN = re.compile(r"(?<![A-Za-z0-9])\d{15,18}[0-9Xx]?(?![A-Za-z0-9])")
_EMAIL_PATTERN = re.compile(r"\b[^\s@]+@[^\s@]+\.[^\s@]+\b")
_LEADING_NAME_PATTERN = re.compile(
    r"(^|[：:,，;；\s])([\u4e00-\u9fff]{2,3})(?=(?:胃|食管|十二指肠|结肠|直肠|肠镜|内镜|黏膜|病理))"
)
_MEDICAL_LEADING_TERMS = {
    "胃窦", "胃体", "胃底", "胃角", "胃腔", "胃壁", "胃门",
    "食管", "贲门", "幽门", "球部", "降部", "十二指肠",
    "结肠", "直肠", "回肠", "盲肠", "肠腔", "肠壁", "黏膜",
}
_UNLABELED_IDENTIFIER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Za-z]{1,4}[-_]?\d{3,}|\d{8,})(?![A-Za-z0-9])"
)


class RemoteReviewError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class RemoteAssistantConfig:
    provider: str
    api_key: str
    base_url: str = DEEPSEEK_BASE_URL
    model: str = DEEPSEEK_DEFAULT_MODEL

    def endpoint(self) -> str:
        base_url = self.base_url.strip().rstrip("/")
        if not base_url.startswith("https://"):
            raise RemoteReviewError("REMOTE_ENDPOINT_INVALID", "联网服务地址必须使用 HTTPS。")
        if not self.api_key.strip():
            raise RemoteReviewError("REMOTE_API_KEY_MISSING", "请先填写 API Key。")
        if not self.model.strip():
            raise RemoteReviewError("REMOTE_MODEL_MISSING", "请先填写模型名称。")
        # Providers may publish either an API root or the final chat-completions URL.
        # Accept both forms so a copied provider endpoint is not accidentally duplicated.
        if base_url.endswith("/chat/completions"):
            return base_url
        return f"{base_url}/chat/completions"


def provider_defaults(provider: str) -> tuple[str, str]:
    if provider == "deepseek":
        return DEEPSEEK_BASE_URL, DEEPSEEK_DEFAULT_MODEL
    return "", ""


def _clean_text(value: Any, *, limit: int = MAX_FIELD_LENGTH) -> str:
    return " ".join(str(value or "").split())[:limit]


def _redact_pii(value: Any, sensitive_values: set[str]) -> str:
    text = _clean_text(value)
    for sensitive in sensitive_values:
        if len(sensitive) >= 2:
            text = text.replace(sensitive, "[已脱敏]")
    text = _PII_LABEL_PATTERN.sub("[已脱敏]", text)
    text = _PHONE_PATTERN.sub("[已脱敏]", text)
    text = _IDENTITY_PATTERN.sub("[已脱敏]", text)
    text = _EMAIL_PATTERN.sub("[已脱敏]", text)
    text = _LEADING_NAME_PATTERN.sub(
        lambda match: match.group(0)
        if match.group(2) in _MEDICAL_LEADING_TERMS
        else f"{match.group(1)}[已脱敏]",
        text,
    )
    return _UNLABELED_IDENTIFIER_PATTERN.sub("[已脱敏]", text)


def _mapped_codes(value: Any, labels: Mapping[str, str]) -> list[str]:
    values = value if isinstance(value, list) else []
    cleaned: list[str] = []
    for item in values:
        code = str(item or "").strip().casefold()
        label = labels.get(code)
        if label and label not in cleaned:
            cleaned.append(label)
        if len(cleaned) >= MAX_LIST_ITEMS:
            break
    return cleaned


def build_minimized_evidence(
    report_result: Mapping[str, Any],
    image_result: Mapping[str, Any] | None = None,
    *,
    sensitive_values: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Return only de-identified, case-local facts suitable for an explicit remote request."""
    fields = report_result.get("fields") if isinstance(report_result.get("fields"), Mapping) else {}
    pii_values = {
        _clean_text(item)
        for item in (*sensitive_values, fields.get("姓名"), fields.get("患者姓名"))
        if _clean_text(item)
    }
    allowed_fields = {
        "检查项目": _redact_pii(fields.get("检查项目"), pii_values),
        "检查所见": _redact_pii(fields.get("检查所见"), pii_values),
        "诊断意见": _redact_pii(fields.get("诊断意见"), pii_values),
        "原始建议": _redact_pii(fields.get("原始建议"), pii_values),
        "病理结果": _redact_pii(fields.get("病理结果"), pii_values),
        "HP结果": _redact_pii(fields.get("HP结果"), pii_values),
    }
    evidence: dict[str, Any] = {
        "report": {key: value for key, value in allowed_fields.items() if value},
        "local_rule_summary": {
            "risk_level": _clean_text(report_result.get("risk_level"), limit=80),
            "disease_scene": _clean_text(report_result.get("disease_scene"), limit=120),
            "matched_rules": [
                _clean_text(item, limit=80)
                for item in (report_result.get("matched_rules") or [])[:MAX_LIST_ITEMS]
            ],
            "case_evidence": report_result.get("case_evidence") or {},
        },
    }
    if image_result:
        findings: list[dict[str, Any]] = []
        for finding in image_result.get("findings") or []:
            if not isinstance(finding, Mapping):
                continue
            findings.append(
                {
                    "label": _clean_text(finding.get("label") or finding.get("class_name"), limit=80),
                    "confidence": finding.get("confidence") or finding.get("conf"),
                }
            )
        quality = image_result.get("quality")
        quality_mapping = quality if isinstance(quality, Mapping) else {}
        evidence["image_ai_summary"] = {
            "status": _clean_text(image_result.get("status"), limit=80),
            "quality": {
                key: quality_mapping[key]
                for key in ("level", "is_usable", "reasons", "metrics")
                if key in quality_mapping
            },
            "findings": findings[:MAX_LIST_ITEMS],
        }
    return evidence


def _system_prompt() -> str:
    return """你是消化内镜医生复核的联网辅助工具。必须只输出 JSON。
你只能根据提供的脱敏、同一次检查的 OCR 结构化文字和本地图像 AI 摘要，为医生选择固定的复核重点代码和资料缺口代码。
严禁输出任何自由文本、确诊、处方、药物、治疗、手术、内镜处置或替代医生的结论。
不要补造患者信息、检查发现、病理结果或影像细节。
review_focus_codes 仅可从以下代码选择：ocr_findings, ocr_diagnosis, pathology, hp, image_ai, image_quality, image_report_consistency。
data_gap_codes 仅可从以下代码选择：pathology_missing, hp_missing, full_report_missing, image_quality_uncertain, image_report_unlinked。
urgency 仅可为 routine、priority 或 urgent；urgent 只表示应尽快进入本地临床/急诊流程复核，不表示诊断。
输出 JSON 示例：
{
  "review_focus_codes": ["ocr_findings", "pathology"],
  "data_gap_codes": ["pathology_missing"],
  "urgency": "priority"
}"""


def _parse_content(content: str) -> dict[str, Any]:
    try:
        raw = json.loads(content)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RemoteReviewError("REMOTE_RESPONSE_INVALID_JSON", "联网模型未返回可用的结构化结果。") from exc
    if not isinstance(raw, Mapping):
        raise RemoteReviewError("REMOTE_RESPONSE_INVALID_JSON", "联网模型返回的结构化结果格式不正确。")
    review_focus = _mapped_codes(raw.get("review_focus_codes"), REVIEW_FOCUS_CODES)
    data_gaps = _mapped_codes(raw.get("data_gap_codes"), DATA_GAP_CODES)
    urgency = str(raw.get("urgency") or "routine").strip().casefold()
    urgency_text = {
        "routine": "联网模型建议按常规流程由医生复核。",
        "priority": "联网模型建议优先安排医生复核。",
        "urgent": "联网模型提示应尽快由临床医生按本地急诊/复核流程判断。",
    }.get(urgency, "联网模型未给出可用的优先级，仍请按本地规则复核。")
    return {
        "review_summary": urgency_text,
        "review_focus": review_focus,
        "questions_for_clinician": ["请医生基于原始资料逐项确认上述复核重点。"] if review_focus else [],
        "urgent_signs": ["请按本地急诊/复核流程判断。"] if urgency == "urgent" else [],
        "data_gaps": data_gaps,
        "notice": f"联网辅助内容仅供医生复核参考；{DISCLAIMER}",
    }


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):  # type: ignore[no-untyped-def]
        raise HTTPError(request.full_url, code, "remote redirect blocked", headers, fp)


def _open_no_redirect(request: Request, timeout_seconds: int):
    return build_opener(_NoRedirectHandler()).open(request, timeout=timeout_seconds)


def request_remote_review(
    config: RemoteAssistantConfig,
    evidence: Mapping[str, Any],
    *,
    timeout_seconds: int = 35,
) -> dict[str, Any]:
    endpoint = config.endpoint()
    request_payload = {
        "model": config.model.strip(),
        "messages": [
            {"role": "system", "content": _system_prompt()},
            {
                "role": "user",
                "content": "请依据以下脱敏检查资料生成 JSON 医生复核辅助内容：\n"
                + json.dumps(dict(evidence), ensure_ascii=False),
            },
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "max_tokens": 900,
        "stream": False,
    }
    body = json.dumps(request_payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        endpoint,
        data=body,
        headers={
            "Authorization": f"Bearer {config.api_key.strip()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with _open_no_redirect(request, max(5, int(timeout_seconds))) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RemoteReviewError("REMOTE_HTTP_ERROR", f"联网服务返回错误：HTTP {exc.code}。") from exc
    except URLError as exc:
        raise RemoteReviewError("REMOTE_NETWORK_ERROR", "无法连接联网服务，请检查网络、地址或 API Key。") from exc
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise RemoteReviewError("REMOTE_REQUEST_FAILED", "联网辅助请求未完成，未生成任何建议。") from exc
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RemoteReviewError("REMOTE_RESPONSE_EMPTY", "联网模型未返回可用内容。") from exc
    result = _parse_content(str(content or ""))
    result.update(
        provider=config.provider,
        model=config.model.strip(),
        remote_request_sent=True,
    )
    return result
