import csv
from pathlib import Path

from src.training_dataset_builder import SplitConfig, default_doctor_dataset_root, prepare_doctor_confirmed_dataset
from src.training_samples import append_training_sample


def _add_sample(root: Path, label: str, idx: int):
    return append_training_sample(
        root=root,
        image_bytes=f"{label}-{idx}".encode(),
        image_name=f"{label}-{idx}.jpg",
        source_label=f"{label}｜test",
        feedback_status="AI正确",
        doctor_note="医生确认样本",
        quality={
            "quality_level": "可用",
            "material_gate": {
                "material_type": "清晰内镜图",
                "analysis_route": "图像检测优先",
                "image_model_allowed": True,
                "yolo_allowed": True,
            },
        },
        report_text="诊断意见：测试样本",
        yolo_detection={"available": True, "findings": [{"confidence": 0.6}]},
        multiclass_result={"label_id": label, "confidence": 0.7},
        fusion_result={
            "final_scene": f"{label}-scene",
            "risk_level": "中风险",
            "concordance_status": "图文一致",
            "primary_basis": "测试融合",
            "conflicts": [f"{label}-conflict-check"],
            "source_status": {"report_text": "可用", "image_model": "可用"},
        },
    )


def test_prepare_doctor_confirmed_dataset_builds_imagefolder_and_metadata(tmp_path):
    for idx in range(4):
        _add_sample(tmp_path, "polyp", idx)
    for idx in range(3):
        _add_sample(tmp_path, "normal", idx)

    summary = prepare_doctor_confirmed_dataset(
        root=tmp_path,
        split_config=SplitConfig(train_ratio=0.5, val_ratio=0.25, test_ratio=0.25, seed=7),
    )
    out_root = default_doctor_dataset_root(tmp_path)
    metadata = out_root / "metadata.csv"

    assert summary["total_samples"] == 7
    assert summary["label_counts"] == {"normal": 3, "polyp": 4}
    assert summary["missing_labels"]
    assert metadata.exists()
    assert (out_root / "DATASET_CARD.md").exists()
    assert (out_root / "train" / "polyp").is_dir()
    assert (out_root / "val" / "normal").is_dir()
    assert (out_root / "test" / "normal").is_dir()

    with metadata.open("r", newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    assert len(rows) == 7
    assert {row["label"] for row in rows} == {"normal", "polyp"}
    assert all("/" in row["target_image"] for row in rows)
    assert all(row["source_image"] for row in rows)
    assert all(row["report_text_present"] == "True" for row in rows)
    assert all(row["fusion_concordance_status"] == "图文一致" for row in rows)
    assert all(row["fusion_primary_basis"] == "测试融合" for row in rows)
    assert all("conflict-check" in row["fusion_conflicts_json"] for row in rows)
    assert all("report_text" in row["fusion_source_status_json"] for row in rows)


def test_prepare_doctor_confirmed_dataset_skips_missing_source_images(tmp_path):
    row = _add_sample(tmp_path, "polyp", 1)
    source = default_doctor_dataset_root(tmp_path).parents[1] / "doctor_confirmed_samples" / row["relative_image_path"]
    source.unlink()

    summary = prepare_doctor_confirmed_dataset(root=tmp_path)

    assert summary["total_samples"] == 0
    assert summary["skipped_count"] == 1
