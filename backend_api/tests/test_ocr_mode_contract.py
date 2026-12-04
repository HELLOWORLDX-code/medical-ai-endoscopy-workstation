from __future__ import annotations

import os
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend_api import legacy_bridge, media_grants
from backend_api.app import create_app
from backend_api.schemas import OcrAnalysisJobRequest


TOKEN = "ocr-contract-token"
HEADERS = {"X-Workstation-Token": TOKEN}


class _FakeSafetyGuard:
    @staticmethod
    def scoped_data_root(_root: Path):
        return nullcontext()

    @staticmethod
    def redact_local_paths(value: str) -> str:
        return value


class _FakeOcrEngine:
    def __init__(self) -> None:
        self.recognize_calls: list[dict[str, object]] = []
        self.reanalyze_calls: list[dict[str, str]] = []
        self.fail_recognition = False

    def analyze_report(self, source_path: str) -> dict[str, object]:
        source = Path(source_path)
        self.recognize_calls.append(
            {
                "source_path": source_path,
                "exists_during_call": source.is_file(),
                "header": source.read_bytes()[:8],
            }
        )
        if self.fail_recognition:
            return {"error": "simulated OCR failure"}
        return _legacy_result("recognized file text")

    def reanalyze_text(self, corrected_text: str, *, source: str) -> dict[str, object]:
        self.reanalyze_calls.append({"corrected_text": corrected_text, "source": source})
        return _legacy_result(corrected_text)


def _legacy_result(raw_text: str) -> dict[str, object]:
    return {
        "raw_text": raw_text,
        "fields": {"病理结果": "病理待回报", "HP结果": "HP可疑，待定"},
        "matched_rules": [],
        "clinical_facts_schema_version": "2.0",
        "clinical_facts": [
            {
                "scene": "tumor_like",
                "entity": "占位",
                "polarity": "uncertain",
                "location": "胃体",
                "pathology_status": "pending",
                "pathology_status_label": "待病理",
                "evidence": {"text": "不能排除胃体占位", "span": [0, 8]},
            }
        ],
        "negated_terms": {"polyp": ["息肉"]},
        "uncertain_terms": {"tumor_like": ["占位"]},
        "risk_profile": {"pathology_status": "pending"},
        "report_suggestion": [],
    }


class OcrModeContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="ocr-mode-contract-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env_patch = patch.dict(
            os.environ,
            {"ENDOSCOPY_AI_DATA_DIR": str(self.root / "app-data")},
        )
        self.preflight_patch = patch.object(media_grants, "_preflight_media", lambda _path, _kind: None)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.preflight_patch.start()
        self.addCleanup(self.preflight_patch.stop)
        self.app = create_app(api_token=TOKEN, instance_nonce="ocr-contract")
        self.addCleanup(
            self.app.state.tasks._executor.shutdown,
            wait=True,
            cancel_futures=True,
        )
        self.addCleanup(
            self.app.state.tasks._cpu_executor.shutdown,
            wait=True,
            cancel_futures=True,
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def _install_fake_engine(self, engine: _FakeOcrEngine) -> None:
        def resolve_module(name: str):
            if name == "ocr_engine":
                return engine
            if name == "safety_guard":
                return _FakeSafetyGuard()
            raise AssertionError(f"unexpected legacy module: {name}")

        module_patch = patch.object(legacy_bridge, "_module", side_effect=resolve_module)
        module_patch.start()
        self.addCleanup(module_patch.stop)

    def _grant_report_image(self) -> tuple[str, Path]:
        report = self.root / "report.png"
        report.write_bytes(b"\x89PNG\r\n\x1a\nocr-contract-image")
        response = self.client.post(
            "/api/v1/media/grants",
            headers=HEADERS,
            json={"source_path": str(report.resolve())},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["grant_id"], report.resolve()

    def _wait_for_task(self, task_id: str) -> dict[str, object]:
        task = self.app.state.tasks.get(task_id)
        self.assertIsNotNone(task)
        self.assertIsNotNone(task.future)
        task.future.result(timeout=5)
        response = self.client.get(f"/api/v1/analysis/jobs/{task_id}", headers=HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_request_mode_is_explicit_and_rejects_ambiguous_text(self) -> None:
        default_request = OcrAnalysisJobRequest(source_grant_id="g" * 12)
        self.assertEqual(default_request.mode, "recognize")
        self.assertIsNone(default_request.corrected_text)

        with self.assertRaises(ValidationError):
            OcrAnalysisJobRequest(source_grant_id="g" * 12, corrected_text="manual text")
        with self.assertRaises(ValidationError):
            OcrAnalysisJobRequest(
                source_grant_id="g" * 12,
                mode="reanalyze",
                corrected_text="   ",
            )

        request = OcrAnalysisJobRequest(
            source_grant_id="g" * 12,
            mode="reanalyze",
            corrected_text="  corrected report  ",
        )
        self.assertEqual(request.corrected_text, "corrected report")

    def test_bridge_entry_points_call_only_their_matching_engine_method(self) -> None:
        engine = _FakeOcrEngine()
        self._install_fake_engine(engine)

        recognized = legacy_bridge.recognize_report(__file__)
        self.assertEqual(recognized["source_mode"], "recognize")
        self.assertIs(recognized["manual_corrected"], False)
        self.assertEqual(len(engine.recognize_calls), 1)
        self.assertEqual(engine.reanalyze_calls, [])

        reanalyzed = legacy_bridge.reanalyze_text("manual report", source_path=__file__)
        self.assertEqual(reanalyzed["source_mode"], "reanalyze")
        self.assertIs(reanalyzed["manual_corrected"], True)
        self.assertEqual(len(engine.recognize_calls), 1)
        self.assertEqual(
            engine.reanalyze_calls,
            [{"corrected_text": "manual report", "source": __file__}],
        )

    def test_recognize_route_materializes_file_and_calls_file_ocr(self) -> None:
        engine = _FakeOcrEngine()
        self._install_fake_engine(engine)
        grant_id, original_path = self._grant_report_image()

        response = self.client.post(
            "/api/v1/analysis/report-ocr/jobs",
            headers=HEADERS,
            json={"source_grant_id": grant_id},
        )
        self.assertEqual(response.status_code, 202, response.text)
        task = self._wait_for_task(response.json()["task_id"])

        self.assertEqual(task["state"], "completed")
        self.assertEqual(task["result"]["source_mode"], "recognize")
        self.assertIs(task["result"]["manual_corrected"], False)
        self.assertEqual(task["result"]["raw_text"], "recognized file text")
        self.assertEqual(task["result"]["clinical_facts_schema_version"], "2.0")
        self.assertEqual(task["result"]["clinical_facts"][0]["polarity"], "uncertain")
        self.assertEqual(task["result"]["negated_terms"], {"polyp": ["息肉"]})
        self.assertEqual(task["result"]["uncertain_terms"], {"tumor_like": ["占位"]})
        self.assertEqual(task["result"]["pathology_status"], "pending")
        self.assertEqual(task["result"]["hp_status"], "uncertain")
        self.assertEqual(len(engine.recognize_calls), 1)
        self.assertIs(engine.recognize_calls[0]["exists_during_call"], True)
        self.assertEqual(engine.recognize_calls[0]["header"], b"\x89PNG\r\n\x1a\n")
        self.assertNotEqual(Path(str(engine.recognize_calls[0]["source_path"])), original_path)
        self.assertEqual(engine.reanalyze_calls, [])

    def test_reanalyze_route_never_materializes_or_calls_file_ocr(self) -> None:
        engine = _FakeOcrEngine()
        self._install_fake_engine(engine)
        grant_id, original_path = self._grant_report_image()
        materialize = Mock(side_effect=AssertionError("reanalyze must not materialize the source"))

        with patch.object(self.app.state.media_grants, "materialize_grant", materialize):
            response = self.client.post(
                "/api/v1/analysis/report-ocr/jobs",
                headers=HEADERS,
                json={
                    "source_grant_id": grant_id,
                    "mode": "reanalyze",
                    "corrected_text": "  manually corrected report  ",
                },
            )
            self.assertEqual(response.status_code, 202, response.text)
            task = self._wait_for_task(response.json()["task_id"])

        self.assertEqual(task["state"], "completed")
        self.assertEqual(task["result"]["source_mode"], "reanalyze")
        self.assertIs(task["result"]["manual_corrected"], True)
        self.assertEqual(task["result"]["raw_text"], "manually corrected report")
        self.assertEqual(engine.recognize_calls, [])
        self.assertEqual(
            engine.reanalyze_calls,
            [{"corrected_text": "manually corrected report", "source": str(original_path)}],
        )
        materialize.assert_not_called()

    def test_manual_reanalysis_succeeds_after_file_ocr_failure(self) -> None:
        engine = _FakeOcrEngine()
        engine.fail_recognition = True
        self._install_fake_engine(engine)
        grant_id, _original_path = self._grant_report_image()

        failed_response = self.client.post(
            "/api/v1/analysis/report-ocr/jobs",
            headers=HEADERS,
            json={"source_grant_id": grant_id, "mode": "recognize"},
        )
        self.assertEqual(failed_response.status_code, 202, failed_response.text)
        failed_task = self._wait_for_task(failed_response.json()["task_id"])
        self.assertEqual(failed_task["state"], "failed")
        self.assertIsNone(failed_task["result"])
        self.assertEqual(failed_task["error"]["code"], "OCR_NOT_READY")

        engine.fail_recognition = False
        materialize = Mock(side_effect=AssertionError("manual recovery must not retry file OCR"))
        with patch.object(self.app.state.media_grants, "materialize_grant", materialize):
            recovery_response = self.client.post(
                "/api/v1/analysis/report-ocr/jobs",
                headers=HEADERS,
                json={
                    "source_grant_id": grant_id,
                    "mode": "reanalyze",
                    "corrected_text": "manual recovery text",
                },
            )
            self.assertEqual(recovery_response.status_code, 202, recovery_response.text)
            recovered_task = self._wait_for_task(recovery_response.json()["task_id"])

        self.assertEqual(recovered_task["state"], "completed")
        self.assertEqual(recovered_task["result"]["raw_text"], "manual recovery text")
        self.assertEqual(recovered_task["result"]["source_mode"], "reanalyze")
        self.assertIs(recovered_task["result"]["manual_corrected"], True)
        self.assertEqual(len(engine.recognize_calls), 1)
        self.assertEqual(len(engine.reanalyze_calls), 1)
        materialize.assert_not_called()

    def test_duplicate_recognize_request_reuses_active_task_without_extra_workspace(self) -> None:
        grant_id, _original_path = self._grant_report_image()
        started = threading.Event()
        release = threading.Event()
        calls: list[str] = []

        def slow_recognize(_source_path: str, *, artifact_root: Path | None = None) -> dict[str, object]:
            self.assertIsNotNone(artifact_root)
            calls.append("recognize")
            started.set()
            self.assertTrue(release.wait(timeout=3))
            return {
                **_legacy_result("deduplicated OCR text"),
                "source_mode": "recognize",
                "manual_corrected": False,
            }

        with patch.object(legacy_bridge, "recognize_report", side_effect=slow_recognize):
            first_response = self.client.post(
                "/api/v1/analysis/report-ocr/jobs",
                headers=HEADERS,
                json={"source_grant_id": grant_id, "mode": "recognize"},
            )
            self.assertEqual(first_response.status_code, 202, first_response.text)
            self.assertTrue(started.wait(timeout=3))
            duplicate_response = self.client.post(
                "/api/v1/analysis/report-ocr/jobs",
                headers=HEADERS,
                json={"source_grant_id": grant_id, "mode": "recognize"},
            )
            self.assertEqual(duplicate_response.status_code, 202, duplicate_response.text)
            self.assertEqual(first_response.json()["task_id"], duplicate_response.json()["task_id"])
            release.set()
            completed = self._wait_for_task(first_response.json()["task_id"])

        self.assertEqual(completed["state"], "completed")
        self.assertEqual(calls, ["recognize"])
        task_root = self.root / "app-data" / "task-artifacts"
        self.assertFalse([path for path in task_root.iterdir() if path.is_dir()])


if __name__ == "__main__":
    unittest.main()
