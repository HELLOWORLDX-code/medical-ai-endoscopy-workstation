"""Batch validation helpers for local endoscopy image folders."""

from __future__ import annotations

from pathlib import Path
from statistics import mean
from typing import Any, Iterable
from datetime import datetime

from .image_module import assess_image_material, extract_image_descriptors
from .model_readiness import REQUIRED_LABEL_IDS
from .multiclass_detector import classify_endoscopy_image
from .quality_detector import classify_image_quality
from .yolo_detector import detect_endoscopy_lesions, detector_readiness


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
VALIDATION_NOTICE = "本批量验证结果仅用于模型质控、医生复核和比赛展示，不作为独立诊断结论。"
KNOWN_MULTICLASS_LABELS = set(REQUIRED_LABEL_IDS)


def iter_image_files(folder: str | Path, limit: int = 20) -> Iterable[Path]:
    root = Path(folder)
    count = 0
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS:
            yield path
            count += 1
            if count >= limit:
                break


def evaluate_folder(folder: str | Path, mode: str = "默认模式", limit: int = 20) -> list[dict[str, Any]]:
    root = Path(folder)
    if not root.exists():
        return [
            {
                "folder": str(root),
                "image": "",
                "status": "目录不存在",
                "findings": 0,
                "max_confidence": 0.0,
                "risk_summary": "",
                "reason": "目录不存在",
            }
        ]
    image_paths = list(iter_image_files(root, limit))
    rows: list[dict[str, Any]] = []
    if not image_paths:
        rows.append(
            {
                "folder": str(root),
                "image": "",
                "status": "无图片",
                "findings": 0,
                "max_confidence": 0.0,
                "risk_summary": "",
                "reason": "目录下未找到可识别图片",
                "result_image": "",
                "json": "",
            }
        )
        return rows

    readiness = detector_readiness()

    for image_path in image_paths:
        image_bytes = image_path.read_bytes()
        expected_label = image_path.parent.name
        try:
            descriptors = extract_image_descriptors(image_bytes)
            material_gate = assess_image_material(descriptors)
            quality_model = classify_image_quality(
                image_bytes,
                image_path.name,
                descriptors=descriptors,
                material_gate=material_gate,
            )
            if quality_model.get("available") and not quality_model.get("image_model_allowed", True):
                material_gate = {
                    **material_gate,
                    "material_type": quality_model.get("label", material_gate.get("material_type", "未评估")),
                    "analysis_route": quality_model.get("analysis_route", material_gate.get("analysis_route", "未评估")),
                    "image_model_allowed": False,
                    "yolo_allowed": False,
                    "needs_crop": True,
                    "reasons": list(
                        dict.fromkeys(
                            list(quality_model.get("evidence", []))
                            + list(material_gate.get("reasons", []))
                        )
                    ),
                    "suggestions": list(
                        dict.fromkeys(
                            list(quality_model.get("suggestions", []))
                            + list(material_gate.get("suggestions", []))
                        )
                    ),
                }
        except Exception as exc:
            quality_model = {
                "available": False,
                "used_fallback": True,
                "label_id": "non_endoscopy",
                "label": "无法解析",
                "confidence": 0.0,
                "reason": f"图片质量模型未运行：{exc}",
            }
            material_gate = {
                "material_type": "无法解析",
                "analysis_route": "补充资料",
                "image_model_allowed": False,
                "yolo_allowed": False,
                "reasons": [f"图片无法解析：{exc}"],
                "suggestions": ["请换成清晰 JPG/PNG 内镜截图或补充报告文字。"],
            }

        yolo_allowed = bool(material_gate.get("yolo_allowed", True))
        image_model_allowed = bool(material_gate.get("image_model_allowed", True))
        gate_reason = "；".join(str(item) for item in material_gate.get("reasons", [])[:2])
        if not yolo_allowed:
            result = {
                "available": False,
                "findings": [],
                "reason": "质量门控跳过YOLO：" + gate_reason,
                "result_image": "",
                "json": "",
            }
            status = "质量门控跳过"
        elif not readiness.get("available"):
            result = {
                "available": False,
                "findings": [],
                "reason": str(readiness.get("reason", "检测组件不可用")),
                "result_image": "",
                "json": "",
            }
            status = "检测组件不可用"
        else:
            result = detect_endoscopy_lesions(image_bytes, image_path.name, mode)
            status = "完成" if result.get("available") else "降级"

        if image_model_allowed:
            multiclass = classify_endoscopy_image(image_bytes, image_path.name)
        else:
            multiclass = {
                "available": False,
                "label_id": "quality_gate_skipped",
                "label": "质量门控跳过",
                "confidence": 0.0,
                "risk_level": "无法分层",
                "reason": "质量门控跳过多病种分类：" + gate_reason,
            }

        findings = result.get("findings", [])
        max_conf = max((float(item.get("confidence", 0.0)) for item in findings), default=0.0)
        risk_counts: dict[str, int] = {}
        for item in findings:
            risk = str(item.get("risk_level", "待复核"))
            risk_counts[risk] = risk_counts.get(risk, 0) + 1
        rows.append(
            {
                "folder": str(root),
                "image": str(image_path),
                "status": status,
                "findings": len(findings),
                "max_confidence": round(max_conf, 4),
                "risk_summary": "；".join(f"{k}:{v}" for k, v in risk_counts.items()),
                "reason": result.get("reason", ""),
                "result_image": result.get("result_image", ""),
                "json": result.get("json", ""),
                "material_type": material_gate.get("material_type", "未评估"),
                "analysis_route": material_gate.get("analysis_route", "未评估"),
                "image_model_allowed": image_model_allowed,
                "yolo_allowed": yolo_allowed,
                "gate_reason": gate_reason,
                "expected_label": expected_label,
                "multiclass_available": bool(multiclass.get("available")),
                "multiclass_label_id": multiclass.get("label_id", ""),
                "multiclass_label": multiclass.get("label", ""),
                "multiclass_confidence": round(float(multiclass.get("confidence", 0.0)), 4),
                "confidence": round(float(multiclass.get("confidence", 0.0)), 4),
                "multiclass_risk_level": multiclass.get("risk_level", ""),
                "multiclass_correct": expected_label == multiclass.get("label_id", ""),
                "correct": expected_label == multiclass.get("label_id", ""),
                "multiclass_reason": multiclass.get("reason", ""),
                "quality_model_available": bool(quality_model.get("available")),
                "quality_model_label_id": quality_model.get("label_id", ""),
                "quality_model_label": quality_model.get("label", ""),
                "quality_model_confidence": round(float(quality_model.get("confidence", 0.0)), 4),
                "quality_model_source": quality_model.get("source", ""),
            }
        )
    return rows


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok_rows = [row for row in rows if row.get("status") == "完成"]
    image_rows = [row for row in rows if row.get("image")]
    degraded_rows = [row for row in rows if row.get("status") in {"降级", "检测组件不可用"}]
    detected_rows = [row for row in ok_rows if int(row.get("findings", 0)) > 0]
    no_target_rows = [row for row in ok_rows if int(row.get("findings", 0)) == 0]
    confidences = [float(row.get("max_confidence", 0.0)) for row in detected_rows if float(row.get("max_confidence", 0.0)) > 0]
    risk_counts = {"低可信疑似": 0, "中可信疑似": 0, "高可信疑似": 0}
    material_counts: dict[str, int] = {}
    for row in ok_rows:
        for part in str(row.get("risk_summary", "")).split("；"):
            if ":" not in part:
                continue
            key, value = part.split(":", 1)
            if key in risk_counts:
                risk_counts[key] += int(value or 0)
    for row in image_rows:
        material = str(row.get("material_type", "未评估") or "未评估")
        material_counts[material] = material_counts.get(material, 0) + 1
    multiclass_rows = [row for row in rows if row.get("multiclass_available")]
    expected_rows = [
        row
        for row in multiclass_rows
        if row.get("expected_label") in KNOWN_MULTICLASS_LABELS and row.get("multiclass_label_id")
    ]
    multiclass_accuracy = (
        sum(1 for row in expected_rows if row.get("multiclass_correct")) / len(expected_rows)
        if expected_rows
        else 0.0
    )
    return {
        "image_count": len(ok_rows),
        "scanned_image_count": len(image_rows),
        "degraded_image_count": len(degraded_rows),
        "quality_skipped_count": len([row for row in rows if row.get("status") == "质量门控跳过"]),
        "detected_image_count": len(detected_rows),
        "no_target_image_count": len(no_target_rows),
        "detected_rate": (len(detected_rows) / len(ok_rows)) if ok_rows else 0.0,
        "avg_max_confidence": mean(confidences) if confidences else 0.0,
        "risk_counts": risk_counts,
        "material_counts": material_counts,
        "multiclass_available_count": len(multiclass_rows),
        "multiclass_evaluable_count": len(expected_rows),
        "multiclass_accuracy": multiclass_accuracy,
    }


def quality_gate_audit(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize whether batch images are suitable for visual-model evaluation."""
    image_rows = [row for row in rows if row.get("image")]
    material_counts: dict[str, int] = {}
    route_counts: dict[str, int] = {}
    reason_counts: dict[str, int] = {}
    needs_retake_rows: list[dict[str, Any]] = []
    gate_skipped_count = 0

    for row in image_rows:
        material = str(row.get("material_type", "未评估") or "未评估")
        route = str(row.get("analysis_route", "未评估") or "未评估")
        status = str(row.get("status", ""))
        image_model_allowed = bool(row.get("image_model_allowed", True))
        yolo_allowed = bool(row.get("yolo_allowed", True))
        reason = str(row.get("gate_reason") or row.get("reason") or "")

        material_counts[material] = material_counts.get(material, 0) + 1
        route_counts[route] = route_counts.get(route, 0) + 1

        is_gate_skipped = status == "质量门控跳过" or not image_model_allowed or not yolo_allowed
        if is_gate_skipped:
            gate_skipped_count += 1
            reason_key = reason or material or route or "质量/材料门控拦截"
            reason_counts[reason_key] = reason_counts.get(reason_key, 0) + 1

        needs_manual_route = any(keyword in route for keyword in ["OCR", "重拍", "补充", "裁剪"])
        needs_manual_material = any(keyword in material for keyword in ["报告单", "低质量", "无法解析", "非内镜"])
        if is_gate_skipped or needs_manual_route or needs_manual_material:
            needs_retake_rows.append(
                {
                    "folder": str(row.get("folder", "")),
                    "folder_name": Path(str(row.get("folder", ""))).name if row.get("folder") else "",
                    "image": str(row.get("image", "")),
                    "image_name": Path(str(row.get("image", ""))).name if row.get("image") else "",
                    "status": status,
                    "material_type": material,
                    "analysis_route": route,
                    "reason": reason or "建议先补充OCR文字、裁剪关键内镜图或重新拍摄。",
                    "image_model_allowed": image_model_allowed,
                    "yolo_allowed": yolo_allowed,
                }
            )

    total = len(image_rows)
    image_model_allowed_count = sum(
        1
        for row in image_rows
        if bool(row.get("image_model_allowed", True))
        and bool(row.get("yolo_allowed", True))
        and row.get("status") != "质量门控跳过"
    )
    top_gate_reasons = [
        {"reason": reason, "count": count}
        for reason, count in sorted(reason_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    recommendations: list[str] = []
    if not total:
        recommendations.append("未扫描到可审计图片；请先选择包含 JPG/PNG/BMP/TIF 的测试目录。")
    if gate_skipped_count:
        recommendations.append("被质量/材料门控拦截的样本不要强行跑图像模型；报告单优先OCR，低质量图优先裁剪或重拍。")
    if any("报告单" in material for material in material_counts):
        recommendations.append("报告单截图应进入“报告OCR识别与结构化建议”，不要把整张纸质报告当作内镜图判重病。")
    if total and image_model_allowed_count == 0:
        recommendations.append("本批次没有可用于图像模型评估的清晰内镜图，不能用来证明YOLO或多病种模型效果。")
    if not recommendations:
        recommendations.append("本批次材料基本可用于图像模型评估；仍建议医生复核低可信和高风险样本。")

    return {
        "total_images": total,
        "image_model_allowed_count": image_model_allowed_count,
        "gate_skipped_count": gate_skipped_count,
        "skip_rate": (gate_skipped_count / total) if total else 0.0,
        "material_counts": material_counts,
        "route_counts": route_counts,
        "top_gate_reasons": top_gate_reasons,
        "needs_retake_rows": needs_retake_rows,
        "recommendations": recommendations,
        "can_evaluate_image_model": image_model_allowed_count > 0,
    }


def multiclass_class_metrics(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return per-class precision/recall/F1 from folder-name labels."""
    evaluable = [
        row
        for row in rows
        if row.get("multiclass_available")
        and row.get("expected_label") in KNOWN_MULTICLASS_LABELS
        and row.get("multiclass_label_id")
    ]
    labels = sorted(
        label
        for label in ({str(row.get("expected_label")) for row in evaluable} | {str(row.get("multiclass_label_id")) for row in evaluable})
        if label in KNOWN_MULTICLASS_LABELS
    )
    metrics: list[dict[str, Any]] = []
    for label in labels:
        if not label:
            continue
        tp = sum(1 for row in evaluable if row.get("expected_label") == label and row.get("multiclass_label_id") == label)
        fp = sum(1 for row in evaluable if row.get("expected_label") != label and row.get("multiclass_label_id") == label)
        fn = sum(1 for row in evaluable if row.get("expected_label") == label and row.get("multiclass_label_id") != label)
        support = sum(1 for row in evaluable if row.get("expected_label") == label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        metrics.append(
            {
                "label": label,
                "support": support,
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1": round(f1, 4),
                "false_positive": fp,
                "false_negative": fn,
                "error_rate": round((fp + fn) / max(support + fp, 1), 4),
            }
        )
    return metrics


def folder_summaries(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for folder in sorted(set(str(row.get("folder", "")) for row in rows)):
        folder_rows = [row for row in rows if str(row.get("folder", "")) == folder]
        summary = summarize_rows(folder_rows)
        summaries.append(
            {
                "folder": folder,
                "folder_name": Path(folder).name or folder,
                **summary,
            }
        )
    return summaries


def build_validation_report(
    rows: list[dict[str, Any]],
    *,
    mode: str = "默认模式",
    limit: int | None = None,
) -> str:
    """Build a Markdown quality-control report for batch validation results."""
    summary = summarize_rows(rows)
    quality_audit = quality_gate_audit(rows)
    risk_counts = summary["risk_counts"]
    material_counts = summary.get("material_counts", {})
    class_metrics = multiclass_class_metrics(rows)
    degraded_reasons = []
    for row in rows:
        reason = str(row.get("reason", ""))
        if row.get("status") in {"降级", "检测组件不可用"} and reason and reason not in degraded_reasons:
            degraded_reasons.append(reason)
    missed_rows = [
        row for row in rows if row.get("status") == "完成" and int(row.get("findings", 0)) == 0
    ]

    lines = [
        "# 新疆消化内镜AI工作站 - 批量验证质控报告",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 检测模式：{mode}",
        f"- 每目录检测上限：{limit if limit is not None else '未限制'}",
        f"- 扫描图片：{summary.get('scanned_image_count', 0)}",
        f"- 完成检测：{summary['image_count']}",
        f"- 检出图片：{summary['detected_image_count']}",
        f"- 未检出图片：{summary.get('no_target_image_count', 0)}",
        f"- 质量门控跳过：{summary.get('quality_skipped_count', 0)}",
        f"- 检测组件不可用/降级：{summary.get('degraded_image_count', 0)}",
        f"- 检出率：{summary['detected_rate'] * 100:.1f}%",
        f"- 平均最高可信度：{summary['avg_max_confidence'] * 100:.1f}%",
        f"- 多病种可评估图片：{summary.get('multiclass_evaluable_count', 0)}",
        f"- 多病种准确率：{summary.get('multiclass_accuracy', 0.0) * 100:.1f}%",
        "",
        f"> {VALIDATION_NOTICE}",
        "",
        "## 材料类型与质量门控分布",
        "",
    ]
    if material_counts:
        for material, count in sorted(material_counts.items(), key=lambda item: item[0]):
            lines.append(f"- {material}：{count}")
    else:
        lines.append("- 未生成材料类型统计。")

    lines.extend(
        [
            "",
            "## 质量门控审计",
            "",
            f"- 可用于图像模型评估：{quality_audit['image_model_allowed_count']}",
            f"- 被质量/材料门控拦截：{quality_audit['gate_skipped_count']}",
            f"- 门控跳过比例：{quality_audit['skip_rate'] * 100:.1f}%",
            f"- 是否可证明图像模型效果：{'可以' if quality_audit['can_evaluate_image_model'] else '不建议'}",
            "",
            "### 推荐处理方式分布",
            "",
        ]
    )
    route_counts = quality_audit.get("route_counts", {})
    if route_counts:
        lines.extend(["| 推荐流程 | 数量 |", "| --- | ---: |"])
        for route, count in sorted(route_counts.items(), key=lambda item: item[0]):
            lines.append(f"| {route} | {count} |")
    else:
        lines.append("未生成推荐流程统计。")

    top_reasons = quality_audit.get("top_gate_reasons", [])
    if top_reasons:
        lines.extend(["", "### 主要拦截原因", "", "| 原因 | 数量 |", "| --- | ---: |"])
        for item in top_reasons[:10]:
            lines.append(f"| {item['reason']} | {item['count']} |")

    needs_retake_rows = quality_audit.get("needs_retake_rows", [])
    lines.extend(["", "### 建议OCR/裁剪/重拍的样本", ""])
    if needs_retake_rows:
        lines.extend(["| 目录 | 图片 | 材料类型 | 推荐流程 | 原因 |", "| --- | --- | --- | --- | --- |"])
        for row in needs_retake_rows[:50]:
            lines.append(
                f"| {row.get('folder_name', '')} | {row.get('image_name', '')} | "
                f"{row.get('material_type', '')} | {row.get('analysis_route', '')} | {row.get('reason', '')} |"
            )
        if len(needs_retake_rows) > 50:
            lines.append(f"\n仅展示前 50 条；其余 {len(needs_retake_rows) - 50} 条请查看CSV明细。")
    else:
        lines.append("本轮未发现需要先OCR、裁剪或重拍的样本。")

    lines.extend(["", "### 门控建议", ""])
    for item in quality_audit.get("recommendations", []):
        lines.append(f"- {item}")

    lines.extend(
        [
            "",
        "## 可信等级分布",
        "",
        f"- 低可信疑似：{risk_counts.get('低可信疑似', 0)}",
        f"- 中可信疑似：{risk_counts.get('中可信疑似', 0)}",
        f"- 高可信疑似：{risk_counts.get('高可信疑似', 0)}",
        "",
        "## 多病种分类逐类指标",
        "",
        ]
    )
    if class_metrics:
        lines.extend(
            [
                "| 类别 | 样本数 | Precision | Recall/检出率 | F1 | 误报数 | 漏检数 | 误判率 |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for item in class_metrics:
            lines.append(
                f"| {item['label']} | {item['support']} | {item['precision'] * 100:.1f}% | "
                f"{item['recall'] * 100:.1f}% | {item['f1'] * 100:.1f}% | "
                f"{item['false_positive']} | {item['false_negative']} | {item['error_rate'] * 100:.1f}% |"
            )
    else:
        lines.append("本轮未形成可计算逐类指标的多病种结果；请使用按类别命名的 test 子目录进行验证。")

    lines.extend(
        [
            "## 各目录统计",
            "",
            "| 目录 | 扫描图片 | 完成检测 | 检出图片 | 组件不可用/降级 | 检出率 | 平均最高可信度 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for item in folder_summaries(rows):
        lines.append(
            f"| {item['folder_name']} | {item.get('scanned_image_count', 0)} | {item['image_count']} | "
            f"{item['detected_image_count']} | {item.get('degraded_image_count', 0)} | "
            f"{item['detected_rate'] * 100:.1f}% | {item['avg_max_confidence'] * 100:.1f}% |"
        )

    lines.extend(["", "## 需要重点复核的样本", ""])
    if missed_rows:
        lines.extend(
            [
                "| 目录 | 图片 | 原因 |",
                "| --- | --- | --- |",
            ]
        )
        for row in missed_rows[:50]:
            lines.append(
                f"| {Path(str(row.get('folder', ''))).name} | {Path(str(row.get('image', ''))).name} | "
                f"{row.get('reason', '') or '完成检测但未检出疑似息肉区域'} |"
            )
        if len(missed_rows) > 50:
            lines.append(f"\n仅展示前 50 条；其余 {len(missed_rows) - 50} 条请查看CSV明细。")
    else:
        lines.append("本轮完成检测的图片均有疑似区域检出。")

    if degraded_reasons:
        lines.extend(["", "## 检测组件不可用/降级原因", ""])
        for reason in degraded_reasons[:10]:
            lines.append(f"- {reason}")

    lines.extend(
        [
            "",
            "## 质控建议",
            "",
            "- 对未检出但医生认为存在病变的图片，建议回到单图页面标记为“漏检”，进入学习闭环。",
            "- 对低可信疑似区域，建议医生结合原始内镜视频、报告文字和病理结果复核，避免把反光、气泡、黏液误认为病变。",
            "- 对高可信疑似区域，建议优先复核病变部位、大小、数量和是否需要病理/随访。",
            "- 如果出现“检测组件不可用”，请先完成 YOLO/PyTorch/Ultralytics 依赖安装，再重新验证。",
        ]
    )
    return "\n".join(lines)
