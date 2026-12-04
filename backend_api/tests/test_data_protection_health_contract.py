from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend_api import legacy_bridge
from backend_api.app import create_app


@unittest.skipUnless(os.name == "nt", "Windows DPAPI acceptance runs only on Windows.")
class DataProtectionHealthContractTests(unittest.TestCase):
    def test_health_reports_verified_protection_without_loading_ai(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "exam.sqlite3"
            environment = {
                "WORKSTATION_EXAM_DATABASE": str(database),
                "ENDOSCOPY_AI_REQUIRE_DATA_PROTECTION": "1",
            }
            legacy_bridge._exam_store_for_database.cache_clear()
            with patch.dict(os.environ, environment, clear=False), patch.object(
                legacy_bridge,
                "model_status",
                side_effect=AssertionError("health must not load image models"),
            ), patch.object(
                legacy_bridge,
                "ocr_status",
                side_effect=AssertionError("health must not load OCR models"),
            ):
                response = TestClient(create_app()).get("/api/v1/health")

            legacy_bridge._exam_store_for_database.cache_clear()
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(payload["status"], "ok")
            self.assertIs(payload["model_loaded"], False)
            self.assertEqual(payload["data_at_rest_protection"], "windows_user_dpapi_v1")
            self.assertIs(payload["data_protection_verified"], True)
