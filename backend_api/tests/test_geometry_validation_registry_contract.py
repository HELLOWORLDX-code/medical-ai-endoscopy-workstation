from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend_api.geometry_validation_registry import (
    CLINICAL_SCOPE,
    GeometryValidationRegistry,
    GeometryValidationRegistryError,
)


def payload(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "study_case_id": "GEO-PHANTOM_001",
        "source_video_sha256": "a" * 64,
        "calibration_profile_id": "scope-1080p-v1",
        "calibration_profile_sha256": "b" * 64,
        "truth_modality": "calibrated_phantom",
        "truth_reference_id": "scanner-phantom-001",
        "truth_manifest_sha256": "c" * 64,
        "quality_report_sha256": "d" * 64,
        "candidate_checkpoint_sha256": "e" * 64,
        "authorization_reference": "IRB-LOCAL-001",
        "reviewer_reference": "reviewer-geometry-01",
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "clinical_scope": CLINICAL_SCOPE,
    }
    value.update(overrides)
    return value


class GeometryValidationRegistryContractTests(unittest.TestCase):
    def test_registers_only_deidentified_research_evidence(self) -> None:
        with TemporaryDirectory() as temporary:
            destination = Path(temporary) / "geometry-validation.json"
            registry = GeometryValidationRegistry(destination)
            record = registry.register(payload())
            self.assertEqual(record.clinical_scope, CLINICAL_SCOPE)
            self.assertEqual([item.study_case_id for item in registry.list_records()], ["GEO-PHANTOM_001"])
            stored = json.loads(destination.read_text(encoding="utf-8"))
            self.assertNotIn("source_video_path", stored["records"][0])
            self.assertNotIn("patient_name", stored["records"][0])

    def test_patient_identifiers_and_mesh_scope_are_rejected(self) -> None:
        with TemporaryDirectory() as temporary:
            registry = GeometryValidationRegistry(Path(temporary) / "geometry-validation.json")
            with self.assertRaises(GeometryValidationRegistryError):
                registry.register(payload(patient_name="not-allowed"))
            with self.assertRaises(GeometryValidationRegistryError):
                registry.register(payload(clinical_scope="patient_mesh"))

    def test_changed_evidence_cannot_overwrite_same_case_id(self) -> None:
        with TemporaryDirectory() as temporary:
            registry = GeometryValidationRegistry(Path(temporary) / "geometry-validation.json")
            registry.register(payload())
            with self.assertRaises(GeometryValidationRegistryError):
                registry.register(payload(source_video_sha256="f" * 64))

    def test_future_review_is_rejected(self) -> None:
        with TemporaryDirectory() as temporary:
            registry = GeometryValidationRegistry(Path(temporary) / "geometry-validation.json")
            with self.assertRaises(GeometryValidationRegistryError):
                registry.register(payload(reviewed_at="2999-01-01T00:00:00+00:00"))


if __name__ == "__main__":
    unittest.main()
