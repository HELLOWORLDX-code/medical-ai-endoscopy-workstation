from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core import ocr_engine


class OCRRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        ocr_engine._load_paddle_ocr.cache_clear()

    def tearDown(self) -> None:
        ocr_engine._load_paddle_ocr.cache_clear()

    @staticmethod
    def _write_fake_models(root: Path, invalid_json: bool = False) -> None:
        manifest: dict[str, object] = {"schema_version": 1, "models": {}}
        for model_name, filenames in ocr_engine.OCR_MODEL_SPECS.items():
            model_dir = root / "ocr_models" / model_name
            model_dir.mkdir(parents=True)
            file_hashes: dict[str, str] = {}
            for filename in filenames:
                target = model_dir / filename
                if filename == "config.json":
                    target.write_text(
                        json.dumps({"Global": {"model_name": model_name}}),
                        encoding="utf-8",
                    )
                elif filename == "inference.json":
                    target.write_text("{" if invalid_json else '{"program": "mock"}', encoding="utf-8")
                elif filename == "inference.pdiparams":
                    target.write_bytes(b"mock-weights")
                else:
                    target.write_text("Global: {}\n", encoding="utf-8")
                file_hashes[filename] = hashlib.sha256(target.read_bytes()).hexdigest()
            manifest["models"][model_name] = file_hashes
        (root / "ocr_models" / ocr_engine.OCR_MODEL_MANIFEST).write_text(
            json.dumps(manifest), encoding="utf-8"
        )

    @staticmethod
    def _ready_runtime() -> dict[str, object]:
        return {
            "ok": True,
            "code": "OCR_RUNTIME_READY",
            "stage": "ready",
            "message": "ready",
            "details": {"dependencies": {}, "models": {}},
        }

    def test_runtime_status_accepts_pinned_dependencies_and_model_configs(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_fake_models(root)
            versions = dict(ocr_engine.OCR_REQUIRED_VERSIONS)
            with (
                patch("core.ocr_engine.app_root", return_value=root),
                patch("core.ocr_engine._python_runtime", return_value=((3, 10, 18), "3.10.18")),
                patch("core.ocr_engine._installed_version", side_effect=versions.get),
                patch("core.ocr_engine.importlib.util.find_spec", return_value=object()),
            ):
                status = ocr_engine.ocr_runtime_status()
        self.assertTrue(status["ok"])
        self.assertEqual(status["code"], "OCR_RUNTIME_READY")
        self.assertNotIn("traceback", json.dumps(status).lower())

    @unittest.skipUnless(sys.platform == "win32", "Windows Paddle path compatibility")
    def test_unicode_install_path_stages_verified_models_to_ascii_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            unicode_root = root / "医学AI肠道工作站"
            cache_root = root / "ascii-cache"
            self._write_fake_models(unicode_root)
            with patch("core.ocr_engine._ascii_model_cache_root", return_value=cache_root):
                runtime_root = ocr_engine._runtime_ocr_model_root(unicode_root / "ocr_models")
                repeated_root = ocr_engine._runtime_ocr_model_root(unicode_root / "ocr_models")
            self.assertEqual(runtime_root, repeated_root)
            self.assertFalse(ocr_engine._contains_non_ascii(runtime_root))
            self.assertTrue(ocr_engine._model_runtime_status(runtime_root)["ok"])

    @unittest.skipUnless(sys.platform == "win32", "Windows Paddle path compatibility")
    def test_tampered_ascii_cache_is_rejected_before_paddle_loads(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            unicode_root = root / "医学AI肠道工作站"
            cache_root = root / "ascii-cache"
            self._write_fake_models(unicode_root)
            with patch("core.ocr_engine._ascii_model_cache_root", return_value=cache_root):
                runtime_root = ocr_engine._runtime_ocr_model_root(unicode_root / "ocr_models")
                (runtime_root / "PP-OCRv5_mobile_det" / "inference.pdiparams").write_bytes(
                    b"tampered-cache"
                )
                with self.assertRaises(ocr_engine.OCRRuntimeError) as raised:
                    ocr_engine._runtime_ocr_model_root(unicode_root / "ocr_models")
        self.assertEqual(raised.exception.code, "OCR_ASCII_CACHE_INTEGRITY_FAILED")

    def test_runtime_status_rejects_observed_37_stack(self) -> None:
        versions = dict(ocr_engine.OCR_REQUIRED_VERSIONS)
        versions.update(
            paddleocr="3.7.0",
            paddlepaddle="3.3.1",
            paddlex="3.7.2",
            **{"opencv-python": "4.13.0.92"},
        )
        with (
            patch("core.ocr_engine._python_runtime", return_value=((3, 10, 18), "3.10.18")),
            patch("core.ocr_engine._installed_version", side_effect=versions.get),
            patch("core.ocr_engine.importlib.util.find_spec", return_value=object()),
        ):
            status = ocr_engine.ocr_runtime_status()
        self.assertFalse(status["ok"])
        self.assertEqual(status["code"], "OCR_DEPENDENCY_VERSION_MISMATCH")
        self.assertEqual(status["stage"], "dependencies")

    def test_runtime_status_rejects_empty_model_json(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_fake_models(root, invalid_json=True)
            versions = dict(ocr_engine.OCR_REQUIRED_VERSIONS)
            with (
                patch("core.ocr_engine.app_root", return_value=root),
                patch("core.ocr_engine._python_runtime", return_value=((3, 10, 18), "3.10.18")),
                patch("core.ocr_engine._installed_version", side_effect=versions.get),
                patch("core.ocr_engine.importlib.util.find_spec", return_value=object()),
            ):
                status = ocr_engine.ocr_runtime_status()
        self.assertFalse(status["ok"])
        self.assertEqual(status["code"], "OCR_MODEL_CONFIG_INVALID")
        self.assertEqual(status["stage"], "models")

    def test_runtime_status_rejects_replaced_model_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_fake_models(root)
            replaced = root / "ocr_models" / "PP-OCRv5_mobile_det" / "inference.pdiparams"
            replaced.write_bytes(b"tampered-weights")
            versions = dict(ocr_engine.OCR_REQUIRED_VERSIONS)
            with (
                patch("core.ocr_engine.app_root", return_value=root),
                patch("core.ocr_engine._python_runtime", return_value=((3, 10, 18), "3.10.18")),
                patch("core.ocr_engine._installed_version", side_effect=versions.get),
                patch("core.ocr_engine.importlib.util.find_spec", return_value=object()),
            ):
                status = ocr_engine.ocr_runtime_status()
        self.assertFalse(status["ok"])
        self.assertEqual(status["code"], "OCR_MODEL_HASH_MISMATCH")
        self.assertEqual(status["stage"], "models")

    def test_self_test_runs_one_mocked_inference_without_models(self) -> None:
        with (
            patch("core.ocr_engine.ocr_runtime_status", return_value=self._ready_runtime()),
            patch(
                "core.ocr_engine._ocr_image",
                return_value="检查所见：胃窦黏膜。诊断意见：胃窦息肉。",
            ) as predict,
        ):
            status = ocr_engine.self_test()
        self.assertTrue(status["ok"])
        self.assertEqual(status["code"], "OCR_SELF_TEST_OK")
        self.assertGreaterEqual(status["details"]["chinese_character_count"], 8)
        self.assertGreaterEqual(len(status["details"]["matched_terms"]), 4)
        predict.assert_called_once()

    def test_self_test_rejects_non_chinese_or_garbled_output(self) -> None:
        with (
            patch("core.ocr_engine.ocr_runtime_status", return_value=self._ready_runtime()),
            patch("core.ocr_engine._ocr_image", return_value="OCR SELF TEST 123"),
            patch("core.ocr_engine.log_exception"),
        ):
            status = ocr_engine.self_test()
        self.assertFalse(status["ok"])
        self.assertEqual(status["code"], "OCR_SELF_TEST_CHINESE_VALIDATION_FAILED")

    def test_self_test_normalizes_onednn_pir_failure(self) -> None:
        error = RuntimeError("ConvertPirAttribute2RuntimeAttribute oneDNN failed")
        with (
            patch("core.ocr_engine.ocr_runtime_status", return_value=self._ready_runtime()),
            patch("core.ocr_engine._ocr_image", side_effect=error),
            patch("core.ocr_engine.log_exception"),
        ):
            status = ocr_engine.self_test()
        self.assertFalse(status["ok"])
        self.assertEqual(status["code"], "OCR_INFERENCE_BACKEND_INCOMPATIBLE")
        self.assertNotIn("traceback", json.dumps(status).lower())

    def test_self_test_rejects_empty_recognition_result(self) -> None:
        with (
            patch("core.ocr_engine.ocr_runtime_status", return_value=self._ready_runtime()),
            patch("core.ocr_engine._ocr_image", return_value=""),
            patch("core.ocr_engine.log_exception"),
        ):
            status = ocr_engine.self_test()
        self.assertFalse(status["ok"])
        self.assertEqual(status["code"], "OCR_SELF_TEST_EMPTY_TEXT")
        self.assertEqual(status["stage"], "inference")

    def test_self_test_accepts_a_pdf_release_sample(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "report.pdf"
            source.write_bytes(b"%PDF-mock")
            with (
                patch("core.ocr_engine.ocr_runtime_status", return_value=self._ready_runtime()),
                patch(
                    "core.ocr_engine._read_pdf",
                    return_value="检查所见：胃窦黏膜光滑。诊断意见：未见明显异常。",
                ) as read_pdf,
            ):
                status = ocr_engine.self_test(source)
        self.assertTrue(status["ok"])
        self.assertEqual(status["details"]["sample"], str(source.resolve()))
        read_pdf.assert_called_once_with(source.resolve(), force_ocr=True)

    def test_analyze_report_failure_cannot_look_risk_stratified(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "report.png"
            source.write_bytes(b"mock")
            error = RuntimeError("json.exception.parse_error: empty input")
            with (
                patch("core.ocr_engine._ocr_image_evidence", side_effect=error),
                patch("core.ocr_engine.data_root", return_value=root),
                patch("core.ocr_engine.log_exception"),
            ):
                result = ocr_engine.analyze_report(source)
            saved = json.loads(Path(result["json_path"]).read_text(encoding="utf-8"))
        self.assertFalse(result["ocr_success"])
        self.assertEqual(result["risk_level"], "无法分层")
        self.assertEqual(result["disease_scene"], "OCR 未完成")
        self.assertEqual(result["error_code"], "OCR_PREDICTOR_JSON_EMPTY")
        self.assertEqual(result["extracted_terms"], {})
        self.assertEqual(saved["risk_level"], "无法分层")

    def test_image_evidence_keeps_line_confidence_and_coordinates(self) -> None:
        source = Path("report.png")

        class FakeEngine:
            @staticmethod
            def predict(*, input: str):
                self.assertEqual(input, str(source))
                return [{
                    "rec_texts": ["检查所见：胃窦黏膜光滑", "诊断意见：未见明显异常"],
                    "rec_scores": [0.98, 0.91],
                    "rec_boxes": [[10, 20, 300, 60], [12, 80, 320, 120]],
                }]

        with (
            patch("core.ocr_engine._load_paddle_ocr", return_value=FakeEngine()),
            patch("core.ocr_engine._prepare_ocr_input", return_value=(source, {"applied": True}, None)),
        ):
            evidence = ocr_engine._ocr_image_evidence(source)
        self.assertEqual(evidence["text"], "检查所见：胃窦黏膜光滑\n诊断意见：未见明显异常")
        self.assertEqual(evidence["text_confidence"], 0.945)
        self.assertEqual(evidence["lines"][0]["confidence"], 0.98)
        self.assertEqual(evidence["lines"][1]["box"], [12.0, 80.0, 320.0, 120.0])

    def test_image_evidence_accepts_paddle_numpy_style_arrays(self) -> None:
        source = Path("report.png")

        class ArrayLike:
            def __init__(self, values: list[object]) -> None:
                self.values = values

            def __bool__(self) -> bool:
                raise ValueError("The truth value of an array is ambiguous")

            def tolist(self) -> list[object]:
                return self.values

        class FakeEngine:
            @staticmethod
            def predict(*, input: str):
                self.assertEqual(input, str(source))
                return [{
                    "rec_texts": ArrayLike(["检查所见：胃窦糜烂", "诊断意见：慢性胃炎"]),
                    "rec_scores": ArrayLike([0.97, 0.89]),
                    "rec_boxes": ArrayLike([
                        ArrayLike([10, 20, 300, 60]),
                        ArrayLike([12, 80, 320, 120]),
                    ]),
                }]

        with (
            patch("core.ocr_engine._load_paddle_ocr", return_value=FakeEngine()),
            patch("core.ocr_engine._prepare_ocr_input", return_value=(source, {"applied": True}, None)),
        ):
            evidence = ocr_engine._ocr_image_evidence(source)
        self.assertEqual(evidence["text"], "检查所见：胃窦糜烂\n诊断意见：慢性胃炎")
        self.assertEqual(evidence["text_confidence"], 0.93)
        self.assertEqual(evidence["lines"][1]["box"], [12.0, 80.0, 320.0, 120.0])

    def test_low_confidence_critical_ocr_text_cannot_keep_high_risk_label(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "report.png"
            source.write_bytes(b"mock")
            parsed = {
                "fields": {"检查所见": "胃窦可疑溃疡", "诊断意见": "溃疡待复核", "病理结果": ""},
                "risk_level": "高优先级复核",
                "report_suggestion": ["原始规则建议"],
            }
            evidence = {
                "text": "检查所见：胃窦可疑溃疡\n诊断意见：溃疡待复核",
                "text_confidence": 0.53,
                "preprocessing": {"applied": True},
                "lines": [
                    {"text": "检查所见：胃窦可疑溃疡", "confidence": 0.56, "box": [1, 2, 3, 4]},
                    {"text": "诊断意见：溃疡待复核", "confidence": 0.49, "box": [5, 6, 7, 8]},
                ],
            }
            with (
                patch("core.ocr_engine._ocr_image_evidence", return_value=evidence),
                patch("core.ocr_engine.parse_report_text", return_value=parsed),
                patch("core.ocr_engine.data_root", return_value=root),
            ):
                result = ocr_engine.analyze_report(source)
        self.assertEqual(result["risk_level"], "需人工复核")
        self.assertTrue(result["confidence_gate"]["applied"])
        self.assertEqual(result["confidence_gate"]["low_confidence_fields"], ["检查所见", "诊断意见"])
        self.assertEqual(result["text_confidence"], 0.53)
        self.assertEqual(result["ocr_pages"][0]["lines"][0]["box"], [1, 2, 3, 4])

    def test_pdf_text_and_manual_text_paths_remain_available(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "report.pdf"
            source.write_bytes(b"%PDF-mock")
            with (
                patch("core.ocr_engine._read_pdf_evidence", return_value={"text": "诊断意见：胃息肉。", "pages": [], "text_confidence": None}),
                patch("core.ocr_engine.data_root", return_value=root),
            ):
                pdf_result = ocr_engine.analyze_report(source)
                manual_result = ocr_engine.reanalyze_text("检查所见：未见息肉。")
        self.assertTrue(pdf_result["ocr_success"])
        self.assertIn("polyp", pdf_result["extracted_terms"])
        self.assertTrue(manual_result["manual_corrected"])
        self.assertTrue(manual_result["ocr_success"])

    def test_mixed_pdf_keeps_text_pages_and_ocrs_only_scanned_pages(self) -> None:
        class FakePixmap:
            def save(self, target: Path) -> None:
                Path(target).write_bytes(b"page-image")

        class FakePage:
            def __init__(self, text: str) -> None:
                self.text = text

            def get_text(self, _kind: str) -> str:
                return self.text

            def get_pixmap(self, **_kwargs: object) -> FakePixmap:
                return FakePixmap()

        class FakeDocument:
            def __init__(self) -> None:
                self.pages = [FakePage("第一页检查所见：胃窦黏膜充血。"), FakePage("")]
                self.page_count = len(self.pages)

            def __iter__(self):
                return iter(self.pages)

            def load_page(self, index: int) -> FakePage:
                return self.pages[index]

            def close(self) -> None:
                return None

        fake_fitz = SimpleNamespace(
            open=lambda _path: FakeDocument(),
            Matrix=lambda *_args: object(),
        )
        with (
            patch.dict(sys.modules, {"fitz": fake_fitz}),
            patch("core.ocr_engine._ocr_image_evidence", return_value={
                "text": "第二页诊断意见：胃息肉待复核。",
                "text_confidence": 0.88,
                "preprocessing": {"applied": True},
                "lines": [{"text": "第二页诊断意见：胃息肉待复核。", "confidence": 0.88, "box": [1, 2, 3, 4]}],
            }) as ocr,
        ):
            evidence = ocr_engine._read_pdf_evidence(Path("mixed-report.pdf"))
        self.assertIn("第一页检查所见", evidence["text"])
        self.assertIn("第二页诊断意见", evidence["text"])
        self.assertEqual([page["source"] for page in evidence["pages"]], ["text_layer", "paddleocr"])
        self.assertEqual(evidence["pages"][1]["lines"][0]["confidence"], 0.88)
        self.assertEqual(evidence["text_confidence"], 0.88)
        ocr.assert_called_once()


if __name__ == "__main__":
    unittest.main()
