import hashlib
import tempfile
import unittest
from pathlib import Path

from backend_api.c3vdv2_loader_equivalence_intake import (
    C3VDv2LoaderEquivalenceIntakeError,
    validate_loader_equivalence_intake,
)


class C3VDv2LoaderEquivalenceIntakeContractTests(unittest.TestCase):
    def _record(self, archive: Path, source: Path) -> dict:
        checksum = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
        frame = {
            "frame_index": 1,
            "timestamp_seconds": 0.033,
            "rgb_sha256": "1" * 64,
            "official_projection_sha256": "2" * 64,
            "adapter_projection_sha256": "3" * 64,
            "camera_origin_error_mm": 0.04,
            "point_surface_error_mm": 0.15,
            "reprojection_error_px": 0.2,
        }
        return {
            "schema_version": 1,
            "dataset_id": "C3VDv2",
            "archive_sha256": checksum(archive),
            "archive_md5": hashlib.md5(archive.read_bytes()).hexdigest(),
            "official_loader": {
                "repository_url": "https://github.com/DurrLab/C3VD",
                "immutable_commit": "a" * 40,
                "source_sha256": checksum(source),
            },
            "pose_contract": {
                "record_layout": "timestamp_plus_16",
                "timestamp_unit": "seconds",
                "matrix_storage": "column_major",
            },
            "comparison_thresholds": {
                "max_camera_origin_error_mm": 0.1,
                "max_point_surface_error_mm": 0.5,
                "max_reprojection_error_px": 0.5,
            },
            "frames": [frame, {**frame, "frame_index": 2, "timestamp_seconds": 0.066}, {**frame, "frame_index": 3, "timestamp_seconds": 0.099}],
            "independent_review": {
                "reviewer_id": "independent-reviewer",
                "independent_from_adapter_author": True,
                "reviewed_at": "2026-07-22T10:00:00+08:00",
            },
        }

    def test_complete_intake_remains_research_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive, source = root / "truth.zip", root / "exampleDataLoader.py"
            archive.write_bytes(b"archive")
            source.write_text("official loader source", encoding="utf-8")
            result = validate_loader_equivalence_intake(self._record(archive, source), archive=archive, official_loader_source=source)
        self.assertEqual(result["status"], "evidence_complete_pending_manual_runtime_admission")
        self.assertEqual(result["clinical_scope"], "research_evidence_only_no_patient_mesh_or_measurement")

    def test_missing_independent_attestation_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive, source = root / "truth.zip", root / "exampleDataLoader.py"
            archive.write_bytes(b"archive")
            source.write_text("official loader source", encoding="utf-8")
            record = self._record(archive, source)
            record["independent_review"]["independent_from_adapter_author"] = False
            with self.assertRaisesRegex(C3VDv2LoaderEquivalenceIntakeError, "Independent review"):
                validate_loader_equivalence_intake(record, archive=archive, official_loader_source=source)

    def test_similarly_named_repository_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive, source = root / "truth.zip", root / "exampleDataLoader.py"
            archive.write_bytes(b"archive")
            source.write_text("official loader source", encoding="utf-8")
            record = self._record(archive, source)
            record["official_loader"]["repository_url"] = "https://github.com/DurrLab/C3VD-copy"
            with self.assertRaisesRegex(C3VDv2LoaderEquivalenceIntakeError, "must point to the DurrLab"):
                validate_loader_equivalence_intake(record, archive=archive, official_loader_source=source)


if __name__ == "__main__":
    unittest.main()
