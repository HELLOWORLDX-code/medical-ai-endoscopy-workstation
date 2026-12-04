from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image
from core import model_manager
from core.inference_engine import _secondary_statuses
from core.report_generator import write_json, write_single_report
from core.review_manager import build_training_candidate_package, load_csv_rows, save_review
from core.rule_engine import (
    STATUS_ORDER,
    advice_for_status,
    fuse_image_and_report,
    load_endoscopy_rules,
    parse_report_text,
    rule_for_status,
)
from core.safety_guard import DISCLAIMER, safe_error_result
from core.safety_guard import assess_image_quality


class CoreContractTests(unittest.TestCase):
    def test_ultralytics_config_path_is_ascii_safe_on_windows(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            local = root / "中文用户"
            public = root / "Public"
            local.mkdir()
            public.mkdir()
            with patch.dict(
                os.environ,
                {"LOCALAPPDATA": str(local), "PUBLIC": str(public)},
                clear=False,
            ):
                config = model_manager._ultralytics_config_dir()
            if os.name == "nt":
                self.assertTrue(str(config).isascii())
            self.assertTrue(config.is_dir())

    def test_all_statuses_have_distinct_rules_and_disclaimer(self) -> None:
        titles = []
        for status in STATUS_ORDER:
            rule = rule_for_status(status)
            titles.append(rule["title"])
            self.assertTrue(rule["suggestion"])
            self.assertEqual(rule["disclaimer"], DISCLAIMER)
            self.assertEqual(advice_for_status(status)[-1], DISCLAIMER)
        self.assertEqual(len(titles), len(set(titles)))

    def test_report_scenarios_produce_different_suggestions(self) -> None:
        polyp = parse_report_text("检查所见：胃窦见息肉。诊断意见：胃息肉。")
        ulcer = parse_report_text("检查所见：十二指肠球部溃疡 A1期。")
        residue = parse_report_text("检查所见：胃内残渣较多，部分黏膜遮挡。")
        self.assertIn("polyp", polyp["extracted_terms"])
        self.assertIn("ulcer", ulcer["extracted_terms"])
        self.assertIn("residue", residue["extracted_terms"])
        self.assertNotEqual(polyp["report_suggestion"], ulcer["report_suggestion"])
        self.assertNotEqual(ulcer["report_suggestion"], residue["report_suggestion"])

    def test_catalog_rules_drive_distinct_report_advice(self) -> None:
        self.assertTrue(load_endoscopy_rules())
        bleeding = parse_report_text("检查所见：胃体活动性出血，见血痂。诊断意见：出血性溃疡。")
        barrett = parse_report_text("检查所见：食管下段Barrett黏膜。诊断意见：Barrett食管。")
        negated = parse_report_text("检查所见：未见活动性出血，未见静脉曲张。")

        self.assertIn("溃疡/出血/深部黏膜损伤", "；".join(bleeding["matched_rules"]))
        self.assertIn("Barrett食管", "；".join(barrett["matched_rules"]))
        self.assertNotEqual(bleeding["report_suggestion"], barrett["report_suggestion"])
        self.assertNotIn("溃疡/出血/深部黏膜损伤", "；".join(negated["matched_rules"]))

    def test_explicit_erosion_suppresses_generic_mild_rule(self) -> None:
        result = parse_report_text(
            "检查所见：胃窦黏膜充血、水肿，可见散在糜烂。诊断意见：慢性胃炎伴糜烂。"
        )
        matched = "；".join(result["matched_rules"])
        self.assertIn("糜烂/慢性胃炎/黏膜炎症", matched)
        self.assertNotIn("未见明显异常/轻度改变", matched)

    def test_same_scene_uses_case_evidence_without_random_variation(self) -> None:
        small = parse_report_text(
            "检查所见：胃窦见单发息肉，大小约6mm，已钳除。诊断意见：胃息肉。"
        )
        large = parse_report_text(
            "检查所见：胃体见多发息肉，最大约1.5cm，已活检待病理。诊断意见：胃息肉。"
        )
        repeated = parse_report_text(
            "检查所见：胃窦见单发息肉，大小约6mm，已钳除。诊断意见：胃息肉。"
        )

        self.assertEqual(small, repeated)
        self.assertNotEqual(small["report_suggestion"], large["report_suggestion"])
        self.assertEqual(small["case_evidence"]["locations"], ["胃窦"])
        self.assertEqual(large["case_evidence"]["locations"], ["胃体"])
        self.assertEqual(large["case_evidence"]["sizes"][0]["millimeters"], 15.0)
        self.assertTrue(
            any("达到或超过 10 mm" in item for item in large["report_suggestion"])
        )

    def test_non_lesion_measurements_do_not_trigger_large_lesion_advice(self) -> None:
        result = parse_report_text(
            "检查所见：食管胃结合部距门齿40cm，镜身直径9.8mm，未见息肉及占位。"
            "诊断意见：未见明显异常。"
        )

        self.assertEqual(result["case_evidence"]["sizes"], [])
        self.assertFalse(
            any("病灶尺寸达到或超过 10 mm" in item for item in result["report_suggestion"])
        )

    def test_lesion_size_context_survives_distance_and_scope_measurements(self) -> None:
        result = parse_report_text(
            "检查所见：食管胃结合部距门齿40cm，镜身直径9.8mm；"
            "胃体见息肉一枚，大小约1.5cm。诊断意见：胃息肉。"
        )

        self.assertEqual(result["case_evidence"]["sizes"], [{"text": "1.5cm", "millimeters": 15.0}])
        self.assertTrue(
            any("病灶尺寸达到或超过 10 mm" in item for item in result["report_suggestion"])
        )

    def test_ocr_negation_and_ascii_boundaries(self) -> None:
        negated = parse_report_text("检查所见：未见活动性出血，未见息肉，排除癌。")
        self.assertNotIn("bleeding", negated["extracted_terms"])
        self.assertNotIn("polyp", negated["extracted_terms"])
        self.assertNotIn("tumor_like", negated["extracted_terms"])
        self.assertIn("bleeding", negated["negated_terms"])
        cardia = parse_report_text("检查部位：cardia。诊断意见：慢性胃炎。")
        self.assertNotIn("tumor_like", cardia["extracted_terms"])

    def test_ocr_extracts_canonical_report_fields(self) -> None:
        result = parse_report_text(
            "姓名：张三　性别：男　年龄：58岁\n"
            "检查项目：无痛电子胃镜\n"
            "检查所见：胃窦见一处隆起。\n"
            "诊断意见：胃息肉。\n"
            "病理结果：慢性炎症。\n"
            "HP结果：阴性。\n"
            "建议：结合病理结果复核。"
        )
        fields = result["fields"]
        self.assertEqual(fields["姓名"], "张三")
        self.assertEqual(fields["年龄"], "58岁")
        self.assertEqual(fields["检查项目"], "无痛电子胃镜")
        self.assertIn("胃窦见一处隆起", fields["检查所见"])
        self.assertIn("胃息肉", fields["诊断意见"])
        self.assertIn("结合病理结果复核", fields["原始建议"])
        compact = parse_report_text("姓名：测试甲年龄：43岁性别：男检查项目：电子胃镜")
        self.assertEqual(compact["fields"]["姓名"], "测试甲")
        self.assertEqual(compact["fields"]["年龄"], "43岁")
        delimited = parse_report_text("患者姓名：测试乙，年龄：52岁；检查项目：电子肠镜")
        self.assertEqual(delimited["fields"]["姓名"], "测试乙")
        uncertain = parse_report_text("诊断意见：不能排除息肉。")
        self.assertIn("polyp", uncertain["extracted_terms"])

    def test_quality_gate_flags_report_like_image(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "report.png"
            Image.new("RGB", (600, 800), "white").save(image)
            quality = assess_image_quality(image)
            self.assertEqual(quality["level"], "insufficient")
            self.assertFalse(quality["is_usable"])

    def test_residue_is_retained_as_secondary_alert(self) -> None:
        fused = [
            {"class_name": "polyp", "confidence_level": "medium"},
            {"class_name": "residue", "confidence_level": "high"},
        ]
        self.assertEqual(
            _secondary_statuses(fused, "MEDIUM_PRIORITY_POLYP"),
            ["RESIDUE_HIGH"],
        )

    def test_image_report_fusion_covers_mismatch(self) -> None:
        image = {
            "status": "HIGH_PRIORITY_POLYP",
            "quality": {"issues": []},
        }
        report = parse_report_text("诊断意见：慢性胃炎。")
        fused = fuse_image_and_report(image, report)
        self.assertIn("未提及", fused["consistency"])
        self.assertEqual(fused["disclaimer"], DISCLAIMER)

    def test_error_result_has_stable_fields(self) -> None:
        result = safe_error_result("missing.jpg", "图片不存在", "ERROR_UNREADABLE")
        required = {
            "image",
            "status",
            "max_conf",
            "fused_results",
            "advice",
            "raw_predictions",
            "annotated_image",
            "json_path",
            "disclaimer",
        }
        self.assertTrue(required.issubset(result))
        self.assertEqual(result["disclaimer"], DISCLAIMER)

    def test_report_and_json_are_created(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            result = {
                "status_title": "无明确发现",
                "review_priority": "常规医生复核",
                "model_trigger_score": None,
                "model_trigger_score_available": False,
                "score_note": "本次未形成模型触发。",
                "image": "",
                "annotated_image": "",
                "findings": [],
                "fused_results": [],
                "quality": {"issues": []},
                "advice": ["仍需医生结合完整检查过程复核。", DISCLAIMER],
                "runtime_fingerprint": {
                    "models": {
                        "current_best": {
                            "path": "models/endoscopy_multiclass_current_best.pt",
                            "sha256": "ABCDEF1234567890",
                        }
                    },
                    "runtime_script": {
                        "path": "scripts/endoscopy_v24_ensemble_runtime.py",
                        "sha256": "1234567890ABCDEF",
                    },
                    "threshold_config": {
                        "path": "configs/threshold_config.json",
                        "sha256": "FEDCBA0987654321",
                    },
                },
                "disclaimer": DISCLAIMER,
            }
            report = write_single_report(result, root / "report.html")
            output_json = write_json(result, root / "result.json")
            self.assertTrue(report.is_file())
            self.assertTrue(output_json.is_file())
            self.assertIn(DISCLAIMER, report.read_text(encoding="utf-8"))
            text = report.read_text(encoding="utf-8")
            self.assertIn("AI分析草稿（待医生复核）", text)
            self.assertNotIn("运行指纹", text)
            self.assertNotIn("endoscopy_v24_ensemble_runtime.py", text)
            self.assertEqual(
                json.loads(output_json.read_text(encoding="utf-8"))["disclaimer"],
                DISCLAIMER,
            )

    def test_review_append_and_candidate_package(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "sample.jpg"
            image.write_bytes(b"test")
            review_csv = root / "doctor_review.csv"
            record = {
                "image": str(image),
                "annotated_image": "",
                "status": "POLYP_REVIEW",
                "max_conf": "0.3",
                "ai_suggestion": "建议复核",
                "doctor_result": "true_polyp",
                "doctor_note": "测试",
                "use_for_training": "yes",
                "quality_issue": "",
                "final_label": "polyp",
            }
            save_review(record, review_csv)
            save_review({**record, "doctor_result": "false_positive"}, review_csv)
            rows = load_csv_rows(review_csv)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[-1]["conflict_flag"], "yes")
            self.assertEqual(rows[-1]["use_for_training"], "no")
            save_review({**record, "doctor_result": "false_positive"}, review_csv)
            package = build_training_candidate_package(
                review_csv, root / "training_candidates"
            )
            self.assertEqual(package["copied"], 1)
            self.assertTrue(
                (root / "training_candidates" / "training_candidate_manifest.json").is_file()
            )

    def test_model_initialization_is_serialized(self) -> None:
        class Runtime:
            def __init__(self) -> None:
                self.calls = 0

            def load_model(self, path, required=True):
                self.calls += 1
                time.sleep(0.03)
                return str(path)

        runtime = Runtime()
        model_manager._MODEL_BUNDLE = None
        fake_state = {"ready": True, "missing": []}
        fake_paths = {
            "current_best": Path("a.pt"),
            "polyp_specialist_v23": Path("b.pt"),
            "v15_residue_specialist": Path("c.pt"),
        }
        results = []
        with (
            patch.object(model_manager, "check_models", return_value=fake_state),
            patch.object(model_manager, "load_v24_runtime", return_value=runtime),
            patch.object(model_manager, "model_paths", return_value=fake_paths),
        ):
            threads = [
                threading.Thread(
                    target=lambda: results.append(model_manager.load_models_once())
                )
                for _ in range(2)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(runtime.calls, 3)
        self.assertIs(results[0], results[1])
        model_manager._MODEL_BUNDLE = None


if __name__ == "__main__":
    unittest.main()
