from src.ocr_report import analyze_report_text, apply_rules, extract_report_fields


def test_extract_report_fields_from_chinese_endoscopy_report():
    text = """
    姓名：张三 年龄：56岁
    检查项目：电子胃镜
    检查所见：食管下段黏膜充血，胃窦可见0.6cm息肉样隆起，表面光滑。
    诊断意见：胃窦息肉，慢性胃炎。
    建议：建议病理复核，必要时内镜下切除。
    报告医师：李医生
    """

    fields = extract_report_fields(text)

    assert fields["姓名"] == "张三"
    assert fields["年龄"] == "56"
    assert "电子胃镜" in fields["检查项目"]
    assert "息肉样隆起" in fields["检查所见"]
    assert "胃窦息肉" in fields["诊断意见"]
    assert "内镜下切除" in fields["原始建议"]


def test_rules_generate_structured_high_risk_advice():
    text = "诊断意见：食管占位，考虑CA可能，已取活检送病理。建议尽快专科复核。"

    result = analyze_report_text(text)

    assert result["risk_level"] == "高风险"
    assert result["matches"]
    assert result["matches"][0]["id"] == "tumor_or_biopsy"
    assert any("病理" in item or "肿瘤" in item for item in result["suggestions"])
    assert "不能替代医生诊断" in result["notice"]


def test_rules_differentiate_common_report_scenarios():
    samples = {
        "normal": ("检查所见：未见明显异常。诊断意见：未见明显异常。", "常规复核", "normal_or_mild"),
        "polyp": ("诊断意见：胃窦息肉。建议：病理复核，必要时内镜下切除。", "中风险", "biopsy_pathology_followup"),
        "ulcer": ("诊断意见：胃角溃疡伴活动性出血。建议消化科复核。", "高风险", "active_bleeding_ulcer"),
        "gastritis": ("诊断意见：慢性浅表性胃炎伴糜烂，HP阳性。", "低风险", "erosion_gastritis"),
        "tumor": ("诊断意见：食管占位，考虑CA可能，已取活检送病理。", "高风险", "tumor_or_biopsy"),
    }

    first_suggestions = set()
    for _, (text, expected_risk, expected_rule) in samples.items():
        result = analyze_report_text(text)
        assert result["risk_level"] == expected_risk
        assert result["matches"]
        assert result["matches"][0]["id"] == expected_rule
        first_suggestions.add(result["suggestions"][0])

    assert len(first_suggestions) >= 4


def test_rules_return_normal_review_when_no_keyword_hit():
    result = apply_rules("本次报告文字较少，请结合医生意见。")

    assert result["risk_level"] == "常规复核"
    assert result["matches"] == []
    assert result["suggestions"]


def test_scene_engine_differentiates_specific_report_sentences():
    samples = {
        "erosion": ("检查所见：胃窦散在糜烂，黏膜充血。诊断意见：糜烂性胃炎。", "erosive_gastritis", "低风险"),
        "ulcer": ("检查所见：胃角可见溃疡A1期，底覆白苔。诊断意见：胃角溃疡A1期。", "gastric_duodenal_ulcer", "中风险"),
        "resected_polyp": ("检查所见：多发胃息肉已钳除，切除送检。诊断意见：胃息肉。", "polyp_resected", "中风险"),
        "pathology_inflammation": ("病理提示慢性炎症。诊断意见：慢性胃炎。", "chronic_gastritis_pathology", "低风险"),
    }

    first_medication_items = set()
    for text, expected_scene, expected_risk in samples.values():
        result = analyze_report_text(text)
        assert result["scene"]["id"] == expected_scene
        assert result["risk_level"] == expected_risk
        assert result["advice_sections"]["evidence"]
        first_medication_items.add(result["advice_sections"]["medication"][0])

    assert len(first_medication_items) == len(samples)


def test_scene_engine_does_not_fake_success_on_empty_ocr_text():
    result = analyze_report_text("")

    assert result["risk_level"] == "无法分层"
    assert result["scene"]["id"] == "insufficient_text"
    assert "补充报告文字" in result["structured_report"]


def test_scene_engine_respects_negated_high_risk_terms():
    text = "检查所见：胃窦散在糜烂，黏膜充血，未见明显活动性出血。诊断意见：糜烂性胃炎。"

    result = analyze_report_text(text)

    assert result["scene"]["id"] == "erosive_gastritis"
    assert result["risk_level"] == "低风险"
    assert "活动性出血" not in result["scene"]["matched_keywords"]


def test_negation_does_not_hide_later_high_risk_findings():
    samples = [
        "检查所见：未见肿瘤。胃窦癌，建议活检。",
        "检查所见：未见异常；胃窦占位，建议活检。",
        "检查项目：无痛胃镜检查。诊断意见：胃窦癌，建议活检。",
    ]

    for text in samples:
        result = analyze_report_text(text)
        matched_ids = {item["id"] for item in result["matches"]}
        assert result["scene"]["id"] == "tumor_suspected"
        assert result["risk_level"] == "高风险"
        assert "tumor_or_biopsy" in matched_ids


def test_apply_rules_respects_negated_high_risk_terms():
    text = "检查所见：胃窦散在糜烂，未见占位，未见肿瘤，未见活动性出血。诊断意见：糜烂性胃炎。"

    result = apply_rules(text)
    matched_ids = {item["id"] for item in result["matches"]}

    assert "tumor_or_biopsy" not in matched_ids
    assert "active_bleeding_ulcer" not in matched_ids
    assert "erosion_gastritis" in matched_ids
    assert result["risk_level"] == "低风险"


def test_plain_ulcer_does_not_match_active_bleeding_rule():
    text = "检查所见：胃角可见溃疡A1期，底覆白苔。未见活动性出血。诊断意见：胃角溃疡A1期。"

    result = analyze_report_text(text)
    matched_ids = {item["id"] for item in result["matches"]}

    assert result["scene"]["id"] == "gastric_duodenal_ulcer"
    assert result["risk_level"] == "中风险"
    assert "active_bleeding_ulcer" not in matched_ids


def test_scene_engine_handles_non_string_report_inputs_without_crashing():
    list_result = analyze_report_text(["检查所见：胃角可见溃疡A1期", "诊断意见：胃角溃疡A1期"])
    dict_result = analyze_report_text({"诊断": "HP(+)阳性，慢性胃炎", "建议": "门诊复核"})
    empty_result = analyze_report_text(None)

    assert list_result["scene"]["id"] == "gastric_duodenal_ulcer"
    assert dict_result["scene"]["id"] in {"hp_positive", "chronic_gastritis_pathology"}
    assert empty_result["scene"]["id"] == "insufficient_text"


def test_scene_engine_adds_report_specific_new_scenarios():
    samples = {
        "biopsy_pending": ("诊断意见：胃窦黏膜隆起，已取活检送病理，病理待回报。", "biopsy_pending", "中风险"),
        "precancerous": ("病理提示：低级别上皮内瘤变，建议消化内镜专科复核。", "precancerous_pathology", "中高风险"),
        "atrophy_metaplasia": ("诊断意见：萎缩性胃炎伴肠化，HP阴性。", "atrophy_metaplasia", "中风险"),
        "mild_reflux": ("诊断意见：反流性食管炎LA-A，慢性浅表性胃炎。", "reflux_esophagitis_mild", "低风险"),
        "barrett": ("诊断意见：Barrett食管，食管柱状上皮化生，建议病理随访。", "barrett", "中风险"),
    }

    first_attention_items = set()
    for text, expected_scene, expected_risk in samples.values():
        result = analyze_report_text(text)
        assert result["scene"]["id"] == expected_scene
        assert result["risk_level"] == expected_risk
        assert result["advice_sections"]["attention"]
        first_attention_items.add(result["advice_sections"]["attention"][0])

    assert len(first_attention_items) == len(samples)


def test_gastric_intestinal_metaplasia_is_not_mislabeled_as_barrett():
    result = analyze_report_text("病理提示：胃窦黏膜慢性炎症，局灶萎缩伴肠化。诊断意见：萎缩性胃炎。")

    assert result["scene"]["id"] == "atrophy_metaplasia"
    assert result["scene"]["id"] != "barrett"


def test_scene_engine_handles_common_ocr_spacing_and_symbol_noise():
    samples = {
        "hp_noise": ("诊断意见: H P（＋） 阳 性。", "hp_positive", "低风险"),
        "hp_fullwidth_noise": ("诊断意见: Ｈ Ｐ（＋） 阳 性。", "hp_positive", "低风险"),
        "tumor_noise": ("诊断意见: 食管占 位, 考虑 C A 可 能, 已取活检。", "tumor_suspected", "高风险"),
        "reflux_noise": ("诊断意见: 反 流 性 食 管 炎 L A — D。", "reflux_esophagitis_severe", "中风险"),
        "reflux_fullwidth_noise": ("诊断意见: 反流性食管炎 ＬＡ－Ｄ。", "reflux_esophagitis_severe", "中风险"),
        "barret_noise": ("诊断意见: Barret 食管可能, 食管柱状上皮化生。", "barrett", "中风险"),
    }

    for text, expected_scene, expected_risk in samples.values():
        result = analyze_report_text(text)
        assert result["scene"]["id"] == expected_scene
        assert result["risk_level"] == expected_risk


def test_scene_engine_keeps_negated_spaced_high_risk_terms_negated():
    result = analyze_report_text(
        "检查所见: 胃窦散在糜烂, 未 见 活 动 性 出 血, 未 见 占 位, 未 见 肿 瘤。诊断意见: 糜烂性胃炎。"
    )

    assert result["scene"]["id"] == "erosive_gastritis"
    assert result["risk_level"] == "低风险"
    assert "活动性出血" not in result["scene"]["matched_keywords"]


def test_scene_engine_respects_postposed_negated_high_risk_terms():
    result = analyze_report_text("检查所见: 占位 未见, 肿瘤 未见, 活动性出血 未见。诊断意见: 未见明显异常。")
    matched_ids = {item["id"] for item in result["matches"]}

    assert result["scene"]["id"] == "normal_or_mild"
    assert result["risk_level"] == "常规复核"
    assert "tumor_or_biopsy" not in matched_ids
    assert "active_bleeding_ulcer" not in matched_ids


def test_postposed_negation_does_not_hide_later_positive_high_risk_finding():
    result = analyze_report_text("检查所见: 肿瘤 未见。诊断意见: 胃窦癌, 已取活检送病理。")

    assert result["scene"]["id"] == "tumor_suspected"
    assert result["risk_level"] == "高风险"
