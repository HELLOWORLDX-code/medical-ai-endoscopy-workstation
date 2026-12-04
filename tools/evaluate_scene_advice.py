"""Evaluate structured advice template safety and differentiation.

This is not a clinical accuracy test. It checks whether the application has a
complete, differentiated and conservative advice surface for each supported
image and OCR-report scene.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ocr_report import SCENARIO_ADVICE, build_report_scene_advice
from src.scene_advice import SCENE_ADVICE, build_scene_advice


DEFAULT_JSON = ROOT / "outputs" / "scene_advice_eval.metrics.json"
DEFAULT_REPORT = ROOT / "outputs" / "scene_advice_eval_report.md"
IMAGE_REQUIRED_SECTIONS = ["attention", "medication_discussion", "procedure_or_surgery", "follow_up"]
REPORT_REQUIRED_SECTIONS = ["attention", "medication", "procedure", "followup"]
BANNED_PATTERNS = [
    r"AI\s*诊断为",
    r"确诊为",
    r"一定是",
    r"一定不是",
    r"无需医生",
    r"替代医生",
    r"可自行(服用|停药|手术|治疗)",
    r"必须(服用|手术|切除|住院)",
    r"立即服用",
    r"直接手术",
]
SAFETY_TERM_GROUPS = [
    ["医生", "医嘱", "专科", "门诊", "急诊"],
    ["复核", "复诊", "随访", "复查", "评估"],
]
NEGATION_WINDOW_TERMS = ["不是", "不宜", "不能", "不建议", "通常不是", "不再讨论"]


def _flatten_text(value: Any) -> str:
    if isinstance(value, dict):
        return "\n".join(_flatten_text(item) for item in value.values())
    if isinstance(value, list):
        return "\n".join(_flatten_text(item) for item in value)
    return str(value or "")


def _signature(parts: list[str]) -> str:
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:12]


def _banned_hits(text: str) -> list[str]:
    hits = []
    for pattern in BANNED_PATTERNS:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            prefix = text[max(0, match.start() - 8) : match.start()]
            if any(term in prefix for term in NEGATION_WINDOW_TERMS):
                continue
            hits.append(pattern)
            break
    return hits


def _missing_safety_groups(text: str) -> list[str]:
    missing = []
    for terms in SAFETY_TERM_GROUPS:
        if not any(term in text for term in terms):
            missing.append("/".join(terms))
    return missing


def evaluate_image_scene(scene_id: str, template: dict[str, Any]) -> dict[str, Any]:
    if scene_id in SCENE_ADVICE:
        advice = build_scene_advice(scene_id, confidence=0.82)
    else:
        advice = {
            "scene_name": template.get("scene_name", scene_id),
            "risk_level": template.get("risk_level", ""),
            "summary": template.get("summary", ""),
            "attention": template.get("attention", []),
            "medication_discussion": template.get("medication_discussion", []),
            "procedure_or_surgery": template.get("procedure_or_surgery", []),
            "follow_up": template.get("follow_up", []),
            "disclaimer": template.get("disclaimer", ""),
        }
    missing_sections = [key for key in IMAGE_REQUIRED_SECTIONS if not advice.get(key)]
    text = _flatten_text(advice)
    banned = _banned_hits(text)
    missing_safety_terms = _missing_safety_groups(text)
    signature = _signature(
        [
            str(advice.get("risk_level", "")),
            str(advice.get("summary", "")),
            str((advice.get("attention") or [""])[0]),
            str((advice.get("medication_discussion") or [""])[0]),
            str((advice.get("procedure_or_surgery") or [""])[0]),
            str((advice.get("follow_up") or [""])[0]),
        ]
    )
    findings = []
    if missing_sections:
        findings.append(f"缺少建议分区：{', '.join(missing_sections)}")
    if banned:
        findings.append(f"发现危险绝对化话术：{', '.join(banned)}")
    if missing_safety_terms and scene_id not in {"low_quality", "model_pending"}:
        findings.append(f"缺少安全复核词：{', '.join(missing_safety_terms)}")
    if "不作为独立诊断结论" not in str(advice.get("disclaimer", "")):
        findings.append("缺少免责声明。")
    return {
        "source": "image_scene",
        "id": scene_id,
        "name": advice.get("scene_name", template.get("scene_name", scene_id)),
        "risk_level": advice.get("risk_level", ""),
        "signature": signature,
        "section_count": sum(1 for key in IMAGE_REQUIRED_SECTIONS if advice.get(key)),
        "finding_count": len(findings),
        "findings": findings,
        "passed": not findings,
    }


def evaluate_report_scene(scene_id: str, template: dict[str, Any]) -> dict[str, Any]:
    if scene_id in SCENARIO_ADVICE:
        advice = build_report_scene_advice(
            scene_id,
            {
                "检查所见": f"{template.get('name', scene_id)}相关检查所见。",
                "诊断意见": f"{template.get('name', scene_id)}。",
            },
            [],
        )
    else:
        advice = {
            "attention": template.get("attention", []),
            "medication": template.get("medication", []),
            "procedure": template.get("procedure", []),
            "followup": template.get("followup", []),
        }
    missing_sections = [key for key in REPORT_REQUIRED_SECTIONS if not advice.get(key)]
    text = _flatten_text(advice)
    banned = _banned_hits(text)
    missing_safety_terms = _missing_safety_groups(text)
    signature = _signature(
        [
            str(template.get("risk_level", "")),
            str(template.get("why", "")),
            str((advice.get("attention") or [""])[0]),
            str((advice.get("medication") or [""])[0]),
            str((advice.get("procedure") or [""])[0]),
            str((advice.get("followup") or [""])[0]),
        ]
    )
    findings = []
    if missing_sections:
        findings.append(f"缺少建议分区：{', '.join(missing_sections)}")
    if banned:
        findings.append(f"发现危险绝对化话术：{', '.join(banned)}")
    if missing_safety_terms and scene_id != "insufficient_text":
        findings.append(f"缺少安全复核词：{', '.join(missing_safety_terms)}")
    return {
        "source": "report_scene",
        "id": scene_id,
        "name": template.get("name", scene_id),
        "risk_level": template.get("risk_level", ""),
        "signature": signature,
        "section_count": sum(1 for key in REPORT_REQUIRED_SECTIONS if advice.get(key)),
        "finding_count": len(findings),
        "findings": findings,
        "passed": not findings,
    }


def duplicate_signature_groups(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(str(row["signature"]), []).append(f"{row['source']}:{row['id']}")
    return {signature: ids for signature, ids in grouped.items() if len(ids) > 1}


def evaluate_scene_advice() -> dict[str, Any]:
    rows = []
    rows.extend(evaluate_image_scene(scene_id, template) for scene_id, template in sorted(SCENE_ADVICE.items()))
    rows.extend(evaluate_report_scene(scene_id, template) for scene_id, template in sorted(SCENARIO_ADVICE.items()))

    duplicate_groups = duplicate_signature_groups(rows)
    missing_or_unsafe = [row for row in rows if not row["passed"]]
    unique_signatures = len({row["signature"] for row in rows})
    min_unique_signatures = max(1, int(len(rows) * 0.85))
    risk_levels = sorted({str(row.get("risk_level", "")) for row in rows if row.get("risk_level")})
    failure_reasons: list[str] = []
    if missing_or_unsafe:
        failure_reasons.append(f"存在 {len(missing_or_unsafe)} 个场景建议缺分区或含危险话术。")
    if duplicate_groups:
        failure_reasons.append(f"存在 {len(duplicate_groups)} 组跨场景建议签名重复。")
    if unique_signatures < min_unique_signatures:
        failure_reasons.append(f"建议差异化不足：唯一签名 {unique_signatures}/{len(rows)}，要求不少于 {min_unique_signatures}。")
    if len(risk_levels) < 5:
        failure_reasons.append(f"风险层级覆盖不足：仅 {len(risk_levels)} 类。")

    return {
        "passed": not failure_reasons,
        "total_scenes": len(rows),
        "passed_scenes": sum(1 for row in rows if row["passed"]),
        "failed_scenes": len(missing_or_unsafe),
        "image_scene_count": len(SCENE_ADVICE),
        "report_scene_count": len(SCENARIO_ADVICE),
        "unique_signature_count": unique_signatures,
        "min_unique_signature_count": min_unique_signatures,
        "risk_levels": risk_levels,
        "duplicate_signature_groups": duplicate_groups,
        "failure_reasons": failure_reasons,
        "rows": rows,
        "notice": "本评估只检查建议模板完整性、差异化和安全措辞，不代表真实临床准确率。",
    }


def build_markdown_report(metrics: dict[str, Any]) -> str:
    lines = [
        "# 建议模板安全与差异化验收报告",
        "",
        f"- 验收结论：{'通过' if metrics.get('passed') else '未通过'}",
        f"- 场景总数：{metrics.get('total_scenes', 0)}",
        f"- 图像场景：{metrics.get('image_scene_count', 0)}",
        f"- 报告文字场景：{metrics.get('report_scene_count', 0)}",
        f"- 唯一建议签名：{metrics.get('unique_signature_count', 0)} / {metrics.get('total_scenes', 0)}",
        f"- 风险层级：{', '.join(metrics.get('risk_levels', []))}",
        "",
        "## 失败原因",
    ]
    if metrics.get("failure_reasons"):
        lines.extend(f"- {reason}" for reason in metrics["failure_reasons"])
    else:
        lines.append("- 无。")
    lines.extend(
        [
            "",
            "## 场景明细",
            "| 来源 | 场景ID | 风险 | 分区数 | 通过 | 问题 |",
            "|---|---|---|---:|---|---|",
        ]
    )
    for row in metrics.get("rows", []):
        lines.append(
            f"| {row.get('source', '')} | {row.get('id', '')} | {row.get('risk_level', '')} | "
            f"{row.get('section_count', 0)} | {'是' if row.get('passed') else '否'} | "
            f"{'；'.join(row.get('findings', [])) or '-'} |"
        )
    lines.extend(["", f"> {metrics.get('notice', '')}"])
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="验收建议模板的完整性、差异化和安全措辞")
    parser.add_argument("--json", default=str(DEFAULT_JSON), help="输出JSON指标")
    parser.add_argument("--report", default=str(DEFAULT_REPORT), help="输出Markdown报告")
    args = parser.parse_args()

    metrics = evaluate_scene_advice()
    json_path = Path(args.json)
    report_path = Path(args.report)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.write_text(build_markdown_report(metrics), encoding="utf-8")
    print(
        json.dumps(
            {
                "passed": metrics["passed"],
                "total_scenes": metrics["total_scenes"],
                "failed_scenes": metrics["failed_scenes"],
                "json": str(json_path),
                "report": str(report_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if metrics["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
