import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from backend_api.geometry_truth_registry import GeometryTruthRegistryError, resolve_geometry_truth_bundle


class GeometryTruthRegistryPoseEquivalenceContractTests(unittest.TestCase):
    @staticmethod
    def _sha256(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _write_registry(self, root: Path, *, include_equivalence: bool = True) -> Path:
        archive = root / "truth.zip"
        intrinsics = root / "camera.txt"
        loader = root / "exampleDataLoader.py"
        archive.write_bytes(b"research-truth")
        intrinsics.write_text("camera", encoding="utf-8")
        loader.write_text("immutable official loader source", encoding="utf-8")
        evidence = {
            "schema_version": 1,
            "dataset_id": "C3VDv2",
            "archive_sha256": self._sha256(archive),
            "archive_md5": hashlib.md5(archive.read_bytes()).hexdigest(),
            "official_loader_source_relative_path": loader.name,
            "official_loader": {
                "repository_url": "https://github.com/DurrLab/C3VD",
                "immutable_commit": "a" * 40,
                "source_sha256": self._sha256(loader),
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
            "frames": [
                {
                    "frame_index": index,
                    "timestamp_seconds": 0.033 * (index + 1),
                    "rgb_sha256": "1" * 64,
                    "official_projection_sha256": "2" * 64,
                    "adapter_projection_sha256": "3" * 64,
                    "camera_origin_error_mm": 0.04,
                    "point_surface_error_mm": 0.15,
                    "reprojection_error_px": 0.2,
                }
                for index in range(3)
            ],
            "independent_review": {
                "reviewer_id": "separate-reviewer",
                "independent_from_adapter_author": True,
                "reviewed_at": "2026-07-22T10:00:00+08:00",
            },
        }
        evidence_path = root / "pose-equivalence.json"
        evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
        bundle = {
            "bundle_id": "registered-c3vdv2",
            "dataset_id": "C3VDv2",
            "source_url": "https://archive.data.jhu.edu/dataset.xhtml?persistentId=doi%3A10.7281%2FT1%2FJC64MK",
            "archive": archive.name,
            "intrinsics": intrinsics.name,
            "archive_md5": hashlib.md5(archive.read_bytes()).hexdigest(),
            "intrinsics_sha256": self._sha256(intrinsics),
            "allowed_frame_indices": [0, 1, 2],
            "stride": 1,
        }
        if include_equivalence:
            bundle["pose_equivalence_record"] = evidence_path.name
            bundle["pose_equivalence_record_sha256"] = self._sha256(evidence_path)
        registry = root / "registry.json"
        registry.write_text(json.dumps({"schema_version": 2, "bundles": [bundle]}), encoding="utf-8")
        return registry

    def test_resolver_requires_checksum_locked_official_loader_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            registry = self._write_registry(Path(temporary))
            bundle = resolve_geometry_truth_bundle("registered-c3vdv2", registry)
        self.assertEqual(bundle.dataset_id, "C3VDv2")
        self.assertEqual(bundle.pose_equivalence_record.name, "pose-equivalence.json")

    def test_resolver_rejects_a_bundle_without_pose_equivalence_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            registry = self._write_registry(Path(temporary), include_equivalence=False)
            with self.assertRaisesRegex(GeometryTruthRegistryError, "pose_equivalence_record"):
                resolve_geometry_truth_bundle("registered-c3vdv2", registry)


if __name__ == "__main__":
    unittest.main()
