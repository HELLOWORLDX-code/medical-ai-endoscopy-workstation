from __future__ import annotations

from pathlib import Path

from PIL import Image

from src import batch_validation


def _write_image(path: Path) -> None:
    Image.new("RGB", (32, 32), color=(180, 40, 40)).save(path)


def test_evaluate_folder_and_summary(monkeypatch, tmp_path):
    _write_image(tmp_path / "polyp_like.jpg")
    _write_image(tmp_path / "normal.png")

    def fake_detect(image_bytes, image_name, mode):
        if image_name.startswith("polyp"):
            return {
                "available": True,
                "findings": [{"confidence": 0.82, "risk_level": "高可信疑似"}],
                "result_image": "result.jpg",
                "json": "result.json",
                "reason": "",
            }
        return {"available": True, "findings": [], "reason": ""}

    monkeypatch.setattr(batch_validation, "detect_endoscopy_lesions", fake_detect)
    monkeypatch.setattr(batch_validation, "detector_readiness", lambda: {"available": True, "reason": ""})
    monkeypatch.setattr(
        batch_validation,
        "classify_endoscopy_image",
        lambda image_bytes, image_name: {
            "available": True,
            "label_id": "normal" if image_name.startswith("normal") else "polyp",
            "label": "正常" if image_name.startswith("normal") else "息肉",
            "confidence": 0.9,
            "risk_level": "常规复核",
        },
    )

    rows = batch_validation.evaluate_folder(tmp_path, mode="默认模式", limit=10)
    summary = batch_validation.summarize_rows(rows)

    assert len(rows) == 2
    assert summary["image_count"] == 2
    assert summary["scanned_image_count"] == 2
    assert summary["detected_image_count"] == 1
    assert summary["no_target_image_count"] == 1
    assert summary["detected_rate"] == 0.5
    assert summary["risk_counts"]["高可信疑似"] == 1
    assert summary["multiclass_available_count"] == 2
    assert rows[0]["material_type"]
    assert "multiclass_label" in rows[0]
    assert "confidence" in rows[0]
    assert "correct" in rows[0]


def test_evaluate_folder_handles_missing_directory(tmp_path):
    rows = batch_validation.evaluate_folder(tmp_path / "missing", mode="默认模式", limit=10)

    assert rows[0]["status"] == "目录不存在"
    assert batch_validation.summarize_rows(rows)["image_count"] == 0


def test_evaluate_folder_reports_unavailable_detector(monkeypatch, tmp_path):
    _write_image(tmp_path / "case.jpg")
    monkeypatch.setattr(
        batch_validation,
        "detector_readiness",
        lambda: {"available": False, "reason": "YOLO模型加载失败：No module named 'ultralytics'"},
    )
    monkeypatch.setattr(
        batch_validation,
        "classify_endoscopy_image",
        lambda image_bytes, image_name: {"available": True, "label_id": "case", "label": "case", "confidence": 0.7},
    )

    rows = batch_validation.evaluate_folder(tmp_path, mode="默认模式", limit=10)
    summary = batch_validation.summarize_rows(rows)

    assert rows[0]["status"] == "检测组件不可用"
    assert "ultralytics" in rows[0]["reason"]
    assert summary["scanned_image_count"] == 1
    assert summary["degraded_image_count"] == 1
    assert summary["image_count"] == 0


def test_evaluate_folder_quality_gate_skips_models(monkeypatch, tmp_path):
    _write_image(tmp_path / "blank.jpg")
    monkeypatch.setattr(batch_validation, "detector_readiness", lambda: {"available": True, "reason": ""})
    monkeypatch.setattr(
        batch_validation,
        "assess_image_material",
        lambda descriptors: {
            "material_type": "报告单截图/纸质报告照片",
            "analysis_route": "OCR文字优先",
            "image_model_allowed": False,
            "yolo_allowed": False,
            "reasons": ["整张报告单不适合直接检测。"],
            "suggestions": ["先OCR。"],
        },
    )

    rows = batch_validation.evaluate_folder(tmp_path, mode="默认模式", limit=10)
    summary = batch_validation.summarize_rows(rows)

    assert rows[0]["status"] == "质量门控跳过"
    assert rows[0]["multiclass_label_id"] == "quality_gate_skipped"
    assert summary["quality_skipped_count"] == 1
    assert summary["material_counts"]["报告单截图/纸质报告照片"] == 1


def test_evaluate_folder_low_quality_gate_does_not_call_models(monkeypatch, tmp_path):
    _write_image(tmp_path / "too_dark.jpg")
    monkeypatch.setattr(batch_validation, "detector_readiness", lambda: {"available": True, "reason": ""})
    monkeypatch.setattr(
        batch_validation,
        "assess_image_material",
        lambda descriptors: {
            "material_type": "低质量图：过暗/遮挡",
            "analysis_route": "重拍或补充文字",
            "image_model_allowed": False,
            "yolo_allowed": False,
            "reasons": ["图片过暗，无法可靠判断。"],
            "suggestions": ["请重新拍摄或补充报告文字。"],
        },
    )

    def fail_detect(*args, **kwargs):
        raise AssertionError("低质量图不应调用YOLO检测")

    def fail_classify(*args, **kwargs):
        raise AssertionError("低质量图不应调用多病种分类")

    monkeypatch.setattr(batch_validation, "detect_endoscopy_lesions", fail_detect)
    monkeypatch.setattr(batch_validation, "classify_endoscopy_image", fail_classify)

    rows = batch_validation.evaluate_folder(tmp_path, mode="默认模式", limit=10)

    assert rows[0]["status"] == "质量门控跳过"
    assert rows[0]["material_type"] == "低质量图：过暗/遮挡"
    assert rows[0]["analysis_route"] == "重拍或补充文字"
    assert rows[0]["multiclass_label_id"] == "quality_gate_skipped"
    assert "图片过暗" in rows[0]["gate_reason"]


def test_quality_gate_audit_distinguishes_clear_report_and_low_quality_rows():
    rows = [
        {
            "folder": "D:/cases/clear",
            "image": "D:/cases/clear/a.jpg",
            "status": "完成",
            "findings": 1,
            "material_type": "清晰内镜图",
            "analysis_route": "图像检测优先",
            "image_model_allowed": True,
            "yolo_allowed": True,
            "gate_reason": "图像质量满足检测要求。",
        },
        {
            "folder": "D:/cases/report",
            "image": "D:/cases/report/b.jpg",
            "status": "质量门控跳过",
            "findings": 0,
            "material_type": "报告单截图/纸质报告照片",
            "analysis_route": "OCR文字优先",
            "image_model_allowed": False,
            "yolo_allowed": False,
            "gate_reason": "整张报告单不适合直接检测。",
        },
        {
            "folder": "D:/cases/dark",
            "image": "D:/cases/dark/c.jpg",
            "status": "质量门控跳过",
            "findings": 0,
            "material_type": "低质量图：过暗/遮挡",
            "analysis_route": "重拍或补充文字",
            "image_model_allowed": False,
            "yolo_allowed": False,
            "gate_reason": "图片过暗，无法可靠判断。",
        },
    ]

    audit = batch_validation.quality_gate_audit(rows)

    assert audit["total_images"] == 3
    assert audit["image_model_allowed_count"] == 1
    assert audit["gate_skipped_count"] == 2
    assert audit["skip_rate"] == 2 / 3
    assert audit["route_counts"]["OCR文字优先"] == 1
    assert audit["route_counts"]["重拍或补充文字"] == 1
    assert len(audit["needs_retake_rows"]) == 2
    assert any("报告单" in item for item in audit["recommendations"])


def test_build_validation_report_contains_qc_sections():
    rows = [
        {
            "folder": "D:/PolypDB",
            "image": "D:/PolypDB/a.jpg",
            "status": "完成",
            "findings": 1,
            "max_confidence": 0.82,
            "risk_summary": "高可信疑似:1",
            "reason": "",
        },
        {
            "folder": "D:/PolypDB",
            "image": "D:/PolypDB/b.jpg",
            "status": "完成",
            "findings": 0,
            "max_confidence": 0.0,
            "risk_summary": "",
            "reason": "",
        },
        {
            "folder": "D:/bbps",
            "image": "D:/bbps/c.jpg",
            "status": "检测组件不可用",
            "findings": 0,
            "max_confidence": 0.0,
            "risk_summary": "",
            "reason": "YOLO模型加载失败：No module named 'ultralytics'",
        },
        {
            "folder": "D:/reports",
            "image": "D:/reports/report.jpg",
            "status": "质量门控跳过",
            "findings": 0,
            "max_confidence": 0.0,
            "risk_summary": "",
            "reason": "质量门控跳过YOLO：整张报告单不适合直接检测。",
            "material_type": "报告单截图/纸质报告照片",
            "analysis_route": "OCR文字优先",
            "image_model_allowed": False,
            "yolo_allowed": False,
            "gate_reason": "整张报告单不适合直接检测。",
        },
    ]

    report = batch_validation.build_validation_report(rows, mode="默认模式", limit=5)

    assert "批量验证质控报告" in report
    assert "扫描图片：4" in report
    assert "完成检测：2" in report
    assert "检出图片：1" in report
    assert "高可信疑似：1" in report
    assert "b.jpg" in report
    assert "ultralytics" in report
    assert "质量门控审计" in report
    assert "建议OCR/裁剪/重拍的样本" in report
    assert "report.jpg" in report
    assert "整张报告单不适合直接检测" in report


def test_multiclass_class_metrics_and_report_sections():
    rows = [
        {
            "folder": "D:/test/polyp",
            "image": "D:/test/polyp/a.jpg",
            "status": "完成",
            "findings": 1,
            "max_confidence": 0.8,
            "risk_summary": "高可信疑似:1",
            "reason": "",
            "material_type": "清晰内镜图",
            "expected_label": "polyp",
            "multiclass_available": True,
            "multiclass_label_id": "polyp",
            "multiclass_label": "息肉",
            "multiclass_confidence": 0.9,
            "multiclass_correct": True,
        },
        {
            "folder": "D:/test/normal",
            "image": "D:/test/normal/b.jpg",
            "status": "完成",
            "findings": 0,
            "max_confidence": 0.0,
            "risk_summary": "",
            "reason": "",
            "material_type": "清晰内镜图",
            "expected_label": "normal",
            "multiclass_available": True,
            "multiclass_label_id": "polyp",
            "multiclass_label": "息肉",
            "multiclass_confidence": 0.6,
            "multiclass_correct": False,
        },
    ]

    summary = batch_validation.summarize_rows(rows)
    metrics = batch_validation.multiclass_class_metrics(rows)
    report = batch_validation.build_validation_report(rows)

    assert summary["multiclass_accuracy"] == 0.5
    assert any(item["label"] == "polyp" and item["false_positive"] == 1 for item in metrics)
    assert "多病种分类逐类指标" in report
    assert "材料类型与质量门控分布" in report
    assert "Recall/检出率" in report


def test_multiclass_metrics_exclude_non_standard_predicted_labels():
    rows = [
        {
            "folder": "D:/test/normal",
            "image": "D:/test/normal/a.jpg",
            "status": "完成",
            "findings": 0,
            "max_confidence": 0.0,
            "risk_summary": "",
            "material_type": "清晰内镜图",
            "expected_label": "normal",
            "multiclass_available": True,
            "multiclass_label_id": "PolypDB",
            "multiclass_label": "非标准目录名",
            "multiclass_confidence": 0.8,
            "multiclass_correct": False,
        }
    ]

    metrics = batch_validation.multiclass_class_metrics(rows)
    labels = {item["label"] for item in metrics}

    assert "normal" in labels
    assert "PolypDB" not in labels
