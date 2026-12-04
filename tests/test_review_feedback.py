from __future__ import annotations

from src.review_feedback import append_feedback, build_feedback_row, load_feedback_rows


def test_feedback_roundtrip(tmp_path):
    target = tmp_path / "feedback.csv"
    row = build_feedback_row(
        image_name="case01.jpg",
        image_hash="abc123",
        ai_result="疑似息肉｜YOLO疑似区域 1",
        feedback_status="AI正确",
        corrected_label="息肉/隆起病变",
        doctor_note="框选位置正确，建议进入学习库。",
        yolo_detection={"findings": [{"confidence": 0.81}]},
        standard_label="polyp",
        training_sample_saved=True,
        training_sample_path="images/polyp/abc.jpg",
    )

    append_feedback(row, target)
    rows = load_feedback_rows(target)

    assert len(rows) == 1
    assert rows[0]["image_name"] == "case01.jpg"
    assert rows[0]["feedback_status"] == "AI正确"
    assert rows[0]["finding_count"] == "1"
    assert rows[0]["max_confidence"] == "0.81"
    assert rows[0]["standard_label"] == "polyp"
    assert rows[0]["training_sample_saved"] == "True"
    assert rows[0]["training_sample_path"] == "images/polyp/abc.jpg"


def test_load_feedback_rows_returns_latest_rows(tmp_path):
    target = tmp_path / "feedback.csv"
    for idx in range(3):
        append_feedback(
            build_feedback_row(
                image_name=f"case{idx}.jpg",
                image_hash=str(idx),
                ai_result="待复核",
                feedback_status="待进一步复核",
                corrected_label="正常/轻微异常",
                doctor_note="",
                yolo_detection={"findings": []},
            ),
            target,
        )

    rows = load_feedback_rows(target, limit=2)

    assert [row["image_name"] for row in rows] == ["case1.jpg", "case2.jpg"]
