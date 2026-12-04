"""Evaluate OCR report rules against synthetic Chinese report cases."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SOFTWARE_ROOT = ROOT / "EndoscopyAI_Software"
if str(SOFTWARE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOFTWARE_ROOT))

from core.rule_engine import parse_report_text


DEFAULT_CASES = ROOT / "rules" / "report_rule_eval_cases.json"
DEFAULT_NOISE_CASES = ROOT / "rules" / "report_rule_ocr_noise_cases.json"
DEFAULT_SAME_SCENE_CASES = ROOT / "rules" / "report_rule_same_scene_cases.json"
DEFAULT_EXTENDED_SCENARIO_CASES = ROOT / "rules" / "report_rule_extended_scenario_cases.json"
DEFAULT_JSON = ROOT / "outputs" / "report_rule_eval.metrics.json"
DEFAULT_CSV = ROOT / "outputs" / "report_rule_eval.csv"
DEFAULT_REPORT = ROOT / "outputs" / "report_rule_eval_report.md"

ENGINE_LEGACY = "legacy_ocr_report"
ENGINE_DESKTOP = "desktop_core_rule_engine"
ENGINE_ENTRYPOINTS = {
    ENGINE_LEGACY: "src.ocr_report.analyze_report_text",
    ENGINE_DESKTOP: "core.rule_engine.parse_report_text",
}
REQUIRED_BUILTIN_ENGINE_COUNTS = {
    ENGINE_LEGACY: 28,
    ENGINE_DESKTOP: 51,
}
SOURCE_ENGINES = {
    DEFAULT_CASES.name: ENGINE_LEGACY,
    DEFAULT_NOISE_CASES.name: ENGINE_LEGACY,
    DEFAULT_SAME_SCENE_CASES.name: ENGINE_DESKTOP,
    DEFAULT_EXTENDED_SCENARIO_CASES.name: ENGINE_DESKTOP,
}


def _analyze_case(case: dict[str, Any]) -> dict[str, Any]:
    engine = str(case.get("engine") or ENGINE_LEGACY)
    if engine == ENGINE_DESKTOP:
        return parse_report_text(case.get("text", ""))
    if engine == ENGINE_LEGACY:
        from src.ocr_report import analyze_report_text

        return analyze_report_text(case.get("text", ""))
    raise ValueError(f"未知规则引擎：{engine}")


def load_cases(path: str | Path | None = None) -> dict[str, Any]:
    sources = [Path(path)] if path else [
        DEFAULT_CASES,
        DEFAULT_NOISE_CASES,
        DEFAULT_SAME_SCENE_CASES,
        DEFAULT_EXTENDED_SCENARIO_CASES,
    ]
    payload: dict[str, Any] = {
        "version": "builtin",
        "description": "脱敏合成内镜报告规则验收样例。",
        "sources": [str(source) for source in sources],
        "source_engines": [],
        "cases": [],
    }
    for source in sources:
        if not source.exists():
            raise FileNotFoundError(source)
        data = json.loads(source.read_text(encoding="utf-8"))
        source_engine = str(data.get("engine") or SOURCE_ENGINES.get(source.name) or ENGINE_LEGACY)
        if source_engine not in ENGINE_ENTRYPOINTS:
            raise ValueError(f"样例文件声明了未知规则引擎：{source_engine} ({source})")
        payload["source_engines"].append(
            {
                "source": str(source),
                "engine": source_engine,
                "entrypoint": ENGINE_ENTRYPOINTS[source_engine],
            }
        )
        for case in data.get("cases", []):
            row = dict(case)
            declared_engine = str(row.get("engine") or source_engine)
            if declared_engine != source_engine:
                raise ValueError(
                    f"样例 {row.get('id', '<missing-id>')!r} 的引擎 {declared_engine!r} "
                    f"与来源文件声明 {source_engine!r} 不一致：{source}"
                )
            row.setdefault("source_file", source.name)
            row.setdefault("group", source.stem)
            row["engine"] = source_engine
            row.setdefault("engine_entrypoint", ENGINE_ENTRYPOINTS[source_engine])
            payload["cases"].append(row)
    cases = payload.get("cases", [])
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"报告规则验收样例为空：{sources}")
    case_ids = [str(case.get("id", "")).strip() for case in cases]
    if any(not case_id for case_id in case_ids):
        raise ValueError("报告规则验收样例存在空 id")
    duplicate_ids = sorted({case_id for case_id in case_ids if case_ids.count(case_id) > 1})
    if duplicate_ids:
        raise ValueError(f"报告规则验收样例 id 重复：{duplicate_ids}")
    return payload


def advice_signature_payload(analysis: dict[str, Any]) -> dict[str, Any]:
    """Return real structure, risk and advice without identifiers or source text."""
    advice = analysis.get("advice_sections", {})
    fact_fields = (
        "location", "max_size_mm", "count_type", "count_value", "count_descriptor",
        "disposition", "pathology_status", "polarity",
    )
    facts = [
        {key: fact.get(key) for key in fact_fields if fact.get(key) is not None}
        for fact in analysis.get("clinical_facts", []) or []
        if isinstance(fact, dict)
    ]
    risk = analysis.get("risk_profile") or {"level": analysis.get("risk_level", "")}
    risk_fields = ("code", "level", "status", "pathology_status", "factors", "structure")
    return {
        "clinical_structure": facts,
        "risk": {key: risk.get(key) for key in risk_fields if key in risk},
        "advice": {
            key: advice.get(key, []) or []
            for key in ("attention", "medication", "procedure", "followup", "suggestions")
        },
    }


def advice_signature(analysis: dict[str, Any]) -> str:
    serialized = json.dumps(
        advice_signature_payload(analysis), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha1(serialized.encode("utf-8")).hexdigest()[:12]


def _resolve_path(value: Any, path: str) -> list[Any]:
    values = [value]
    for part in path.split(".") if path else []:
        resolved: list[Any] = []
        for current in values:
            if part == "*":
                if isinstance(current, dict):
                    resolved.extend(current.values())
                elif isinstance(current, list):
                    resolved.extend(current)
            elif isinstance(current, dict) and part in current:
                resolved.append(current[part])
            elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
                resolved.append(current[int(part)])
        values = resolved
    return values


def _scalars(value: Any) -> list[Any]:
    if isinstance(value, dict):
        result: list[Any] = []
        for item in value.values():
            result.extend(_scalars(item))
        return result
    if isinstance(value, list):
        result = []
        for item in value:
            result.extend(_scalars(item))
        return result
    return [value]


def _assertion_matches(analysis: dict[str, Any], assertion: Any) -> tuple[bool, str]:
    if isinstance(assertion, str):
        haystack = json.dumps(analysis, ensure_ascii=False, sort_keys=True)
        return assertion in haystack, f"输出包含 {assertion!r}"
    if not isinstance(assertion, dict):
        return False, f"无效断言 {assertion!r}"

    path = str(assertion.get("path", ""))
    values: list[Any] = []
    for value in _resolve_path(analysis, path):
        values.extend(_scalars(value))
    if "equals" in assertion:
        expected = assertion["equals"]
        return any(value == expected for value in values), f"{path} 等于 {expected!r}"
    if "one_of" in assertion:
        expected_values = assertion["one_of"]
        if not isinstance(expected_values, list):
            return False, f"无效 one_of 断言：{path}"
        return any(value in expected_values for value in values), f"{path} 属于 {expected_values!r}"
    if "contains" in assertion:
        expected = str(assertion["contains"])
        return any(expected in str(value) for value in values), f"{path} 包含 {expected!r}"
    return False, f"无效断言（缺少 equals/one_of/contains）：{path or '<root>'}"


def _evaluate_assertions(
    analysis: dict[str, Any], assertions: Any, forbidden: bool
) -> tuple[bool, list[str]]:
    if assertions is None:
        return True, []
    if isinstance(assertions, (str, dict)):
        assertions = [assertions]
    if not isinstance(assertions, list):
        return False, [f"{'forbidden' if forbidden else 'expected'} 必须是断言列表"]

    failures: list[str] = []
    for assertion in assertions:
        matched, description = _assertion_matches(analysis, assertion)
        if forbidden and matched:
            failures.append(f"命中禁止项：{description}")
        elif not forbidden and not matched:
            failures.append(f"未满足期望项：{description}")
    return not failures, failures


def evaluate_cases(
    cases: list[dict[str, Any]],
    required_engine_counts: dict[str, int] | None = None,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    signatures: dict[str, list[str]] = {}
    for case in cases:
        engine = str(case.get("engine") or ENGINE_LEGACY)
        analysis = _analyze_case(case)
        scene = analysis.get("scene", {})
        advice = analysis.get("advice_sections", {})
        expected_scene = str(case.get("expected_scene", ""))
        expected_risk = str(case.get("expected_risk", ""))
        predicted_scene = str(scene.get("id", ""))
        predicted_risk = str(analysis.get("risk_level", ""))
        signature = advice_signature(analysis)
        signatures.setdefault(signature, []).append(str(case.get("id", "")))

        scene_passed = not expected_scene or predicted_scene == expected_scene
        risk_passed = not expected_risk or predicted_risk == expected_risk
        expected_passed, expected_failures = _evaluate_assertions(analysis, case.get("expected"), False)
        forbidden_passed, forbidden_failures = _evaluate_assertions(analysis, case.get("forbidden"), True)
        failure_reasons: list[str] = []
        if not scene_passed:
            failure_reasons.append(f"场景期望 {expected_scene!r}，实际 {predicted_scene!r}")
        if not risk_passed:
            failure_reasons.append(f"风险期望 {expected_risk!r}，实际 {predicted_risk!r}")
        failure_reasons.extend(expected_failures)
        failure_reasons.extend(forbidden_failures)

        row = {
            "id": str(case.get("id", "")),
            "title": str(case.get("title", "")),
            "engine": engine,
            "engine_entrypoint": str(case.get("engine_entrypoint") or ENGINE_ENTRYPOINTS[engine]),
            "group": str(case.get("group", case.get("source_file", "ungrouped"))),
            "source_file": str(case.get("source_file", "")),
            "expected_scene": expected_scene,
            "predicted_scene": predicted_scene,
            "scene_passed": scene_passed,
            "expected_risk": expected_risk,
            "predicted_risk": predicted_risk,
            "risk_passed": risk_passed,
            "expected_passed": expected_passed,
            "forbidden_passed": forbidden_passed,
            "matched_keywords": "、".join(scene.get("matched_keywords", []) or []),
            "top_rule": (analysis.get("matches") or [{}])[0].get("id", "") if analysis.get("matches") else "",
            "first_attention": (advice.get("attention") or [""])[0],
            "first_medication": (advice.get("medication") or [""])[0],
            "first_procedure": (advice.get("procedure") or [""])[0],
            "advice_signature": signature,
            "failure_reasons": failure_reasons,
            "min_unique_signatures": int(case.get("min_unique_signatures", 0) or 0),
        }
        row["passed"] = not failure_reasons
        rows.append(row)

    group_metrics: dict[str, dict[str, Any]] = {}
    for row in rows:
        group = group_metrics.setdefault(
            row["group"],
            {
                "engine": row["engine"],
                "engine_entrypoint": row["engine_entrypoint"],
                "total": 0,
                "passed": 0,
                "failed": 0,
                "failure_reasons": [],
                "case_failures": {},
            },
        )
        if group["engine"] != row["engine"]:
            raise ValueError(f"分组 {row['group']!r} 混用了多个规则引擎")
        group["total"] += 1
        if row["passed"]:
            group["passed"] += 1
        else:
            group["failed"] += 1
            group["case_failures"][row["id"]] = row["failure_reasons"]

    for group_name, group in group_metrics.items():
        group_rows = [row for row in rows if row["group"] == group_name]
        unique = len({row["advice_signature"] for row in group_rows})
        required = max((row["min_unique_signatures"] for row in group_rows), default=0)
        group["unique_advice_signatures"] = unique
        group["min_unique_advice_signatures"] = required
        if required and unique < required:
            group["failure_reasons"].append(
                f"建议差异化不足：唯一行为签名 {unique}/{group['total']}，要求不少于 {required}"
            )
        if group["failed"]:
            group["failure_reasons"].append(f"{group['failed']} 个样例断言未通过")
        group["pass_rate"] = group["passed"] / group["total"] if group["total"] else 0.0
        group["passed_acceptance"] = not group["failure_reasons"]

    total = len(rows)
    passed = sum(1 for row in rows if row["passed"])
    unique_scenes = sorted({row["predicted_scene"] for row in rows if row["predicted_scene"]})
    unique_expected_scenes = sorted({row["expected_scene"] for row in rows if row["expected_scene"]})
    unique_risks = sorted({row["predicted_risk"] for row in rows if row["predicted_risk"]})
    unique_advice_signatures = len(signatures)
    duplicate_advice_groups = {signature: ids for signature, ids in signatures.items() if len(ids) > 1}
    min_unique_signatures = max(1, int(len(unique_expected_scenes) * 0.80))
    failure_reasons: list[str] = []
    if passed != total:
        failure_reasons.append(f"样例断言不匹配：{total - passed} 个样例未通过")
    if unique_advice_signatures < min_unique_signatures:
        failure_reasons.append(
            f"全局建议差异化不足：唯一行为签名 {unique_advice_signatures}，要求不少于 {min_unique_signatures}"
        )
    for group_name, group in group_metrics.items():
        for reason in group["failure_reasons"]:
            failure_reasons.append(f"组 {group_name}：{reason}")

    engine_metrics: dict[str, dict[str, Any]] = {}
    for engine in sorted({row["engine"] for row in rows}):
        engine_rows = [row for row in rows if row["engine"] == engine]
        engine_group_names = sorted({row["group"] for row in engine_rows})
        engine_failures = [
            reason
            for name in engine_group_names
            for reason in group_metrics[name]["failure_reasons"]
        ]
        engine_passed = sum(1 for row in engine_rows if row["passed"])
        engine_metrics[engine] = {
            "entrypoint": ENGINE_ENTRYPOINTS[engine],
            "total": len(engine_rows),
            "passed": engine_passed,
            "failed": len(engine_rows) - engine_passed,
            "pass_rate": engine_passed / len(engine_rows) if engine_rows else 0.0,
            "passed_acceptance": engine_passed == len(engine_rows) and not engine_failures,
            "groups": engine_group_names,
            "unique_scene_count": len({row["predicted_scene"] for row in engine_rows if row["predicted_scene"]}),
            "unique_advice_signatures": len({row["advice_signature"] for row in engine_rows}),
            "failure_reasons": engine_failures,
        }

    required_counts = dict(required_engine_counts or {})
    matrix_failures: list[str] = []
    for engine, expected_total in required_counts.items():
        metric = engine_metrics.get(engine)
        if metric is None:
            matrix_failures.append(f"缺少必需引擎矩阵：{engine}")
            continue
        if metric["total"] != expected_total:
            matrix_failures.append(
                f"引擎 {engine} 样例数错误：实际 {metric['total']}，要求 {expected_total}"
            )
        if not metric["passed_acceptance"]:
            matrix_failures.append(
                f"引擎 {engine} 未独立通过：{metric['passed']}/{metric['total']}"
            )
    unexpected_engines = sorted(set(engine_metrics) - set(required_counts)) if required_counts else []
    if unexpected_engines:
        matrix_failures.append(f"内置矩阵出现未审核引擎：{unexpected_engines}")
    failure_reasons.extend(matrix_failures)

    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "acceptance": {
            "passed": not failure_reasons,
            "failure_reasons": failure_reasons,
            "min_unique_advice_signatures": min_unique_signatures,
        },
        "matrix_contract": {
            "required_engine_counts": required_counts,
            "passed": not matrix_failures,
            "failure_reasons": matrix_failures,
            "policy": "每个必需引擎必须达到固定样例数并独立通过；混合总分不能替代引擎级验收。",
        },
        "groups": group_metrics,
        "engines": engine_metrics,
        "unique_scene_count": len(unique_scenes),
        "unique_scenes": unique_scenes,
        "unique_expected_scene_count": len(unique_expected_scenes),
        "unique_expected_scenes": unique_expected_scenes,
        "unique_risks": unique_risks,
        "unique_advice_signatures": unique_advice_signatures,
        "duplicate_advice_groups": duplicate_advice_groups,
        "rows": rows,
        "notice": (
            "本评估使用脱敏合成报告样例；总计为多引擎矩阵汇总，"
            "各引擎结果已独立列示，不代表同一执行链路或真实临床准确率。"
        ),
    }


def write_csv(rows: list[dict[str, Any]], path: str | Path) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "id", "title", "engine", "engine_entrypoint", "group", "source_file",
        "expected_scene", "predicted_scene", "scene_passed",
        "expected_risk", "predicted_risk", "risk_passed", "expected_passed", "forbidden_passed", "passed",
        "failure_reasons", "matched_keywords", "top_rule", "first_attention", "first_medication",
        "first_procedure", "advice_signature",
    ]
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            values = {key: row.get(key, "") for key in fieldnames}
            values["failure_reasons"] = "；".join(row.get("failure_reasons", []))
            writer.writerow(values)


def build_markdown_report(metrics: dict[str, Any]) -> str:
    lines = [
        "# 报告OCR规则差异化验收报告",
        "",
        f"- 汇总验收结论：{'通过' if metrics['acceptance']['passed'] else '未通过'}",
        f"- 多引擎矩阵总数：{metrics['total']}",
        f"- 通过样例：{metrics['passed']}",
        f"- 失败样例：{metrics['failed']}",
        "",
        f"> 总数是不同引擎矩阵的汇总，不表示 {metrics['total']} 条样例经过同一执行链路。",
        "> 签名只使用临床结构、风险和建议，不包含 case id、scene id 或证据原文。",
        "",
        "## 引擎分账",
        "",
        "| 引擎 | 实际入口 | 通过/总数 | 通过率 | 唯一签名 | 验收 |",
        "|---|---|---:|---:|---:|---|",
    ]
    for name, engine in metrics["engines"].items():
        lines.append(
            f"| {name} | `{engine['entrypoint']}` | {engine['passed']}/{engine['total']} | "
            f"{engine['pass_rate']:.1%} | {engine['unique_advice_signatures']} | "
            f"{'通过' if engine['passed_acceptance'] else '未通过'} |"
        )
    lines.extend([
        "",
        "## 分组通过率",
        "",
        "| 引擎 | 分组 | 通过/总数 | 通过率 | 唯一签名 | 验收 |",
        "|---|---|---:|---:|---:|---|",
    ])
    for name, group in metrics["groups"].items():
        lines.append(
            f"| {group['engine']} | {name} | {group['passed']}/{group['total']} | {group['pass_rate']:.1%} | "
            f"{group['unique_advice_signatures']} | {'通过' if group['passed_acceptance'] else '未通过'} |"
        )
    if metrics["acceptance"]["failure_reasons"]:
        lines.extend(["", "## 未通过原因"])
        for reason in metrics["acceptance"]["failure_reasons"]:
            lines.append(f"- {reason}")
    lines.extend(["", "## 样例明细", ""])
    lines.append("| 引擎 | 分组 | 样例 | 期望场景 | 实际场景 | 期望风险 | 实际风险 | 通过 | 失败原因 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for row in metrics["rows"]:
        reasons = "；".join(row["failure_reasons"]).replace("|", "\\|")
        lines.append(
            f"| {row['engine']} | {row['group']} | {row['id']} | {row['expected_scene']} | {row['predicted_scene']} | "
            f"{row['expected_risk']} | {row['predicted_risk']} | {'是' if row['passed'] else '否'} | {reasons} |"
        )
    return "\n".join(lines)


def print_summary(metrics: dict[str, Any], json_out: Path, report_out: Path) -> None:
    print(f"汇总验收结论：{'通过' if metrics['acceptance']['passed'] else '未通过'}")
    for name, engine in metrics["engines"].items():
        print(
            f"- engine {name} [{engine['entrypoint']}]: "
            f"{engine['passed']}/{engine['total']} ({engine['pass_rate']:.1%})"
        )
    for name, group in metrics["groups"].items():
        print(
            f"  - {group['engine']} / {name}: {group['passed']}/{group['total']} ({group['pass_rate']:.1%}), "
            f"唯一签名 {group['unique_advice_signatures']}"
        )
        for case_id, reasons in group["case_failures"].items():
            for reason in reasons:
                print(f"  - {case_id}: {reason}")
        for reason in group["failure_reasons"]:
            if reason != f"{group['failed']} 个样例断言未通过":
                print(f"  - {reason}")
    print(f"JSON: {json_out}")
    print(f"报告: {report_out}")


def main() -> int:
    parser = argparse.ArgumentParser(description="验收报告OCR规则是否能按不同报告生成差异化建议")
    parser.add_argument("--cases", default=None, help="指定单个样例文件；默认验收全部内置矩阵。")
    parser.add_argument("--json", default=str(DEFAULT_JSON))
    parser.add_argument("--csv", default=str(DEFAULT_CSV))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()

    payload = load_cases(args.cases)
    required_engine_counts = REQUIRED_BUILTIN_ENGINE_COUNTS if args.cases is None else None
    metrics = evaluate_cases(payload["cases"], required_engine_counts=required_engine_counts)
    metrics["case_version"] = payload.get("version", "")
    metrics["case_source"] = str(Path(args.cases).resolve()) if args.cases else "builtin_all_matrices"
    metrics["case_sources"] = payload.get("sources", [])
    metrics["case_source_engines"] = payload.get("source_engines", [])

    json_out = Path(args.json)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    write_csv(metrics["rows"], args.csv)
    report_out = Path(args.report)
    report_out.parent.mkdir(parents=True, exist_ok=True)
    report_out.write_text(build_markdown_report(metrics), encoding="utf-8")
    print_summary(metrics, json_out, report_out)
    return 0 if metrics["acceptance"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
