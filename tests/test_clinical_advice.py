from src.clinical_advice import build_image_clinical_advice


def test_tumor_like_image_advice_prioritizes_biopsy_and_procedure_review():
    advice = build_image_clinical_advice(
        "疑似肿瘤/占位/需活检",
        {"redness_ratio": 0.12, "white_patch_ratio": 0.05, "dark_lumen_ratio": 0.14, "texture_score": 0.05},
        {"combined_score": 82.0},
    )

    assert "高度优先" in advice["urgency"]
    assert any("病理" in item or "活检" in item for item in advice["attention"])
    assert any("内镜下切除" in item or "外科手术" in item for item in advice["procedure_or_surgery"])
    assert "不构成诊断" in advice["disclaimer"]


def test_severe_gerd_advice_mentions_ppi_and_antireflux_surgery_review():
    advice = build_image_clinical_advice(
        "中度/重度 (LA C-D)",
        {"redness_ratio": 0.22, "white_patch_ratio": 0.11, "dark_lumen_ratio": 0.05, "texture_score": 0.05},
        {"combined_score": 78.0},
    )

    assert any("PPI" in item for item in advice["medication_discussion"])
    assert any("抗反流手术" in item for item in advice["procedure_or_surgery"])
    assert any("辛辣" in item for item in advice["diet_lifestyle"])


def test_barrett_advice_prioritizes_pathology_and_follow_up():
    advice = build_image_clinical_advice(
        "Barrett食管/需病理随访",
        {"redness_ratio": 0.10, "white_patch_ratio": 0.04, "dark_lumen_ratio": 0.05, "texture_score": 0.04},
        {"combined_score": 58.0},
    )

    assert "Barrett" in advice["urgency"]
    assert any("病理" in item for item in advice["attention"])
    assert any("内镜" in item for item in advice["procedure_or_surgery"])


def test_varices_advice_warns_against_simple_gerd_treatment():
    advice = build_image_clinical_advice(
        "静脉曲张/出血风险",
        {"redness_ratio": 0.14, "white_patch_ratio": 0.03, "dark_lumen_ratio": 0.09, "texture_score": 0.04},
        {"combined_score": 76.0},
    )

    assert "静脉曲张" in advice["urgency"]
    assert any("GERD" in item for item in advice["attention"])
    assert any("套扎" in item for item in advice["procedure_or_surgery"])


def test_report_sheet_advice_does_not_call_the_report_a_severe_disease():
    advice = build_image_clinical_advice(
        "报告图-待人工判读",
        {
            "redness_ratio": 0.22,
            "white_patch_ratio": 0.75,
            "dark_lumen_ratio": 0.03,
            "texture_score": 0.06,
            "report_sheet_like": 1.0,
        },
        {"combined_score": 25.0},
    )

    joined = "\n".join(advice["attention"] + advice["procedure_or_surgery"])

    assert "暂不按重病判断" in advice["urgency"]
    assert "AI不会把它直接判定为重病" in joined
    assert "仅凭整张报告单截图，不能判断是否需要手术" in joined
    assert "白斑/覆苔" not in joined
