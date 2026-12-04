from io import BytesIO

from PIL import Image, ImageDraw

from src.image_module import (
    DEFAULT_IMAGE_LABELS,
    ImageDataset,
    add_image_bytes_to_dataset,
    assess_image_material,
    assess_image_quality,
    default_label_index,
    extract_image_descriptors,
    fingerprint_image_bytes,
    heuristic_image_assessment,
    infer_label_from_report_text,
    interpret_image_prediction,
    is_report_sheet_image,
    load_and_preprocess_image,
    load_image_model,
    predict_image_class,
    report_sheet_interpretation,
    save_image_model,
    suggest_review_label,
    train_image_classifier,
)


def _image_bytes(color, red_patch=False):
    img = Image.new("RGB", (96, 96), color)
    if red_patch:
        draw = ImageDraw.Draw(img)
        draw.rectangle((20, 20, 76, 76), fill=(210, 30, 30))
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def _report_sheet_bytes():
    img = Image.new("RGB", (320, 420), (245, 245, 242))
    draw = ImageDraw.Draw(img)
    for y in range(30, 210, 28):
        draw.line((35, y, 285, y), fill=(35, 35, 35), width=1)
    for idx, x in enumerate((40, 125, 210)):
        draw.rectangle((x, 245, x + 70, 315), fill=(165 + idx * 15, 55, 48))
        draw.rectangle((x + 12, 257, x + 56, 300), outline=(80, 20, 20), width=2)
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def test_image_analysis_generates_review_suggestions():
    raw = _image_bytes((230, 210, 205), red_patch=True)
    descriptors = extract_image_descriptors(raw)
    rule = heuristic_image_assessment(descriptors)
    interpretation = interpret_image_prediction(None, {}, descriptors)

    assert descriptors["redness_ratio"] > 0
    assert rule["findings"]
    assert interpretation["suggestions"]
    assert interpretation["review_priority"] in {"高优先级复核", "建议复核", "常规随访复核"}


def test_report_sheet_detection_handles_paper_report_with_endoscopy_tiles():
    raw = _report_sheet_bytes()
    descriptors = extract_image_descriptors(raw)

    assert is_report_sheet_image(descriptors) is True
    assert descriptors["color_content_ratio"] > 0


def test_report_sheet_visual_label_uses_colored_content_not_white_paper():
    descriptors = {
        "report_sheet_like": 1.0,
        "redness_ratio": 0.04,
        "white_patch_ratio": 0.72,
        "dark_lumen_ratio": 0.03,
        "texture_score": 0.03,
        "contrast": 0.06,
        "color_content_ratio": 0.06,
        "content_redness_ratio": 0.30,
        "content_white_patch_ratio": 0.02,
        "content_dark_lumen_ratio": 0.03,
        "content_texture_score": 0.055,
    }

    label, reason = suggest_review_label(descriptors, attention_score=25)

    assert label == DEFAULT_IMAGE_LABELS[1]
    assert "彩色" in reason or "视觉" in reason


def test_report_sheet_visual_label_waits_when_colored_content_is_too_small():
    descriptors = {
        "report_sheet_like": 1.0,
        "redness_ratio": 0.02,
        "white_patch_ratio": 0.80,
        "dark_lumen_ratio": 0.02,
        "texture_score": 0.01,
        "contrast": 0.03,
        "color_content_ratio": 0.004,
        "content_redness_ratio": 0.0,
        "content_white_patch_ratio": 0.0,
        "content_dark_lumen_ratio": 0.0,
        "content_texture_score": 0.0,
    }

    label, reason = suggest_review_label(descriptors, attention_score=25)

    assert label is None
    assert "内镜小图" in reason


def test_report_sheet_interpretation_stays_low_risk_and_actionable():
    interpretation = report_sheet_interpretation()

    assert interpretation["review_priority"] == "报告单待人工判读"
    assert interpretation["combined_score"] < 40
    assert any("不会把整张报告单直接判定为重病" in item for item in interpretation["suggestions"])


def test_report_sheet_detection_does_not_block_single_endoscopy_frame():
    raw = _image_bytes((125, 65, 55), red_patch=True)
    descriptors = extract_image_descriptors(raw)

    assert is_report_sheet_image(descriptors) is False


def test_rule_review_label_makes_untrained_analysis_more_useful():
    raw = _image_bytes((235, 190, 180), red_patch=True)
    descriptors = extract_image_descriptors(raw)
    rule = heuristic_image_assessment(descriptors)
    label, reason = suggest_review_label(descriptors, rule["attention_score"])
    interpretation = interpret_image_prediction(label, {}, descriptors)

    assert label in {"出血/溃疡/糜烂", "中度/重度 (LA C-D)"}
    assert "规则提示" in reason
    assert interpretation["review_priority"] in {"高优先级复核", "建议复核"}


def test_rule_review_label_stays_uncertain_for_low_signal_images():
    raw = _image_bytes((210, 210, 210), red_patch=False)
    descriptors = extract_image_descriptors(raw)
    label, reason = suggest_review_label(descriptors, attention_score=42.0)

    assert label in {None, "正常/轻度 (LA A-B)"}
    assert reason


def test_image_quality_warns_for_blank_report_background():
    raw = _image_bytes((235, 235, 235), red_patch=False)
    descriptors = extract_image_descriptors(raw)
    quality = assess_image_quality(descriptors)

    assert quality["needs_crop"] is True
    assert quality["quality_level"] == "建议重拍/裁剪"
    assert any("裁剪" in item or "重拍" in item for item in quality["suggestions"])


def test_image_quality_allows_signal_rich_image():
    raw = _image_bytes((180, 120, 110), red_patch=True)
    descriptors = extract_image_descriptors(raw)
    quality = assess_image_quality(descriptors)

    assert quality["quality_level"] in {"可用", "可用但需注意"}
    assert quality["warnings"]


def test_material_gate_routes_report_sheet_to_ocr_first():
    raw = _report_sheet_bytes()
    descriptors = extract_image_descriptors(raw)
    gate = assess_image_material(descriptors)

    assert gate["material_type"] == "报告单截图/纸质报告照片"
    assert gate["analysis_route"] == "OCR文字优先"
    assert gate["image_model_allowed"] is False
    assert gate["yolo_allowed"] is False


def test_material_gate_allows_signal_rich_endoscopy_image():
    raw = _image_bytes((150, 70, 60), red_patch=True)
    descriptors = extract_image_descriptors(raw)
    gate = assess_image_material(descriptors)

    assert gate["material_type"] in {"清晰内镜图", "可用但质量受限"}
    assert gate["image_model_allowed"] is True
    assert gate["yolo_allowed"] is True


def test_material_gate_blocks_dark_unreadable_image():
    raw = _image_bytes((8, 8, 8), red_patch=False)
    descriptors = extract_image_descriptors(raw)
    gate = assess_image_material(descriptors)

    assert "低质量图" in gate["material_type"]
    assert gate["image_model_allowed"] is False
    assert any("过暗" in item or "遮挡" in item for item in gate["reasons"])


def test_material_gate_blocks_blank_or_overexposed_image():
    raw = _image_bytes((250, 250, 250), red_patch=False)
    descriptors = extract_image_descriptors(raw)
    gate = assess_image_material(descriptors)

    assert gate["image_model_allowed"] is False
    assert gate["analysis_route"] in {"重拍或裁剪", "OCR文字优先", "补充资料"}


def test_report_text_inference_detects_high_risk_semantics():
    tumor = infer_label_from_report_text("食管占位，考虑Ca可能，建议活检病理。")
    varices = infer_label_from_report_text("食管静脉曲张伴红色征，需评估出血风险。")
    barrett = infer_label_from_report_text("Barrett食管，建议结合病理随访。")

    assert tumor["label"] == "疑似肿瘤/占位/需活检"
    assert varices["label"] == "静脉曲张/出血风险"
    assert barrett["label"] == "Barrett食管/需病理随访"
    assert tumor["matched_terms"]


def test_report_text_inference_avoids_overbroad_keyword_matches():
    barrett_with_biopsy = infer_label_from_report_text("Barrett食管，建议结合病理活检和随访计划评估。")
    post_ligation_ulcer = infer_label_from_report_text("套扎后溃疡，需复核出血风险和黏膜修复情况。")

    assert barrett_with_biopsy["label"] == "Barrett食管/需病理随访"
    assert post_ligation_ulcer["label"] == "出血/溃疡/糜烂"


def test_report_text_inference_is_optional():
    result = infer_label_from_report_text("")

    assert result["label"] is None
    assert result["matched_terms"] == []


def test_all_text_inference_labels_are_available_for_learning_feedback():
    samples = [
        "Barrett食管，建议结合病理随访。",
        "食管占位，建议活检病理。",
        "食管静脉曲张伴红色征。",
        "食管溃疡伴覆苔。",
        "反流性食管炎 LA-D。",
        "反流性食管炎 LA-A。",
    ]

    labels = [infer_label_from_report_text(text)["label"] for text in samples]

    assert all(label in DEFAULT_IMAGE_LABELS for label in labels)


def test_default_label_index_prefers_suggested_label_and_falls_back_to_pending():
    assert DEFAULT_IMAGE_LABELS[default_label_index("Barrett食管/需病理随访")] == "Barrett食管/需病理随访"
    assert DEFAULT_IMAGE_LABELS[default_label_index("不存在的标签")] == "报告图-待人工判读"


def test_image_classifier_training_and_prediction():
    dataset = ImageDataset()
    for idx in range(3):
        mild = _image_bytes((235 - idx, 205 + idx, 195), red_patch=False)
        severe = _image_bytes((150 + idx, 55, 45 + idx), red_patch=True)
        dataset.add(load_and_preprocess_image(mild), "正常/轻度 (LA A-B)", name=f"mild_{idx}.png")
        dataset.add(load_and_preprocess_image(severe), "中度/重度 (LA C-D)", name=f"severe_{idx}.png")

    model, metrics, report = train_image_classifier(dataset, random_state=3)
    label, probabilities = predict_image_class(model, load_and_preprocess_image(_image_bytes((151, 55, 46), red_patch=True)))

    assert metrics["n_samples"] == 6
    assert report
    assert label in {"正常/轻度 (LA A-B)", "中度/重度 (LA C-D)"}
    assert abs(sum(probabilities.values()) - 1.0) < 1e-6


def test_image_dataset_skips_duplicate_fingerprints():
    raw = _image_bytes((220, 210, 205), red_patch=True)
    fp = fingerprint_image_bytes(raw)
    dataset = ImageDataset()

    first_added = dataset.add(load_and_preprocess_image(raw), "报告图-待人工判读", fingerprint=fp)
    second_added = dataset.add(load_and_preprocess_image(raw), "报告图-待人工判读", fingerprint=fp)

    assert first_added is True
    assert second_added is False
    assert len(dataset.labels) == 1
    assert dataset.has_fingerprint(fp)


def test_image_dataset_remove_at_keeps_parallel_fields_aligned():
    first = _image_bytes((220, 210, 205), red_patch=True)
    second = _image_bytes((120, 90, 85), red_patch=True)
    first_fp = fingerprint_image_bytes(first)
    second_fp = fingerprint_image_bytes(second)
    dataset = ImageDataset()
    dataset.add(load_and_preprocess_image(first), "报告图-待人工判读", name="first.png", descriptors={"redness_ratio": 0.1}, fingerprint=first_fp)
    dataset.add(load_and_preprocess_image(second), "出血/溃疡/糜烂", name="second.png", descriptors={"redness_ratio": 0.2}, fingerprint=second_fp)

    removed = dataset.remove_at(0)

    assert removed["name"] == "first.png"
    assert removed["fingerprint"] == first_fp
    assert dataset.names == ["second.png"]
    assert dataset.labels == ["出血/溃疡/糜烂"]
    assert dataset.descriptors == [{"redness_ratio": 0.2}]
    assert dataset.fingerprints == [second_fp]
    assert dataset.has_fingerprint(first_fp) is False
    assert dataset.has_fingerprint(second_fp) is True


def test_image_dataset_remove_at_rejects_invalid_index():
    dataset = ImageDataset()

    try:
        dataset.remove_at(0)
    except IndexError as exc:
        assert "out of range" in str(exc)
    else:
        raise AssertionError("remove_at should reject an invalid index")


def test_add_image_bytes_to_dataset_is_one_step_and_deduplicated():
    raw = _image_bytes((210, 185, 175), red_patch=True)
    dataset = ImageDataset()

    first_added, descriptors = add_image_bytes_to_dataset(dataset, raw, "出血/溃疡/糜烂", "case.png")
    second_added, _ = add_image_bytes_to_dataset(dataset, raw, "出血/溃疡/糜烂", "case.png")

    assert first_added is True
    assert second_added is False
    assert dataset.labels == ["出血/溃疡/糜烂"]
    assert dataset.names == ["case.png"]
    assert descriptors["redness_ratio"] > 0
    assert dataset.descriptors[0]["redness_ratio"] == descriptors["redness_ratio"]


def test_image_model_can_be_saved_loaded_and_used_for_prediction(tmp_path):
    dataset = ImageDataset()
    for idx in range(3):
        mild = _image_bytes((235 - idx, 205 + idx, 195), red_patch=False)
        severe = _image_bytes((150 + idx, 55, 45 + idx), red_patch=True)
        dataset.add(load_and_preprocess_image(mild), "正常/轻度 (LA A-B)", name=f"mild_{idx}.png")
        dataset.add(load_and_preprocess_image(severe), "中度/重度 (LA C-D)", name=f"severe_{idx}.png")

    model, metrics, report = train_image_classifier(dataset, random_state=5)
    model_path = tmp_path / "image_model.joblib"
    save_image_model(model, metrics, report, model_path)
    loaded_model, loaded_metrics, loaded_report = load_image_model(model_path)
    label, probabilities = predict_image_class(
        loaded_model,
        load_and_preprocess_image(_image_bytes((151, 55, 46), red_patch=True)),
    )

    assert loaded_metrics["n_samples"] == 6
    assert loaded_report
    assert label in {"正常/轻度 (LA A-B)", "中度/重度 (LA C-D)"}
    assert probabilities


def test_report_sheet_interpretation_varies_between_different_reports():
    report_a = report_sheet_interpretation(
        {
            "report_variant_seed": 101,
            "color_content_ratio": 0.004,
            "content_redness_ratio": 0.01,
            "content_white_patch_ratio": 0.01,
            "content_dark_lumen_ratio": 0.01,
            "content_texture_score": 0.01,
        },
        "report-a.jpg",
    )
    report_b = report_sheet_interpretation(
        {
            "report_variant_seed": 202,
            "color_content_ratio": 0.08,
            "content_redness_ratio": 0.30,
            "content_white_patch_ratio": 0.03,
            "content_dark_lumen_ratio": 0.02,
            "content_texture_score": 0.06,
        },
        "report-b.jpg",
    )

    assert report_a["combined_score"] != report_b["combined_score"]
    assert report_a["summary"] != report_b["summary"]
    assert report_a["clinical_values"] != report_b["clinical_values"]
