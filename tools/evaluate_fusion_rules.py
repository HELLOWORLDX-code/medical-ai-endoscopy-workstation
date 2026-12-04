"""Evaluate image/report fusion decisions against synthetic review cases."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.fusion_engine import fuse_analysis_signals
from src.ocr_report import analyze_report_text


DEFAULT_CASES = ROOT / "rules" / "fusion_eval_cases.json"
DEFAULT_JSON = ROOT / "outputs" / "fusion_eval.metrics.json"
DEFAULT_CSV = ROOT / "outputs" / "fusion_eval.csv"
DEFAULT_REPORT = ROOT / "outputs" / "fusion_eval_report.md"


def load_cases(path: str | Path = DEFAULT_CASES) -> dict[str, Any]:
    source = Path(path)
    payload = json.loads(source.read_text(encoding="utf-8"))
    cases = payload.get("cases", [])
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"融合验收样例为空：{source}")
    return payload


def _contains(value: Any, needle: str) -> bool:
    if not needle:
        return True
    if isinstance(value, (list, tuple, set)):
        return any(needle in str(item) for item in value)
    return needle in str(value or "")


def build_inputs(case: dict[str, Any]) -> dict[str, Any]:
    report_text = case.get("report_text")
    return {
        "structured_text_analysis": analyze_report_text(report_text) if report_text else None,
        "multiclass_result": case.get("image") or {},
        "yolo_detection": case.get("yolo") or {},
        "quality": case.get("quality") or {},
    }


def evaluate_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for case in cases:
        expected = case.get("expected", {})
        result = fuse_analysis_signals(**build_inputs(case))
        checks = {
            "risk_level": result.get("risk_level") == expected.get("risk_level"),
            "primary_basis": not expected.get("primary_basis") or result.get("primary_basis") == expected.get("primary_basis"),
            "concordance_status": not expected.get("concordance_status")
            or result.get("concordance_status") == expected.get("concordance_status"),
            "confidence": not expected.get("confidence") or result.get("confidence") == expected.get("confidence"),
            "final_scene_contains": _contains(result.get("final_scene"), str(expected.get("final_scene_contains", ""))),
            "conflict_contains": _contains(result.get("conflicts", []), str(expected.get("conflict_contains", ""))),
        }
        row = {
            "id": str(case.get("id", "")),
            "title": str(case.get("title", "")),
            "expected_risk": expected.get("risk_level", ""),
            "actual_risk": result.get("risk_level", ""),
            "expected_primary_basis": expected.get("primary_basis", ""),
            "actual_primary_basis": result.get("primary_basis", ""),
            "expected_concordance": expected.get("concordance_status", ""),
            "actual_concordance": result.get("concordance_status", ""),
            "actual_scene": result.get("final_scene", ""),
            "actual_priority": result.get("review_priority", ""),
            "conflicts": "；".join(str(item) for item in result.get("conflicts", [])),
            "passed": all(checks.values()),
            "failed_checks": "、".join(key for key, ok in checks.items() if not ok),
        }
        rows.append(row)

    total = len(rows)
    passed = sum(1 for row in rows if row["passed"])
    unique_concordance = sorted({str(row["actual_concordance"]) for row in rows if row["actual_concordance"]})
    unique_primary_basis = sorted({str(row["actual_primary_basis"]) for row in rows if row["actual_primary_basis"]})
    failure_reasons: list[str] = []
    if passed != total:
        failure_reasons.append(f"融合决策不匹配：{total - passed} 个样例未通过。")
    if "图文不一致，需医生复核" not in unique_concordance:
        failure_reasons.append("未覆盖图文冲突场景。")
    if "资料不足" not in unique_concordance:
        failure_reasons.append("未覆盖资料不足场景。")
    if "报告OCR/手动文字" not in unique_primary_basis or "图像模型/YOLO" not in unique_primary_basis:
        failure_reasons.append("未同时覆盖报告优先和图像优先路径。")

    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "acceptance": {
            "passed": not failure_reasons,
            "failure_reasons": failure_reasons,
        },
        "unique_concordance": unique_concordance,
        "unique_primary_basis": unique_primary_basis,
        "rows": rows,
        "notice": "本评估使用脱敏合成融合样例，只验证决策链路，不代表真实临床准确率。",
    }


def write_csv(rows: list[dict[str, Any]], path: str | Path) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "id",
        "title",
        "expected_risk",
        "actual_risk",
        "expected_primary_basis",
        "actual_primary_basis",
        "expected_concordance",
        "actual_concordance",
        "actual_scene",
        "actual_priority",
        "conflicts",
        "passed",
        "failed_checks",
    ]
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})


def build_markdown_report(metrics: dict[str, Any]) -> str:
    lines = [
        "# 图像与报告融合决策验收报告",
        "",
        f"- 验收结论：{'通过' if metrics['acceptance']['passed'] else '未通过'}",
        f"- 样例总数：{metrics['total']}",
        f"- 通过样例：{metrics['passed']}",
        f"- 失败样例：{metrics['failed']}",
        f"- 一致性状态覆盖：{'、'.join(metrics['unique_concordance'])}",
        f"- 主依据覆盖：{'、'.join(metrics['unique_primary_basis'])}",
        "",
        "> 本评估使用脱敏合成融合样例，只验证决策链路，不代表真实临床准确率。",
    ]
    if metrics["acceptance"]["failure_reasons"]:
        lines.extend(["", "## 未通过原因"])
        for reason in metrics["acceptance"]["failure_reasons"]:
            lines.append(f"- {reason}")
    lines.extend(["", "## 样例明细", ""])
    lines.append("| 样例 | 风险 | 主依据 | 图文一致性 | 通过 | 失败项 |")
    lines.append("|---|---|---|---|---|---|")
    for row in metrics["rows"]:
        lines.append(
            "| {id} | {risk} | {basis} | {concordance} | {passed} | {failed} |".format(
                id=row["id"],
                risk=row["actual_risk"],
                basis=row["actual_primary_basis"],
                concordance=row["actual_concordance"],
                passed="是" if row["passed"] else "否",
                failed=row["failed_checks"] or "-",
            )
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="验收图像、OCR报告、YOLO和质量门控的融合决策")
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--json", default=str(DEFAULT_JSON))
    parser.add_argument("--csv", default=str(DEFAULT_CSV))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()

    payload = load_cases(args.cases)
    metrics = evaluate_cases(payload["cases"])
    metrics["case_version"] = payload.get("version", "")
    metrics["case_source"] = str(Path(args.cases).resolve())

    json_out = Path(args.json)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    write_csv(metrics["rows"], args.csv)
    report_out = Path(args.report)
    report_out.parent.mkdir(parents=True, exist_ok=True)
    report_out.write_text(build_markdown_report(metrics), encoding="utf-8")

    print(json.dumps({"passed": metrics["acceptance"]["passed"], "json": str(json_out), "report": str(report_out)}, ensure_ascii=False, indent=2))
    return 0 if metrics["acceptance"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
