"""Evaluate the optional image quality/material classifier on a labelled folder.

The quality model guards the clinical pipeline: report sheets, low-quality
frames and non-endoscopy images should be rejected before YOLO or disease
classification runs. This evaluator makes that gate measurable.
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
from src.model_readiness import (
    QUALITY_REJECT_LABEL_IDS,
    REQUIRED_QUALITY_LABEL_IDS,
    assess_quality_model_readiness,
)
from src.quality_detector import classify_image_quality


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
DEFAULT_SCOPE_NOTE = "quality_external_test_not_doctor_confirmed"


def iter_images(root: Path):
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS:
            yield path


def dataset_label_folders(root: Path) -> list[str]:
    if not root.exists():
        return []
    return sorted(path.name for path in root.iterdir() if path.is_dir() and not path.name.startswith("."))


def validate_quality_dataset_contract(labels: list[str], *, allow_pilot_labels: bool = False) -> dict[str, Any]:
    expected = list(REQUIRED_QUALITY_LABEL_IDS)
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


def labels_from_rows(rows: list[dict[str, Any]], available_rows: list[dict[str, Any]], *, formal_labels: bool = True) -> list[str]:
    if formal_labels:
        return list(REQUIRED_QUALITY_LABEL_IDS)
    observed = {str(row.get("expected", "")) for row in rows if row.get("expected")}
    observed.update(str(row.get("predicted", "")) for row in available_rows if row.get("predicted"))
    labels = [label for label in REQUIRED_QUALITY_LABEL_IDS if label in observed]
    labels.extend(sorted(label for label in observed if label not in labels))
    return labels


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
        if value:
            counts[value] = counts.get(value, 0) + 1
    return counts


def row_is_evaluable(row: dict[str, Any], index: dict[str, int]) -> bool:
    return bool(row.get("available")) and str(row.get("expected", "")) in index and str(row.get("predicted", "")) in index


def _extra_quality_metrics(labels: list[str], metrics: dict[str, Any]) -> dict[str, float | None]:
    per_class = metrics.get("per_class") if isinstance(metrics.get("per_class"), dict) else {}
    reject_recalls = [
        float(per_class[label]["recall"])
        for label in labels
        if label in QUALITY_REJECT_LABEL_IDS and isinstance(per_class.get(label), dict)
    ]
    clear_precision = None
    if isinstance(per_class.get("clear_endoscopy"), dict):
        clear_precision = float(per_class["clear_endoscopy"]["precision"])
    return {
        "rejection_recall_min": round(min(reject_recalls), 4) if reject_recalls else None,
        "rejection_recall_mean": round(sum(reject_recalls) / len(reject_recalls), 4) if reject_recalls else None,
        "clear_endoscopy_precision": round(clear_precision, 4) if clear_precision is not None else None,
    }


def build_metrics(
    rows: list[dict[str, Any]],
    *,
    labels: list[str] | None = None,
    dataset_contract: dict[str, Any] | None = None,
    scope_note: str = DEFAULT_SCOPE_NOTE,
) -> dict[str, Any]:
    labels = labels or list(REQUIRED_QUALITY_LABEL_IDS)
    index = {label: idx for idx, label in enumerate(labels)}
    available_rows = [row for row in rows if row.get("available")]
    evaluable_rows = [row for row in rows if row_is_evaluable(row, index)]
    unavailable_rows = [row for row in rows if not row.get("available")]
    unknown_prediction_rows = [
        row for row in available_rows if str(row.get("predicted", "")) not in index or str(row.get("expected", "")) not in index
    ]

    targets = [index[str(row["expected"])] for row in evaluable_rows]
    predictions = [index[str(row["predicted"])] for row in evaluable_rows]
    computed = compute_multiclass_metrics(labels, targets, predictions, low_quality_label="low_quality")
    quality_extra = _extra_quality_metrics(labels, computed)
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
        **quality_extra,
        "labels": labels,
        "per_class": computed["per_class"],
        "confusion_matrix": computed["confusion_matrix"],
        "scope_note": scope_note,
        "dataset_contract": dataset_contract or {},
        "note": "质量模型指标只统计可评估样本；不可用样本会进入验收失败原因。",
    }
    readiness = assess_quality_model_readiness(metrics)
    if metrics["images"] <= 0:
        readiness = {
            **readiness,
            "status": "待补测试集",
            "passed": False,
            "summary": "尚未发现可评估图片，请先补充报告单、低质量图、非内镜图和清晰内镜图测试样本。",
        }
    metrics["readiness"] = readiness
    metrics["acceptance"] = build_acceptance(metrics, readiness)
    return metrics


def build_acceptance(metrics: dict[str, Any], readiness: dict[str, Any]) -> dict[str, Any]:
    contract = metrics.get("dataset_contract") if isinstance(metrics.get("dataset_contract"), dict) else {}
    reasons: list[str] = []
    if not contract.get("formal_passed", False):
        reasons.append("测试集标签目录未满足正式4类质量合同。")
    if metrics.get("images", 0) <= 0:
        reasons.append("未发现可评估图片。")
    if metrics.get("unavailable", 0) > 0:
        reasons.append(f"存在 {metrics.get('unavailable')} 张图片质量推理不可用。")
    if metrics.get("unknown_prediction_count", 0) > 0:
        reasons.append(f"存在 {metrics.get('unknown_prediction_count')} 条未知质量标签预测。")
    if not readiness.get("passed", False):
        reasons.append(f"质量模型未通过准入：{readiness.get('status', '未知状态')}。")
    return {
        "passed": not reasons,
        "decision": "通过，可进入材料门控受控验证" if not reasons else "未通过，不能作为正式质量门控模型接入",
        "failure_reasons": reasons,
    }


def important_failure_rows(rows: list[dict[str, Any]], limit: int = 30) -> list[dict[str, Any]]:
    failures = [row for row in rows if (not row.get("available")) or (row.get("expected") != row.get("predicted"))]
    reject_failures = [row for row in failures if str(row.get("expected", "")) in QUALITY_REJECT_LABEL_IDS]
    other_failures = [row for row in failures if row not in reject_failures]
    return (reject_failures + other_failures)[:limit]


def build_markdown_report(metrics: dict[str, Any], rows: list[dict[str, Any]], *, data_root: Path) -> str:
    acceptance = metrics.get("acceptance", {})
    readiness = metrics.get("readiness", {})
    contract = metrics.get("dataset_contract", {})
    lines = [
        "# 图片质量/材料类型模型评估报告",
        "",
        "## 结论",
        f"- 验收结论：{acceptance.get('decision', '未知')}",
        f"- 准入状态：{readiness.get('status', '未知')}",
        f"- 测试目录：{data_root}",
        f"- 图片总数：{metrics.get('images', 0)}",
        f"- 推理可用：{metrics.get('available', 0)} / {metrics.get('images', 0)}，覆盖率 {metrics.get('inference_coverage', 0.0):.4f}",
        f"- 准确率：{metrics.get('accuracy', 0.0):.4f}",
        f"- 拒识类最小召回率：{metrics.get('rejection_recall_min')}",
        f"- 清晰内镜图精确率：{metrics.get('clear_endoscopy_precision')}",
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
            f"- 是否严格4类：{contract.get('exact', False)}",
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
    lines.extend(["", "## 安全说明", "本报告只用于质量门控模型准入和医生复核流程，不能替代医生诊断。"])
    return "\n".join(lines) + "\n"


def write_rows_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = ["image", "expected", "predicted", "confidence", "available", "source", "reason", "route"]
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in columns})


def write_evaluation_outputs(
    *,
    json_path: Path,
    csv_path: Path,
    report_path: Path,
    metrics: dict[str, Any],
    rows: list[dict[str, Any]],
    data_root: Path,
) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    write_rows_csv(csv_path, rows)
    report_path.write_text(build_markdown_report(metrics, rows, data_root=data_root), encoding="utf-8")


def print_summary(metrics: dict[str, Any], *, json_path: Path, csv_path: Path, report_path: Path) -> None:
    print(
        json.dumps(
            {
                "passed": metrics["acceptance"]["passed"],
                "decision": metrics["acceptance"]["decision"],
                "images": metrics["images"],
                "available": metrics["available"],
                "json": str(json_path),
                "csv": str(csv_path),
                "report": str(report_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="评估图片质量/材料类型模型")
    parser.add_argument("--data", default=str(ROOT / "datasets" / "endoscopy_quality" / "test"), help="按质量标签分文件夹的测试目录")
    parser.add_argument("--json", default=str(ROOT / "outputs" / "quality_eval.metrics.json"), help="输出JSON指标")
    parser.add_argument("--csv", default=str(ROOT / "outputs" / "quality_eval.csv"), help="输出逐图CSV")
    parser.add_argument("--report", default=str(ROOT / "outputs" / "quality_eval_report.md"), help="输出Markdown报告")
    parser.add_argument("--allow-pilot-labels", action="store_true", help="允许非正式标签目录参与试验评估，但正式合同仍失败")
    parser.add_argument("--scope-note", default=DEFAULT_SCOPE_NOTE, help="评估数据来源说明")
    args = parser.parse_args()

    data_root = Path(args.data)
    json_path = Path(args.json)
    csv_path = Path(args.csv)
    report_path = Path(args.report)
    label_folders = dataset_label_folders(data_root)
    contract = validate_quality_dataset_contract(label_folders, allow_pilot_labels=args.allow_pilot_labels)
    if not contract["evaluation_allowed"]:
        metrics = build_metrics(
            [],
            labels=list(REQUIRED_QUALITY_LABEL_IDS),
            dataset_contract=contract,
            scope_note=args.scope_note,
        )
        contract_reason = (
            "测试集标签目录不符合质量模型评估要求。需要4类："
            + ", ".join(REQUIRED_QUALITY_LABEL_IDS)
            + "；当前："
            + (", ".join(label_folders) or "无")
        )
        metrics["acceptance"]["failure_reasons"] = [
            contract_reason,
            *metrics["acceptance"].get("failure_reasons", []),
        ]
        metrics["contract_error"] = contract_reason
        write_evaluation_outputs(
            json_path=json_path,
            csv_path=csv_path,
            report_path=report_path,
            metrics=metrics,
            rows=[],
            data_root=data_root,
        )
        print_summary(metrics, json_path=json_path, csv_path=csv_path, report_path=report_path)
        return 1

    rows: list[dict[str, Any]] = []
    for image_path in iter_images(data_root):
        expected = expected_label_for_image(data_root, image_path, label_folders)
        try:
            result = classify_image_quality(image_path.read_bytes(), image_path.name)
            rows.append(
                {
                    "image": str(image_path.relative_to(data_root)),
                    "expected": expected,
                    "predicted": result.get("label_id", ""),
                    "confidence": result.get("confidence", 0.0),
                    "available": bool(result.get("available", False)),
                    "source": result.get("source", ""),
                    "reason": result.get("reason", ""),
                    "route": result.get("analysis_route", ""),
                }
            )
        except Exception as exc:
            rows.append(
                {
                    "image": str(image_path.relative_to(data_root)),
                    "expected": expected,
                    "predicted": "",
                    "confidence": 0.0,
                    "available": False,
                    "source": "exception",
                    "reason": str(exc),
                    "route": "",
                }
            )

    available_rows = [row for row in rows if row.get("available")]
    labels = labels_from_rows(rows, available_rows, formal_labels=not args.allow_pilot_labels)
    if not labels:
        labels = list(REQUIRED_QUALITY_LABEL_IDS) if not args.allow_pilot_labels else label_folders
    metrics = build_metrics(
        rows,
        labels=labels,
        dataset_contract=contract,
        scope_note=args.scope_note,
    )
    write_evaluation_outputs(
        json_path=json_path,
        csv_path=csv_path,
        report_path=report_path,
        metrics=metrics,
        rows=rows,
        data_root=data_root,
    )
    print_summary(metrics, json_path=json_path, csv_path=csv_path, report_path=report_path)
    return 0 if metrics["acceptance"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
