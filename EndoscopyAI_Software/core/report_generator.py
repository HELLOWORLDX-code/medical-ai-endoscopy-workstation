from __future__ import annotations

import csv
import base64
from datetime import datetime
import html
import json
import os
from pathlib import Path
from typing import Any, Iterable

from .safety_guard import DISCLAIMER


SUMMARY_FIELDS = [
    "index",
    "image",
    "annotated_image",
    "status",
    "v24_status",
    "presentation_status",
    "status_title",
    "primary_class",
    "model_trigger_score",
    "model_trigger_score_available",
    "score_scope",
    "score_verified",
    "polyp_model_trigger_score",
    "residue_model_trigger_score",
    "review_priority",
    "score_note",
    # Retained for import compatibility with the existing doctor-review CSV reader.
    "max_conf",
    "display_confidence",
    "confidence_available",
    "risk_level",
    "evidence_models",
    "secondary_alerts",
    "finding_count",
    "quality_issues",
    "ai_suggestion",
    "confidence_note",
    "json_path",
    "report_path",
    "disclaimer",
]


def safe_presentation_text(value: Any) -> str:
    text = str(value or "")
    for source, replacement in (
        ("高可信度", "高优先触发等级"),
        ("中可信度", "中优先触发等级"),
        ("低可信度", "低优先触发等级"),
        ("高可信", "高优先"),
        ("中可信", "中优先"),
        ("低可信", "低优先"),
        ("可信度", "触发等级"),
        ("可信", "触发"),
        ("置信度", "触发分数"),
        ("患病概率", "临床结论"),
        ("低风险", "快速人工复核"),
    ):
        text = text.replace(source, replacement)
    return text


def _json_safe(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    return value


def atomic_write_text(path: str | Path, content: str, encoding: str = "utf-8") -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(content, encoding=encoding)
    os.replace(temporary, destination)
    return destination


def write_json(data: dict[str, Any], path: str | Path) -> Path:
    content = json.dumps(_json_safe(data), ensure_ascii=False, indent=2)
    return atomic_write_text(path, content)


def _join_models(result: dict[str, Any]) -> str:
    models: set[str] = set()
    for item in result.get("fused_results") or []:
        models.update(str(model) for model in item.get("evidence_models", []))
    return "、".join(sorted(models)) or "未形成有效模型证据"


def summary_row(result: dict[str, Any], index: int) -> dict[str, Any]:
    quality = result.get("quality") or {}
    class_scores = result.get("class_scores") or {}
    polyp_score = (class_scores.get("polyp") or {}).get("model_trigger_score")
    residue_score = (class_scores.get("residue") or {}).get("model_trigger_score")
    primary_class = result.get("primary_class", "")
    score_verified = bool(
        result.get("score_verified")
        and result.get("model_trigger_score_available")
        and result.get("model_trigger_score") is not None
        and primary_class in {"polyp", "residue"}
        and result.get("score_scope") == primary_class
    )
    raw_primary_score = result.get("model_trigger_score")
    exported_primary_score = (
        raw_primary_score if score_verified else (None if raw_primary_score is None else "")
    )
    return {
        "index": index,
        "image": result.get("image", ""),
        "annotated_image": result.get("annotated_image", ""),
        "status": result.get("status", ""),
        "v24_status": result.get("v24_status", result.get("status", "")),
        "presentation_status": result.get("presentation_status", result.get("status", "")),
        "status_title": safe_presentation_text(result.get("status_title", "")),
        "primary_class": primary_class,
        "model_trigger_score": exported_primary_score,
        "model_trigger_score_available": score_verified,
        "score_scope": primary_class if score_verified else "",
        "score_verified": score_verified,
        "polyp_model_trigger_score": polyp_score,
        "residue_model_trigger_score": residue_score,
        "review_priority": safe_presentation_text(result.get("review_priority", "")),
        "score_note": safe_presentation_text(result.get("score_note", "")),
        # Legacy generic score aliases remain as empty CSV columns only. They
        # must not be propagated into a new result package.
        "max_conf": "",
        "display_confidence": "",
        "confidence_available": score_verified,
        "risk_level": safe_presentation_text(result.get("risk_level", "")),
        "evidence_models": _join_models(result),
        "secondary_alerts": "、".join(result.get("secondary_statuses") or []),
        "finding_count": len(result.get("fused_results") or []),
        "quality_issues": safe_presentation_text("；".join(quality.get("issues") or [])),
        "ai_suggestion": "；".join(
            safe_presentation_text(item)
            for item in result.get("advice", [])
            if item and item != DISCLAIMER
        ),
        "confidence_note": safe_presentation_text(result.get("confidence_note", "")),
        "json_path": result.get("json_path", ""),
        "report_path": result.get("report_path", ""),
        "disclaimer": DISCLAIMER,
    }


def write_summary_csv(rows: Iterable[dict[str, Any]], path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    with temporary.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=SUMMARY_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in SUMMARY_FIELDS})
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, destination)
    return destination


def _advice_html(result: dict[str, Any]) -> str:
    items = [
        f"<li>{html.escape(safe_presentation_text(item))}</li>"
        for item in result.get("advice", [])
        if item and item != DISCLAIMER
    ]
    return "".join(items) or "<li>请结合原始图像和完整检查过程人工复核。</li>"


def _embedded_image(path: str) -> str:
    source = Path(path)
    if not source.is_file():
        return ""
    mime = {
        ".png": "image/png",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".tif": "image/tiff",
        ".tiff": "image/tiff",
    }.get(source.suffix.lower(), "image/jpeg")
    encoded = base64.b64encode(source.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _fingerprint_html(result: dict[str, Any]) -> str:
    fingerprint = result.get("runtime_fingerprint") or {}
    rows = []
    for key, item in (fingerprint.get("models") or {}).items():
        digest = str(item.get("sha256") or "")
        rows.append(
            "<tr>"
            f"<td>{html.escape(str(key))}</td>"
            f"<td>{html.escape(Path(str(item.get('path') or '')).name)}</td>"
            f"<td>{html.escape(digest[:16])}</td>"
            "</tr>"
        )
    script = fingerprint.get("runtime_script") or {}
    threshold = fingerprint.get("threshold_config") or {}
    for label, item in (("推理脚本", script), ("阈值配置", threshold)):
        digest = str(item.get("sha256") or "")
        rows.append(
            "<tr>"
            f"<td>{label}</td>"
            f"<td>{html.escape(Path(str(item.get('path') or '')).name)}</td>"
            f"<td>{html.escape(digest[:16])}</td>"
            "</tr>"
        )
    return "".join(rows) or "<tr><td colspan='3'>未记录运行指纹</td></tr>"


def _write_technical_single_report_for_admin(result: dict[str, Any], path: str | Path) -> Path:
    title = html.escape(safe_presentation_text(result.get("status_title") or "AI辅助复核报告"))
    image_path = str(result.get("image", ""))
    display_image_path = str(result.get("input_copy") or image_path)
    annotated_path = str(result.get("annotated_image", ""))
    image = html.escape(image_path)
    original_src = _embedded_image(display_image_path)
    annotated_src = _embedded_image(annotated_path)
    quality = result.get("quality") or {}
    trigger_score_text = (
        f"{float(result['model_trigger_score']):.1%}"
        if result.get("model_trigger_score_available")
        and result.get("model_trigger_score") is not None
        else "不适用（未形成模型触发）"
    )
    class_scores = result.get("class_scores") or {}

    def class_score_text(class_name: str) -> str:
        score = (class_scores.get(class_name) or {}).get("model_trigger_score")
        return f"{float(score):.1%}" if score is not None else "不适用"

    split_score_text = (
        f"息肉：{class_score_text('polyp')}；残渣/遮挡：{class_score_text('residue')}"
    )
    findings = result.get("findings") or []
    finding_rows = []
    for index, item in enumerate(findings, 1):
        finding_rows.append(
            "<tr>"
            f"<td>{index}</td>"
            f"<td>{html.escape(str(item.get('label', '')))}</td>"
            f"<td>{float(item.get('model_trigger_score', 0.0)):.1%}</td>"
            f"<td>{html.escape(safe_presentation_text(item.get('trigger_level', '')))}</td>"
            f"<td>{html.escape('、'.join(item.get('evidence_models') or []))}</td>"
            f"<td>{html.escape(safe_presentation_text(item.get('reason', '')))}</td>"
            "</tr>"
        )
    if not finding_rows:
        finding_rows.append("<tr><td colspan='6'>本图未形成可展示的模型区域。</td></tr>")
    quality_text = safe_presentation_text(
        "；".join(quality.get("issues") or []) or "未发现基础质量警告"
    )
    evidence = html.escape(_join_models(result))
    report = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
body{{font-family:"Microsoft YaHei",Arial,sans-serif;background:#f3f6f9;color:#172033;margin:0}}
.page{{max-width:1100px;margin:28px auto;background:white;padding:32px;border:1px solid #dbe3eb}}
h1{{font-size:25px;margin:0 0 6px;color:#123b5d}} h2{{font-size:18px;color:#123b5d;margin-top:28px}}
.meta{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:20px 0}}
.item{{background:#f7fafc;border-left:4px solid #1976a3;padding:12px}}
.images{{display:grid;grid-template-columns:1fr 1fr;gap:16px}} img{{width:100%;max-height:420px;object-fit:contain;background:#111}}
table{{border-collapse:collapse;width:100%;font-size:14px}} th,td{{border:1px solid #cfd8e3;padding:8px;text-align:left}} th{{background:#eaf2f8}}
.notice{{margin-top:28px;padding:14px;border:1px solid #e5b85c;background:#fff8e8;font-weight:700}}
.muted{{color:#5e6c7a;font-size:13px}} @media(max-width:760px){{.meta,.images{{grid-template-columns:1fr}}}}
</style>
</head>
<body><main class="page">
<h1>消化内镜 AI 辅助复核报告</h1>
<div class="muted">生成时间：{html.escape(str(result.get("created_at", datetime.now().isoformat(timespec="seconds"))))}</div>
<section class="meta">
<div class="item"><b>分析状态</b><br>{title}</div>
    <div class="item"><b>复核优先级</b><br>{html.escape(safe_presentation_text(result.get("review_priority", "")))}</div>
    <div class="item"><b>模型触发分数</b><br>{trigger_score_text}</div>
</section>
<h2>图像对照</h2>
<div class="images">
<figure><img src="{original_src}" alt="原始图像"><figcaption>原始图像</figcaption></figure>
<figure><img src="{annotated_src}" alt="AI标注图"><figcaption>AI标注图</figcaption></figure>
</div>
    <h2>模型证据</h2><p>{evidence}</p>
    <p><b>分类模型触发分数：</b>{split_score_text}</p>
    <p><b>分数说明：</b>{html.escape(safe_presentation_text(result.get("score_note", "模型触发分数仅表示模型输出强度，不能单独用于判断有无病变。")))}</p>
<p><b>并行提示：</b>{html.escape("、".join(result.get("secondary_statuses") or []) or "无")}</p>
<p><b>图像质量：</b>{html.escape(quality_text)}</p>
    <table><thead><tr><th>序号</th><th>提示类型</th><th>模型触发分数</th><th>触发等级</th><th>证据模型</th><th>融合依据</th></tr></thead>
<tbody>{''.join(finding_rows)}</tbody></table>
<h2>规则化复核建议</h2><ul>{_advice_html(result)}</ul>
<h2>运行指纹</h2>
<table><thead><tr><th>项目</th><th>文件</th><th>SHA256前16位</th></tr></thead>
<tbody>{_fingerprint_html(result)}</tbody></table>
<p class="muted">医生复核结论请在软件“医生复核”页面记录；本文件只保存 AI 辅助结果。</p>
<p class="muted">原图路径：{image}</p>
<div class="notice">{DISCLAIMER}</div>
</main></body></html>"""
    return atomic_write_text(path, report)


def write_single_report(result: dict[str, Any], path: str | Path) -> Path:
    """Write the business-facing AI draft without development diagnostics."""
    status_title = html.escape(
        safe_presentation_text(result.get("status_title") or "等待医生复核")
    )
    review_priority = html.escape(
        safe_presentation_text(result.get("review_priority") or "常规医生复核")
    )
    quality = result.get("quality") or {}
    quality_text = html.escape(
        safe_presentation_text(
            "；".join(quality.get("issues") or []) or "未记录明显质量问题"
        )
    )
    findings = result.get("findings") or []
    candidate_text = (
        f"已标注 {len(findings)} 个需医生核对的候选区域。"
        if findings
        else "未形成可展示的候选区域；仍建议结合完整检查资料复核。"
    )
    review_items = [
        safe_presentation_text(item)
        for item in result.get("advice") or []
        if item and item != DISCLAIMER
    ]
    if not review_items:
        review_items = ["请结合原始图像、完整检查过程及患者资料进行复核。"]
    advice_html = "".join(f"<li>{html.escape(item)}</li>" for item in review_items)

    original_src = _embedded_image(str(result.get("input_copy") or result.get("image") or ""))
    annotated_src = _embedded_image(str(result.get("annotated_image") or ""))
    original_figure = (
        f"<figure><img src='{original_src}' alt='原始图像'><figcaption>原始图像</figcaption></figure>"
        if original_src
        else ""
    )
    annotated_figure = (
        f"<figure><img src='{annotated_src}' alt='AI标注图'><figcaption>AI标注图（供医生核对）</figcaption></figure>"
        if annotated_src
        else ""
    )
    report = f"""<!doctype html>
<html lang='zh-CN'><head><meta charset='utf-8'>
<meta name='viewport' content='width=device-width,initial-scale=1'>
<title>AI分析草稿（待医生复核）</title>
<style>
body{{font-family:"Microsoft YaHei",Arial,sans-serif;background:#f5f7f8;color:#203038;margin:0}}
.page{{max-width:1040px;margin:24px auto;background:#fff;padding:30px;border:1px solid #d6e0e0}}
h1{{font-size:26px;margin:0 0 8px;color:#174d55}} h2{{font-size:18px;color:#254d55;margin:26px 0 12px}}
.sub{{color:#53646b;margin-bottom:20px}} .meta{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}}
.item{{background:#f3f9f8;border-left:4px solid #176f7a;padding:12px;line-height:1.55}}
.images{{display:grid;grid-template-columns:1fr 1fr;gap:16px}} figure{{margin:0}} img{{width:100%;max-height:420px;object-fit:contain;background:#111}}
figcaption{{color:#53646b;font-size:14px;margin-top:7px}} ul{{line-height:1.7;margin-top:0}}
.notice{{margin-top:28px;padding:14px;border:1px solid #e2c184;background:#fff9ec;font-weight:700;line-height:1.55}}
@media(max-width:760px){{.meta,.images{{grid-template-columns:1fr}} .page{{margin:0;padding:18px}}}}
</style></head><body><main class='page'>
<h1>AI分析草稿（待医生复核）</h1>
<div class='sub'>本文件仅记录本次图像辅助提示，未形成医生复核记录或独立诊断结论。</div>
<section class='meta'>
<div class='item'><b>AI辅助提示</b><br>{status_title}</div>
<div class='item'><b>复核优先级</b><br>{review_priority}</div>
<div class='item'><b>图像质量</b><br>{quality_text}</div>
</section>
<h2>图像对照</h2><div class='images'>{original_figure}{annotated_figure}</div>
<h2>候选区域提示</h2><p>{html.escape(candidate_text)}</p>
<h2>建议医生核对事项</h2><ul>{advice_html}</ul>
<div class='notice'>{html.escape(DISCLAIMER)}</div>
</main></body></html>"""
    return atomic_write_text(path, report)


def _write_technical_index_html_for_admin(rows: list[dict[str, Any]], path: str | Path) -> Path:
    destination = Path(path)

    def relative_href(target: str) -> str:
        if not target:
            return ""
        try:
            return Path(os.path.relpath(target, destination.parent)).as_posix()
        except Exception:
            return ""

    body_rows = []
    for row in rows:
        annotated = str(row.get("annotated_image", ""))
        annotated_href = relative_href(annotated)
        preview = (
            f"<a href='{html.escape(annotated_href)}'><img src='{html.escape(annotated_href)}'></a>"
            if annotated and Path(annotated).is_file()
            else "无标注图"
        )
        report_path = str(row.get("report_path", ""))
        report_href = relative_href(report_path)
        report_link = (
            f"<a href='{html.escape(report_href)}'>查看报告</a>"
            if report_path and Path(report_path).is_file()
            else "-"
        )
        trigger_score_cell = (
            f"{float(row['model_trigger_score']):.1%}"
            if row.get("model_trigger_score_available")
            and row.get("model_trigger_score") is not None
            else "不适用"
        )
        body_rows.append(
            "<tr>"
            f"<td>{row.get('index', '')}</td>"
            f"<td>{html.escape(safe_presentation_text(row.get('status_title', '')))}</td>"
            f"<td>{trigger_score_cell}</td>"
            f"<td>{preview}</td><td>{report_link}</td>"
            f"<td>{html.escape(str(row.get('image', '')))}</td>"
            "</tr>"
        )
    document = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>V24 批量复核结果</title><style>
body{{font-family:"Microsoft YaHei",Arial;background:#f3f6f9;margin:24px;color:#172033}}
.wrap{{max-width:1400px;margin:auto;background:white;padding:24px}}table{{border-collapse:collapse;width:100%}}
th,td{{border:1px solid #d5dee8;padding:8px;text-align:left}}th{{background:#e8f1f7;position:sticky;top:0}}
img{{width:220px;max-height:150px;object-fit:contain;background:#111}}.notice{{padding:12px;background:#fff8e8;border:1px solid #e5b85c}}
</style></head><body><main class="wrap"><h1>V24 批量 AI 辅助复核结果</h1>
    <p class="notice">{DISCLAIMER}</p><table><thead><tr><th>序号</th><th>状态</th><th>模型触发分数</th><th>标注图</th><th>报告</th><th>原图</th></tr></thead>
<tbody>{''.join(body_rows)}</tbody></table></main></body></html>"""
    return atomic_write_text(destination, document)


def write_index_html(rows: list[dict[str, Any]], path: str | Path) -> Path:
    """Write the business-facing batch review queue without development fields."""
    destination = Path(path)

    def relative_href(target: str) -> str:
        if not target:
            return ""
        try:
            return Path(os.path.relpath(target, destination.parent)).as_posix()
        except Exception:
            return ""

    body_rows = []
    for row in rows:
        annotated = str(row.get("annotated_image", ""))
        annotated_href = relative_href(annotated)
        preview = (
            f"<a href='{html.escape(annotated_href)}'><img src='{html.escape(annotated_href)}' alt='标注预览'></a>"
            if annotated and Path(annotated).is_file()
            else "暂无标注图"
        )
        report_href = relative_href(str(row.get("report_path", "")))
        report_link = (
            f"<a href='{html.escape(report_href)}'>查看分析草稿</a>"
            if report_href
            else "-"
        )
        body_rows.append(
            "<tr>"
            f"<td>{html.escape(str(row.get('index', '')))}</td>"
            f"<td>{html.escape(safe_presentation_text(row.get('status_title', '')))}</td>"
            f"<td>{html.escape(safe_presentation_text(row.get('review_priority', '')))}</td>"
            f"<td>{html.escape(safe_presentation_text(row.get('quality_issues', '') or '未记录明显质量问题'))}</td>"
            f"<td>{preview}</td><td>{report_link}</td>"
            "</tr>"
        )
    document = f"""<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>
<meta name='viewport' content='width=device-width,initial-scale=1'>
<title>批量AI分析汇总（待医生复核）</title><style>
body{{font-family:"Microsoft YaHei",Arial;background:#f5f7f8;margin:24px;color:#203038}}
.wrap{{max-width:1320px;margin:auto;background:white;padding:26px;border:1px solid #d6e0e0}}
h1{{color:#174d55;font-size:25px;margin-top:0}} table{{border-collapse:collapse;width:100%}}
th,td{{border:1px solid #d6e0e0;padding:10px;text-align:left;vertical-align:top}}th{{background:#edf7f6;color:#254d55;position:sticky;top:0}}
img{{width:220px;max-height:150px;object-fit:contain;background:#111}}.notice{{padding:13px;background:#fff9ec;border:1px solid #e2c184;line-height:1.55}}
</style></head><body><main class='wrap'><h1>批量AI分析汇总（待医生复核）</h1>
<p class='notice'>本汇总用于复核排序，未形成医生复核记录或独立诊断结论。{html.escape(DISCLAIMER)}</p>
<table><thead><tr><th>序号</th><th>AI辅助提示</th><th>复核优先级</th><th>图像质量</th><th>标注预览</th><th>草稿</th></tr></thead>
<tbody>{''.join(body_rows)}</tbody></table></main></body></html>"""
    return atomic_write_text(destination, document)
