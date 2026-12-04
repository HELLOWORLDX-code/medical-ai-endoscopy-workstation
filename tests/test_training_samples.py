from src.training_samples import (
    append_training_sample,
    audit_training_sample_queue,
    build_training_queue_audit_report,
    default_training_label_for_feedback,
    load_training_manifest,
    map_review_label_to_standard,
    should_auto_save_training_sample,
    standard_label_option_index,
    summarize_training_samples,
)


def test_review_label_mapping_to_standard_multiclass_labels():
    assert map_review_label_to_standard("疑似肿瘤/占位/需活检")["standard_label"] == "tumor_suspected"
    assert map_review_label_to_standard("静脉曲张/出血风险")["standard_label"] == "varices"
    assert map_review_label_to_standard("报告图-待人工判读")["standard_label"] == "low_quality"
    unknown = map_review_label_to_standard("未知标签")
    assert unknown["standard_label"] == "low_quality"
    assert "医生重新确认" in unknown["label_mapping_note"]
    assert map_review_label_to_standard("ulcer｜胃/十二指肠溃疡")["standard_label"] == "ulcer"
    assert standard_label_option_index("疑似肿瘤/占位/需活检") >= 0


def test_false_positive_feedback_defaults_to_negative_training_label():
    assert should_auto_save_training_sample("误报") is True
    assert default_training_label_for_feedback("polyp｜息肉/隆起病变", "误报") == "normal"
    assert map_review_label_to_standard(default_training_label_for_feedback("polyp｜息肉/隆起病变", "误报"))["standard_label"] == "normal"
    assert default_training_label_for_feedback("polyp｜息肉/隆起病变", "AI正确").startswith("polyp")


def test_append_training_sample_persists_image_and_manifest(tmp_path):
    row = append_training_sample(
        root=tmp_path,
        image_bytes=b"fake-image-bytes",
        image_name="case01.jpg",
        source_label="疑似肿瘤/占位/需活检",
        feedback_status="标签修改",
        doctor_note="医生确认疑似占位。",
        quality={
            "quality_level": "可用",
            "material_gate": {
                "material_type": "清晰内镜图",
                "analysis_route": "图像检测优先",
                "image_model_allowed": True,
                "yolo_allowed": True,
                "reasons": ["质量可用"],
                "suggestions": ["继续检测"],
            },
        },
        report_text="诊断意见：食管占位，已取活检。",
        yolo_detection={"available": True, "mode": "默认模式", "findings": [{"confidence": 0.73}]},
        multiclass_result={
            "label_id": "tumor_suspected",
            "label": "疑似肿瘤/占位",
            "confidence": 0.81,
            "top_predictions": [{"label_id": "tumor_suspected", "confidence": 0.81}],
        },
        fusion_result={
            "final_scene": "疑似肿瘤/占位",
            "risk_level": "高风险",
            "concordance_status": "图文一致",
            "primary_basis": "图文融合",
            "conflicts": [],
            "source_status": {"report_text": "可用", "image_model": "可用"},
        },
    )

    rows = load_training_manifest(tmp_path)
    summary = summarize_training_samples(tmp_path)

    assert row["standard_label"] == "tumor_suspected"
    assert rows[0]["standard_label"] == "tumor_suspected"
    assert rows[0]["report_text_present"] == "True"
    assert rows[0]["analysis_route"] == "图像检测优先"
    assert rows[0]["image_model_allowed"] == "True"
    assert rows[0]["yolo_available"] == "True"
    assert rows[0]["yolo_mode"] == "默认模式"
    assert rows[0]["yolo_findings"] == "1"
    assert "confidence" in rows[0]["yolo_findings_json"]
    assert rows[0]["multiclass_label"] == "疑似肿瘤/占位"
    assert "tumor_suspected" in rows[0]["multiclass_top_predictions_json"]
    assert rows[0]["fusion_final_scene"] == "疑似肿瘤/占位"
    assert rows[0]["fusion_risk_level"] == "高风险"
    assert rows[0]["fusion_concordance_status"] == "图文一致"
    assert "report_text" in rows[0]["fusion_source_status_json"]
    assert "/" in rows[0]["relative_image_path"]
    assert "\\" not in rows[0]["relative_image_path"]
    assert summary["sample_count"] == 1
    assert summary["label_counts"]["tumor_suspected"] == 1
    image_path = tmp_path / "runtime" / "doctor_confirmed_samples" / rows[0]["relative_image_path"]
    assert image_path.exists()


def test_training_manifest_limit_returns_latest_rows(tmp_path):
    for idx in range(3):
        append_training_sample(
            root=tmp_path,
            image_bytes=f"image-{idx}".encode(),
            image_name=f"case{idx}.png",
            source_label="正常/轻度 (LA A-B)",
            feedback_status="AI正确",
        )

    rows = load_training_manifest(tmp_path, limit=2)

    assert len(rows) == 2
    assert rows[0]["image_name"] == "case1.png"
    assert rows[1]["image_name"] == "case2.png"


def test_duplicate_training_sample_is_not_repeated_in_manifest(tmp_path):
    kwargs = dict(
        root=tmp_path,
        image_bytes=b"same-image",
        image_name="case.png",
        source_label="polyp｜息肉/隆起病变",
        feedback_status="AI正确",
    )

    first = append_training_sample(**kwargs)
    second = append_training_sample(**kwargs)
    rows = load_training_manifest(tmp_path)

    assert first["standard_label"] == "polyp"
    assert second["duplicate_skipped"] is True
    assert len(rows) == 1


def test_training_manifest_upgrades_old_header_when_new_fusion_fields_are_added(tmp_path):
    manifest = tmp_path / "runtime" / "doctor_confirmed_samples" / "manifest.csv"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        "created_at,image_name,image_hash,source_label,standard_label,relative_image_path\n"
        "2026-01-01 00:00:00,old.jpg,oldhash,polyp,polyp,images/polyp/old.jpg\n",
        encoding="utf-8-sig",
    )

    append_training_sample(
        root=tmp_path,
        image_bytes=b"new-image",
        image_name="new.jpg",
        source_label="polyp｜息肉/隆起病变",
        feedback_status="AI正确",
        fusion_result={"final_scene": "息肉/隆起病变", "concordance_status": "仅图像"},
    )
    rows = load_training_manifest(tmp_path)

    assert len(rows) == 2
    assert "fusion_final_scene" in rows[0]
    assert rows[0]["fusion_final_scene"] == ""
    assert rows[1]["fusion_final_scene"] == "息肉/隆起病变"
    assert rows[1]["fusion_concordance_status"] == "仅图像"


def test_audit_training_sample_queue_reports_conflicts_quality_blocks_and_label_gaps(tmp_path):
    append_training_sample(
        root=tmp_path,
        image_bytes=b"polyp-conflict",
        image_name="conflict.jpg",
        source_label="polyp｜息肉/隆起病变",
        feedback_status="漏检",
        quality={"material_gate": {"material_type": "清晰内镜图", "image_model_allowed": True, "yolo_allowed": True}},
        report_text="诊断意见：未见明显异常。",
        yolo_detection={"available": True, "findings": [{"confidence": 0.86}]},
        fusion_result={
            "final_scene": "图文不一致，需医生复核",
            "risk_level": "图文不一致，需医生复核",
            "concordance_status": "图文不一致，需医生复核",
            "primary_basis": "图文冲突复核",
            "conflicts": ["报告文字未提示息肉/隆起，但YOLO发现高可信疑似息肉区域。"],
        },
    )
    append_training_sample(
        root=tmp_path,
        image_bytes=b"bad-report",
        image_name="report.jpg",
        source_label="未知标签",
        feedback_status="标签修改",
        quality={
            "material_gate": {
                "material_type": "报告单截图/纸质报告照片",
                "image_model_allowed": False,
                "yolo_allowed": False,
                "reasons": ["整张报告单不适合直接检测。"],
            }
        },
        fusion_result={"final_scene": "资料不足", "concordance_status": "资料不足"},
    )

    audit = audit_training_sample_queue(tmp_path, min_samples_per_label=2)
    report = build_training_queue_audit_report(audit)

    assert audit["sample_count"] == 2
    assert audit["conflict_count"] == 1
    assert audit["quality_blocked_count"] == 1
    assert audit["mapping_review_count"] == 1
    assert "normal" in audit["missing_labels"]
    assert audit["low_support_labels"] == ["polyp", "low_quality"]
    assert audit["concordance_counts"]["图文不一致，需医生复核"] == 1
    assert "学习队列审计报告" in report
    assert "图文不一致样本" in report
    assert "整张报告单不适合直接检测" in report
