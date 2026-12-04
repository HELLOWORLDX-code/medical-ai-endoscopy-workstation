from __future__ import annotations

from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image

from core import inference_engine
from core.report_generator import safe_presentation_text, summary_row
from core.safety_guard import is_reviewable_result, reviewability
from ui.image_analysis_page import _format_model_trigger_score


MODEL_NAMES = [
    "current_best",
    "polyp_specialist_v23",
    "v15_residue_specialist",
]


class _FakeImageData:
    shape = (240, 320, 3)


class _FakeRuntime:
    def __init__(self, fused: list[dict]) -> None:
        self.fused = fused
        self.prediction_calls: list[str] = []

    def predict_one(self, model, model_name, image, device, imgsz):
        self.prediction_calls.append(model_name)
        return [{"model": model_name}]

    def fuse_results(self, image_data, current, polyp, residue):
        return self.fused

    def case_status(self, fused):
        return "MEDIUM_PRIORITY_POLYP"

    def draw_results(self, image, fused, status, output):
        shutil.copyfile(image, output)
        return True

    def box_to_pixel(self, box, width, height):
        return [1, 2, width - 1, height - 2]


def _fused_item(class_name: str, score: float, level: str) -> dict:
    # The fake runtime bypasses V24 fusion, so its evidence metadata is explicit.
    return {
        "class_name": class_name,
        "confidence_level": level,
        "final_conf": score,
        "box": {"x1": 0.1, "y1": 0.1, "x2": 0.8, "y2": 0.8},
        "evidence_models": list(MODEL_NAMES),
        "reason": "低可信度、患病概率、低风险等旧展示词不应进入报告",
    }


class InferenceSafetyTests(unittest.TestCase):
    def test_reviewability_rejects_every_non_model_or_error_result(self) -> None:
        rejected = [
            {"status": "QUALITY_INSUFFICIENT"},
            {"status": "NO_CLEAR_FINDING", "model_execution": {"attempted": False}},
            {"status": "ERROR_MODEL"},
            {"status": "NO_CLEAR_FINDING", "error": "runtime failed"},
        ]
        for result in rejected:
            with self.subTest(result=result):
                self.assertFalse(is_reviewable_result(result))
                self.assertTrue(reviewability(result)[1])
        self.assertTrue(is_reviewable_result({"status": "NO_CLEAR_FINDING"}))

    def _image(self, root: Path) -> Path:
        image = root / "sample.png"
        Image.new("RGB", (320, 240), (120, 30, 30)).save(image)
        return image

    def _run_dir(self, root: Path) -> Path:
        run_dir = root / "run"
        for child in ("input", "annotated", "json", "csv", "reports"):
            (run_dir / child).mkdir(parents=True, exist_ok=True)
        return run_dir

    def test_insufficient_quality_stops_before_model_loading(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = self._image(root)
            quality = {
                "is_usable": False,
                "level": "insufficient",
                "issues": ["图像严重模糊"],
                "severe_issues": ["图像严重模糊"],
            }
            with (
                patch.object(inference_engine, "assess_image_quality", return_value=quality),
                patch.object(inference_engine.model_manager, "load_models_once") as load_models,
                patch.object(inference_engine.model_manager, "select_device") as select_device,
            ):
                result = inference_engine.analyze_image(image, run_dir=self._run_dir(root))

            load_models.assert_not_called()
            select_device.assert_not_called()
            self.assertEqual(result["status"], "QUALITY_INSUFFICIENT")
            self.assertEqual(result["status_title"], "不可判读")
            self.assertFalse(result["model_execution"]["attempted"])
            self.assertEqual(result["model_execution"]["models"], [])
            self.assertIsNone(result["model_trigger_score"])
            self.assertFalse(result["model_trigger_score_available"])
            self.assertEqual(result["score_scope"], "")
            self.assertFalse(result["score_verified"])
            self.assertEqual(result["fused_results"], [])
            self.assertEqual(result["findings"], [])
            self.assertEqual(result["raw_predictions"], {})
            self.assertEqual(result["annotated_image"], "")
            self.assertEqual(list((Path(result["run_dir"]) / "annotated").iterdir()), [])
            self.assertNotIn("max_conf", result)
            self.assertNotIn("display_confidence", result)
            self.assertIsNone(result["class_scores"]["polyp"]["model_trigger_score"])
            self.assertIsNone(result["class_scores"]["residue"]["model_trigger_score"])
            row = summary_row(result, 1)
            self.assertIsNone(row["model_trigger_score"])
            self.assertEqual(row["max_conf"], "")
            self.assertTrue(Path(result["report_path"]).is_file())
            self.assertTrue(Path(result["json_path"]).is_file())
            report = Path(result["report_path"]).read_text(encoding="utf-8")
            self.assertIn("AI分析草稿（待医生复核）", report)
            self.assertIn("图像质量", report)
            self.assertNotIn("运行指纹", report)

    def test_primary_score_uses_primary_class_and_caution_is_not_discounted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = self._image(root)
            runtime = _FakeRuntime(
                [
                    _fused_item("polyp", 0.42, "medium"),
                    _fused_item("residue", 0.91, "high"),
                ]
            )
            bundle = {
                "runtime": runtime,
                "current_best": object(),
                "polyp_specialist_v23": object(),
                "v15_residue_specialist": object(),
            }
            quality = {
                "is_usable": True,
                "level": "caution",
                "issues": ["图像可能模糊"],
                "severe_issues": [],
            }
            with (
                patch.object(inference_engine, "assess_image_quality", return_value=quality),
                patch.object(inference_engine.model_manager, "load_models_once", return_value=bundle),
                patch.object(inference_engine.model_manager, "select_device", return_value="cpu"),
                patch.object(inference_engine, "_runtime_fingerprint", return_value={}),
                patch.dict(
                    sys.modules,
                    {"cv2": SimpleNamespace(imread=lambda path: _FakeImageData())},
                ),
            ):
                result = inference_engine.analyze_image(image, run_dir=self._run_dir(root))

            self.assertEqual(
                runtime.prediction_calls,
                MODEL_NAMES,
            )
            self.assertEqual(result["model_execution"]["models"], MODEL_NAMES)
            self.assertEqual(result["findings"][0]["evidence_models"], MODEL_NAMES)
            self.assertEqual(result["primary_class"], "polyp")
            self.assertEqual(result["model_trigger_score"], 0.42)
            self.assertEqual(result["score_scope"], "polyp")
            self.assertTrue(result["score_verified"])
            self.assertEqual(result["class_scores"]["polyp"]["model_trigger_score"], 0.42)
            self.assertEqual(result["class_scores"]["residue"]["model_trigger_score"], 0.91)
            self.assertNotEqual(result["model_trigger_score"], 0.42 * 0.75)
            self.assertEqual(result["display_confidence"], 0.42)
            self.assertEqual(_format_model_trigger_score(result), "42.0%")

            report = Path(result["report_path"]).read_text(encoding="utf-8")
            self.assertIn("AI分析草稿（待医生复核）", report)
            self.assertIn("候选区域提示", report)
            self.assertNotIn("模型证据", report)
            self.assertNotIn("运行指纹", report)
            for prohibited in ("可信度", "患病概率", "低风险"):
                self.assertNotIn(prohibited, report)

    def test_residue_primary_status_uses_only_residue_score(self) -> None:
        findings = [
            {"class_name": "polyp", "model_trigger_score": 0.88},
            {"class_name": "residue", "model_trigger_score": 0.37},
        ]
        primary_class, primary_score, class_scores = inference_engine._score_contract(
            findings, "RESIDUE_HIGH"
        )

        self.assertEqual(primary_class, "residue")
        self.assertEqual(primary_score, 0.37)
        self.assertEqual(class_scores["polyp"]["model_trigger_score"], 0.88)
        self.assertEqual(class_scores["residue"]["model_trigger_score"], 0.37)

    def test_progress_reports_real_three_model_stages_without_changing_model_order(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = self._image(root)
            runtime = _FakeRuntime([_fused_item("polyp", 0.72, "high")])
            bundle = {
                "runtime": runtime,
                "current_best": object(),
                "polyp_specialist_v23": object(),
                "v15_residue_specialist": object(),
            }
            quality = {"is_usable": True, "level": "sufficient", "issues": [], "severe_issues": []}
            progress: list[tuple[int, str]] = []
            with (
                patch.object(inference_engine, "assess_image_quality", return_value=quality),
                patch.object(inference_engine.model_manager, "load_models_once", return_value=bundle),
                patch.object(inference_engine.model_manager, "select_device", return_value="cpu"),
                patch.object(inference_engine, "_runtime_fingerprint", return_value={}),
                patch.dict(sys.modules, {"cv2": SimpleNamespace(imread=lambda path: _FakeImageData())}),
            ):
                inference_engine.analyze_image(
                    image,
                    run_dir=self._run_dir(root),
                    progress_callback=lambda value, message: progress.append((value, message)),
                )

            self.assertEqual(runtime.prediction_calls, MODEL_NAMES)
            self.assertEqual([value for value, _message in progress], sorted(value for value, _message in progress))
            self.assertTrue(any("主模型" in message for _value, message in progress))
            self.assertTrue(any("息肉专用模型" in message for _value, message in progress))
            self.assertTrue(any("残渣与遮挡模型" in message for _value, message in progress))
            self.assertTrue(any("融合三模型" in message for _value, message in progress))

    def test_presentation_wording_removes_prohibited_score_terms(self) -> None:
        rendered = safe_presentation_text("低可信度、患病概率、低风险")
        self.assertEqual(rendered, "低优先触发等级、临床结论、快速人工复核")
        for prohibited in ("可信度", "患病概率", "低风险"):
            self.assertNotIn(prohibited, rendered)


    def test_unverified_score_is_not_rendered_in_image_page(self) -> None:
        self.assertEqual(
            _format_model_trigger_score(
                {
                    "model_trigger_score": 0.99,
                    "model_trigger_score_available": True,
                    "score_verified": False,
                }
            ),
            "不适用（未形成模型触发）",
        )


if __name__ == "__main__":
    unittest.main()
