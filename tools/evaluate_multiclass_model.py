"""Evaluate the endoscopy multi-class classifier on a labelled test folder.

The output is intentionally stricter than a plain accuracy number: it records
unavailable predictions, validates the formal 10-label contract, runs readiness
gates, and writes a short Chinese validation report for model intake review.
"""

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

from src.classification_metrics import compute_multiclass_metrics
from src.model_readiness import HIGH_RISK_LABEL_IDS, REQUIRED_LABEL_IDS, assess_multiclass_readiness
from src.multiclass_detector import classify_endoscopy_image


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
DEFAULT_SCOPE_NOTE = "pilot_external_test_not_doctor_confirmed"


def iter_images(root: Path):
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS:
            yield path


def dataset_label_folders(root: Path) -> list[str]:
    if not root.exists():
        return []
    return sorted(path.name for path in root.iterdir() if path.is_dir() and not path.name.startswith("."))


def validate_dataset_label_contract(labels: list[str], *, allow_pilot_labels: bool = False) -> dict[str, Any]:
    expected = list(REQUIRED_LABEL_IDS)
    present = set(labels)
    required = set(expected)
    missing = [label for label in expected if label not in present]
    extra = [label for label in labels if label not in required]
    exact = not missing and not extra and len(labels) == len(expected)
    return {
        "passed": exact,
        "formal_passed": exact,
        "evaluation_allowed": bool(labels) and (exact or allow_pilot_labels),
        "exact": exact,
        "allow_pilot_labels": allow_pilot_labels,
        "labels": labels,
        "required_labels": expected,
        "missing_labels": missing,
        "extra_labels": extra,
    }


def labels_from_rows(
    rows: list[dict[str, Any]],
    available_rows: list[dict[str, Any]],
    *,
    formal_labels: bool = True,
) -> list[str]:
    if formal_labels:
        return list(REQUIRED_LABEL_IDS)
    observed_labels = {str(row["expected"]) for row in rows if row.get("expected")}
    observed_labels.update(str(row["predicted"]) for row in available_rows if row.get("predicted"))
    labels = [label for label in REQUIRED_LABEL_IDS if label in observed_labels]
    labels.extend(sorted(label for label in observed_labels if label not in labels))
    return labels


def row_is_evaluable(row: dict[str, Any], index: dict[str, int]) -> bool:
    return bool(row.get("available")) and str(row.get("expected", "")) in index and str(row.get("predicted", "")) in index


def expected_label_for_image(root: Path, image_path: Path, label_folders: list[str]) -> str:
    try:
        parts = image_path.relative_to(root).parts
    except ValueError:
        return image_path.parent.name
    folder_set = set(label_folders)
    for part in parts[:-1]:
        if part in folder_set:
            return part
    return image_path.parent.name


def count_by(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        value = str(row.get(key, "") or "")
        if not value:
            continue
        counts[value] = counts.get(value, 0) + 1
    return counts


def build_metrics(
    rows: list[dict[str, Any]],
    *,
    labels: list[str] | None = None,
    dataset_contract: dict[str, Any] | None = None,
    scope_note: str = DEFAULT_SCOPE_NOTE,
) -> dict[str, Any]:
    labels = labels or list(REQUIRED_LABEL_IDS)
    index = {label: idx for idx, label in enumerate(labels)}
    available_rows = [row for row in rows if row.get("available")]
    evaluable_rows = [row for row in rows if row_is_evaluable(row, index)]
    unavailable_rows = [row for row in rows if not row.get("available")]
    unknown_prediction_rows = [
        row for row in available_rows if str(row.get("predicted", "")) not in index or str(row.get("expected", "")) not in index
    ]

    targets = [index[str(row["expected"])] for row in evaluable_rows]
    predictions = [index[str(row["predicted"])] for row in evaluable_rows]
    computed = compute_multiclass_metrics(labels, targets, predictions, high_risk_labels=HIGH_RISK_LABEL_IDS)
    coverage = len(available_rows) / len(rows) if rows else 0.0
    metrics = {
        "images": len(rows),
        "available": len(available_rows),
        "unavailable": len(unavailable_rows),
        "evaluable": len(evaluable_rows),
        "inference_coverage": round(coverage, 4),
        "expected_by_class": count_by(rows, "expected"),
        "predicted_by_class": count_by(available_rows, "predicted"),
        "unavailable_by_class": count_by(unavailable_rows, "expected"),
        "unknown_prediction_count": len(unknown_prediction_rows),
        "unknown_predictions": [
            {
                "image": row.get("image", ""),
                "expected": row.get("expected", ""),
                "predicted": row.get("predicted", ""),
                "reason": row.get("reason", ""),
            }
            for row in unknown_prediction_rows[:50]
        ],
        "accuracy": computed["accuracy"],
        "balanced_accuracy": computed["balanced_accuracy"],
        "high_risk_recall_min": computed["high_risk_recall_min"],
        "high_risk_recall_mean": computed["high_risk_recall_mean"],
        "low_quality_recall": computed["low_quality_recall"],
        "labels": labels,
        "per_class": computed["per_class"],
        "confusion_matrix": computed["confusion_matrix"],
        "scope_note": scope_note,
        "dataset_contract": dataset_contract or {},
        "note": "分类指标只统计可评估样本；不可用样本会进入验收失败原因，避免被准确率隐藏。",
    }
    readiness = assess_multiclass_readiness(metrics)
    metrics["readiness"] = readiness
    metrics["acceptance"] = build_acceptance(metrics, readiness)
    return metrics


def build_acceptance(metrics: dict[str, Any], readiness: dict[str, Any]) -> dict[str, Any]:
    contract = metrics.get("dataset_contract") if isinstance(metrics.get("dataset_contract"), dict) else {}
    reasons: list[str] = []
    if not contract.get("formal_passed", False):
        reasons.append("测试集标签目录未满足正式10类合同。")
    if metrics.get("images", 0) <= 0:
        reasons.append("未发现可评估图片。")
    if metrics.get("unavailable", 0) > 0:
        reasons.append(f"存在 {metrics.get('unavailable')} 张图片推理不可用。")
    if metrics.get("unknown_prediction_count", 0) > 0:
        reasons.append(f"存在 {metrics.get('unknown_prediction_count')} 条未知标签预测。")
    if not readiness.get("passed", False):
        reasons.append(f"模型未通过准入：{readiness.get('status', '未知状态')}。")
    return {
        "passed": not reasons,
        "decision": "通过，可进入医生复核验证" if not reasons else "未通过，不能作为正式模型接入",
        "failure_reasons": reasons,
    }


def important_failure_rows(rows: list[dict[str, Any]], limit: int = 30) -> list[dict[str, Any]]:
    failures = [row for row in rows if (not row.get("available")) or (row.get("expected") != row.get("predicted"))]
    high_risk = [row for row in failures if str(row.get("expected", "")) in HIGH_RISK_LABEL_IDS]
    normal = [row for row in failures if row not in high_risk]
    return (high_risk + normal)[:limit]


def build_markdown_report(metrics: dict[str, Any], rows: list[dict[str, Any]], *, data_root: Path) -> str:
    acceptance = metrics.get("acceptance", {})
    readiness = metrics.get("readiness", {})
    contract = metrics.get("dataset_contract", {})
    lines = [
        "# 内镜多病种分类模型评估报告",
        "",
        "## 结论",
        f"- 验收结论：{acceptance.get('decision', '未知')}",
        f"- 准入状态：{readiness.get('status', '未知')}",
        f"- 测试目录：{data_root}",
        f"- 图片总数：{metrics.get('images', 0)}",
        f"- 推理可用：{metrics.get('available', 0)} / {metrics.get('images', 0)}，覆盖率 {metrics.get('inference_coverage', 0.0):.4f}",
        f"- 准确率：{metrics.get('accuracy', 0.0):.4f}",
        f"- 平衡准确率：{metrics.get('balanced_accuracy', 0.0):.4f}",
        f"- 高风险最小召回率：{metrics.get('high_risk_recall_min')}",
        f"- 低质量拒识召回率：{metrics.get('low_quality_recall')}",
        "",
        "## 失败原因",
    ]
    failure_reasons = acceptance.get("failure_reasons") or []
    if failure_reasons:
        lines.extend(f"- {reason}" for reason in failure_reasons)
    else:
        lines.append("- 无。")

    lines.extend(
        [
            "",
            "## 标签合同",
            f"- 是否严格10类：{contract.get('exact', False)}",
            f"- 缺失标签：{', '.join(contract.get('missing_labels', [])) or '无'}",
            f"- 额外标签：{', '.join(contract.get('extra_labels', [])) or '无'}",
            "",
            "## 逐类指标",
            "| 类别 | 测试样本 | 推理不可用 | 可评估支持数 | 召回率 | 精确率 | 特异度 | F1 | 假阴性 | 假阳性 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    per_class = metrics.get("per_class") if isinstance(metrics.get("per_class"), dict) else {}
    expected_by_class = metrics.get("expected_by_class") if isinstance(metrics.get("expected_by_class"), dict) else {}
    unavailable_by_class = metrics.get("unavailable_by_class") if isinstance(metrics.get("unavailable_by_class"), dict) else {}
    for label in metrics.get("labels", []):
        item = per_class.get(label, {})
        lines.append(
            f"| {label} | {expected_by_class.get(label, 0)} | {unavailable_by_class.get(label, 0)} | "
            f"{item.get('support', 0)} | {item.get('recall', 0)} | {item.get('precision', 0)} | "
            f"{item.get('specificity', 0)} | {item.get('f1', 0)} | {item.get('false_negative', 0)} | {item.get('false_positive', 0)} |"
        )

    lines.extend(["", "## 重点失败样本"])
    failures = important_failure_rows(rows)
    if failures:
        for row in failures:
            lines.append(
                f"- {row.get('image', '')}：期望={row.get('expected', '')}，预测={row.get('predicted', '')}，"
                f"可信度={row.get('confidence', 0.0)}，原因={row.get('reason', '')}"
            )
    else:
        lines.append("- 无。")

    lines.extend(
        [
            "",
            "## 安全说明",
            "本报告只用于模型准入和医生复核流程，不能替代医生诊断。",
        ]
    )
    return "\n".join(lines) + "\n"


def write_rows_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "image",
        "expected",
        "predicted",
        "label",
        "confidence",
        "risk_level",
        "available",
        "reason",
        "correct",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def collect_prediction_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    label_folders = dataset_label_folders(root)
    for image_path in iter_images(root):
        expected = expected_label_for_image(root, image_path, label_folders)
        result = classify_endoscopy_image(image_path.read_bytes(), image_path.name)
        predicted = str(result.get("label_id", ""))
        rows.append(
            {
                "image": str(image_path),
                "expected": expected,
                "predicted": predicted,
                "label": result.get("label", ""),
                "confidence": result.get("confidence", 0.0),
                "risk_level": result.get("risk_level", ""),
                "available": bool(result.get("available", False)),
                "reason": result.get("reason", ""),
                "correct": expected == predicted,
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate endoscopy multi-class classifier.")
    parser.add_argument("--data", default="datasets/endoscopy_multiclass/test", help="Test root; class folders are ground truth.")
    parser.add_argument("--csv", default="outputs/multiclass_eval.csv")
    parser.add_argument("--json", default="outputs/multiclass_eval.metrics.json")
    parser.add_argument("--report", default="outputs/multiclass_eval_report.md")
    parser.add_argument("--scope-note", default=DEFAULT_SCOPE_NOTE)
    parser.add_argument("--allow-pilot-labels", action="store_true", help="Allow partial label folders for pilot-only reports.")
    parser.add_argument("--strict", action="store_true", help="Return non-zero exit code if acceptance fails.")
    args = parser.parse_args()

    root = Path(args.data)
    rows = collect_prediction_rows(root)
    dataset_contract = validate_dataset_label_contract(
        dataset_label_folders(root),
        allow_pilot_labels=args.allow_pilot_labels,
    )
    available_rows = [row for row in rows if row["available"]]
    labels = labels_from_rows(rows, available_rows, formal_labels=not args.allow_pilot_labels)
    metrics = build_metrics(rows, labels=labels, dataset_contract=dataset_contract, scope_note=args.scope_note)

    out = Path(args.csv)
    write_rows_csv(out, rows)
    json_path = Path(args.json)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(build_markdown_report(metrics, rows, data_root=root), encoding="utf-8")

    print(f"saved={out}")
    print(f"metrics={json_path}")
    print(f"report={report_path}")
    print(
        "images={images} available={available} coverage={coverage:.4f} accuracy={accuracy:.4f} decision={decision}".format(
            images=metrics["images"],
            available=metrics["available"],
            coverage=metrics["inference_coverage"],
            accuracy=metrics["accuracy"],
            decision=metrics["acceptance"]["decision"],
        )
    )
    return 1 if args.strict and not metrics["acceptance"]["passed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
