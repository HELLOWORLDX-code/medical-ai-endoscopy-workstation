import csv
import shutil
from pathlib import Path

from src.dataset_quality_audit import audit_doctor_confirmed_dataset, build_dataset_audit_report
from src.model_readiness import REQUIRED_LABEL_IDS
from src.training_dataset_builder import SplitConfig, default_doctor_dataset_root, prepare_doctor_confirmed_dataset
from src.training_samples import append_training_sample


def _sample(root: Path, label: str, idx: int, image_bytes: bytes | None = None):
    return append_training_sample(
        root=root,
        image_bytes=image_bytes or f"{label}-{idx}".encode(),
        image_name=f"{label}-{idx}.jpg",
        source_label=f"{label}｜test",
        feedback_status="AI正确",
        doctor_note="医生确认",
        report_text="诊断意见：测试",
    )


def _complete_sample(root: Path, label: str, idx: int):
    return append_training_sample(
        root=root,
        image_bytes=f"{label}-complete-{idx}".encode(),
        image_name=f"{label}-{idx}.jpg",
        source_label=label,
        feedback_status="AI正确",
        doctor_note="医生确认标准样本",
        quality={
            "quality_level": "可用",
            "material_gate": {
                "material_type": "清晰内镜图",
                "analysis_route": "图像检测优先",
                "image_model_allowed": True,
                "yolo_allowed": True,
            },
        },
        report_text="诊断意见：医生确认测试样本。",
        yolo_detection={"available": True, "findings": [{"confidence": 0.7}]},
        multiclass_result={"label_id": label, "confidence": 0.8},
    )


def test_audit_reports_missing_labels_and_collection_priority(tmp_path):
    for idx in range(3):
        _sample(tmp_path, "polyp", idx)

    prepare_doctor_confirmed_dataset(
        root=tmp_path,
        split_config=SplitConfig(train_ratio=0.5, val_ratio=0.25, test_ratio=0.25, seed=1),
    )
    result = audit_doctor_confirmed_dataset(
        default_doctor_dataset_root(tmp_path),
        min_total_per_class=3,
        min_val_per_class=1,
        min_test_per_class=1,
    )

    assert result["passed"] is False
    assert result["status"] == "缺高风险类"
    assert "bleeding" in result["missing_high_risk_labels"]
    assert "normal" in result["missing_labels"]
    assert result["collection_priority"][0]["high_risk"] is True
    assert result["label_counts"]["polyp"] == 3


def test_audit_detects_cross_split_duplicate_hashes(tmp_path):
    for idx in range(4):
        _sample(tmp_path, "polyp", idx)

    prepare_doctor_confirmed_dataset(
        root=tmp_path,
        split_config=SplitConfig(train_ratio=0.5, val_ratio=0.25, test_ratio=0.25, seed=2),
    )
    metadata_path = default_doctor_dataset_root(tmp_path) / "metadata.csv"
    with metadata_path.open("r", newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    source_row = rows[0]
    duplicate_row = next(row for row in rows if row["split"] != source_row["split"])
    source_file = default_doctor_dataset_root(tmp_path) / source_row["target_image"]
    duplicate_file = default_doctor_dataset_root(tmp_path) / duplicate_row["target_image"]
    duplicate_file.write_bytes(source_file.read_bytes())
    duplicate_row["image_hash"] = "wrong-metadata-hash"
    with metadata_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    result = audit_doctor_confirmed_dataset(
        default_doctor_dataset_root(tmp_path),
        min_total_per_class=1,
        min_val_per_class=0,
        min_test_per_class=0,
    )

    assert result["status"] == "需清理重复"
    assert result["duplicate_leakage"]
    assert result["duplicate_leakage"][0]["image_hash"] == rows[0]["image_hash"]


def test_audit_detects_unknown_labels(tmp_path):
    data_root = tmp_path / "runtime" / "doctor_confirmed_datasets" / "endoscopy_multiclass"
    unknown_dir = data_root / "train" / "unexpected_label"
    unknown_dir.mkdir(parents=True)
    image_path = unknown_dir / "case.jpg"
    image_path.write_bytes(b"not-a-real-image-but-counted-by-extension")

    result = audit_doctor_confirmed_dataset(
        data_root,
        min_total_per_class=1,
        min_val_per_class=0,
        min_test_per_class=0,
    )

    assert result["unknown_labels"] == {"unexpected_label": 1}
    assert any(gate["项目"] == "未知标签" and gate["ok"] is False for gate in result["gates"])


def test_audit_recomputes_metadata_hash_and_detects_cross_label_duplicates(tmp_path):
    for idx in range(2):
        _sample(tmp_path, "polyp", idx, image_bytes=b"same-real-image")

    prepare_doctor_confirmed_dataset(
        root=tmp_path,
        split_config=SplitConfig(train_ratio=0.5, val_ratio=0.5, test_ratio=0, seed=3),
    )
    data_root = default_doctor_dataset_root(tmp_path)
    metadata_path = data_root / "metadata.csv"
    with metadata_path.open("r", newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    source_file = data_root / rows[0]["target_image"]
    target_dir = data_root / "val" / "normal"
    target_dir.mkdir(parents=True, exist_ok=True)
    copied = target_dir / "normal_duplicate.jpg"
    shutil.copy2(source_file, copied)
    rows.append(
        {
            **rows[0],
            "split": "val",
            "label": "normal",
            "image_hash": "wrong-metadata-hash",
            "target_image": str(copied.relative_to(data_root)).replace("\\", "/"),
        }
    )
    with metadata_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    result = audit_doctor_confirmed_dataset(
        data_root,
        min_total_per_class=1,
        min_val_per_class=0,
        min_test_per_class=0,
    )

    assert result["status"] == "需清理重复"
    assert result["duplicate_leakage"]
    labels = {location["label"] for location in result["duplicate_leakage"][0]["locations"]}
    assert {"normal", "polyp"}.issubset(labels)


def test_audit_requires_case_metadata_not_only_imagefolder_counts(tmp_path):
    data_root = tmp_path / "runtime" / "doctor_confirmed_datasets" / "endoscopy_multiclass"
    for label in REQUIRED_LABEL_IDS:
        label_dir = data_root / "train" / label
        label_dir.mkdir(parents=True, exist_ok=True)
        (label_dir / f"{label}.jpg").write_bytes(f"{label}-image".encode())

    result = audit_doctor_confirmed_dataset(
        data_root,
        min_total_per_class=1,
        min_val_per_class=0,
        min_test_per_class=0,
    )

    assert result["status"] == "病例字段不完整"
    assert result["metadata_completeness_rate"] == 0.0
    assert any(gate["项目"] == "病例字段完整度" and gate["ok"] is False for gate in result["gates"])
    assert result["metadata_incomplete_examples"]


def test_audit_reports_metadata_field_coverage_and_markdown(tmp_path):
    _complete_sample(tmp_path, "polyp", 1)

    prepare_doctor_confirmed_dataset(
        root=tmp_path,
        split_config=SplitConfig(train_ratio=1, val_ratio=0, test_ratio=0, seed=4),
    )
    result = audit_doctor_confirmed_dataset(
        default_doctor_dataset_root(tmp_path),
        min_total_per_class=1,
        min_val_per_class=0,
        min_test_per_class=0,
    )
    report = build_dataset_audit_report(result)
    coverage_by_key = {item["key"]: item for item in result["metadata_field_coverage"]}

    assert result["metadata_completeness_rate"] == 1.0
    assert coverage_by_key["doctor_note"]["rate"] == 1.0
    assert coverage_by_key["report_text_present"]["rate"] == 1.0
    assert "病例字段完整度" in report
    assert "多病种内镜模型训练前数据标准验收报告" in report


def test_audit_rejects_metadata_rows_when_target_image_is_missing(tmp_path):
    data_root = tmp_path / "runtime" / "doctor_confirmed_datasets" / "endoscopy_multiclass"
    data_root.mkdir(parents=True)
    metadata_path = data_root / "metadata.csv"
    columns = ["split", "label", "image_hash", "target_image", "doctor_note", "quality_level", "material_type", "analysis_route", "report_text_present"]
    rows = [
        {
            "split": "train",
            "label": label,
            "image_hash": f"missing-{label}",
            "target_image": f"train/{label}/{label}.jpg",
            "doctor_note": "医生确认",
            "quality_level": "可用",
            "material_type": "清晰内镜图",
            "analysis_route": "图像检测优先",
            "report_text_present": "True",
        }
        for label in REQUIRED_LABEL_IDS
    ]
    with metadata_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    result = audit_doctor_confirmed_dataset(
        data_root,
        min_total_per_class=1,
        min_val_per_class=0,
        min_test_per_class=0,
    )
    report = build_dataset_audit_report(result)

    assert result["status"] == "图片缺失"
    assert result["total_samples"] == 0
    assert len(result["missing_target_images"]) == len(REQUIRED_LABEL_IDS)
    assert any(gate["项目"] == "metadata图片存在" and gate["ok"] is False for gate in result["gates"])
    assert "metadata登记但图片缺失" in report


def test_audit_detects_unregistered_real_images_when_metadata_exists(tmp_path):
    _complete_sample(tmp_path, "polyp", 1)
    prepare_doctor_confirmed_dataset(
        root=tmp_path,
        split_config=SplitConfig(train_ratio=1, val_ratio=0, test_ratio=0, seed=5),
    )
    data_root = default_doctor_dataset_root(tmp_path)
    orphan_dir = data_root / "train" / "unexpected_label"
    orphan_dir.mkdir(parents=True)
    (orphan_dir / "orphan.jpg").write_bytes(b"not-in-metadata")

    result = audit_doctor_confirmed_dataset(
        data_root,
        min_total_per_class=1,
        min_val_per_class=0,
        min_test_per_class=0,
    )
    report = build_dataset_audit_report(result)

    assert result["status"] == "目录未登记图片"
    assert result["unregistered_images"]
    assert result["unknown_labels"] == {"unexpected_label": 1}
    assert any(gate["项目"] == "真实目录已登记" and gate["ok"] is False for gate in result["gates"])
    assert "真实目录中未登记图片" in report


def test_audit_rejects_invalid_split_and_does_not_count_it(tmp_path):
    data_root = tmp_path / "runtime" / "doctor_confirmed_datasets" / "endoscopy_multiclass"
    image_dir = data_root / "train" / "normal"
    image_dir.mkdir(parents=True)
    image_path = image_dir / "case.jpg"
    image_path.write_bytes(b"normal-case")
    metadata_path = data_root / "metadata.csv"
    columns = ["split", "label", "image_hash", "target_image", "doctor_note", "quality_level", "material_type", "analysis_route", "report_text_present"]
    with metadata_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerow(
            {
                "split": "dev",
                "label": "normal",
                "image_hash": "placeholder",
                "target_image": "train/normal/case.jpg",
                "doctor_note": "医生确认",
                "quality_level": "可用",
                "material_type": "清晰内镜图",
                "analysis_route": "图像检测优先",
                "report_text_present": "True",
            }
        )

    result = audit_doctor_confirmed_dataset(
        data_root,
        min_total_per_class=1,
        min_val_per_class=0,
        min_test_per_class=0,
    )

    assert result["status"] == "集合划分非法"
    assert result["total_samples"] == 0
    assert result["invalid_split_rows"][0]["split"] == "dev"
    assert "normal" in result["missing_labels"]
    assert any(gate["项目"] == "集合划分合法" and gate["ok"] is False for gate in result["gates"])


def test_audit_rejects_metadata_label_split_mismatch_with_real_imagefolder(tmp_path):
    data_root = tmp_path / "runtime" / "doctor_confirmed_datasets" / "endoscopy_multiclass"
    image_dir = data_root / "train" / "polyp"
    image_dir.mkdir(parents=True)
    image_path = image_dir / "case.jpg"
    image_path.write_bytes(b"polyp-case")
    metadata_path = data_root / "metadata.csv"
    columns = ["split", "label", "image_hash", "target_image", "doctor_note", "quality_level", "material_type", "analysis_route", "report_text_present"]
    with metadata_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerow(
            {
                "split": "val",
                "label": "normal",
                "image_hash": "placeholder",
                "target_image": "train/polyp/case.jpg",
                "doctor_note": "医生确认",
                "quality_level": "可用",
                "material_type": "清晰内镜图",
                "analysis_route": "图像检测优先",
                "report_text_present": "True",
            }
        )

    result = audit_doctor_confirmed_dataset(
        data_root,
        min_total_per_class=1,
        min_val_per_class=0,
        min_test_per_class=0,
    )
    report = build_dataset_audit_report(result)

    assert result["status"] == "目录标签不一致"
    assert result["total_samples"] == 0
    assert result["metadata_path_mismatches"]
    assert result["metadata_path_mismatches"][0]["metadata_label"] == "normal"
    assert result["metadata_path_mismatches"][0]["actual_label"] == "polyp"
    assert "normal" in result["missing_labels"]
    assert "polyp" in result["missing_labels"]
    assert any(gate["项目"] == "metadata与目录一致" and gate["ok"] is False for gate in result["gates"])
    assert "metadata与真实目录不一致" in report
