import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from backend_api.c3vdv2_candidate_benchmark import C3VDv2CandidateBenchmarkError, evaluate_c3vdv2_candidate_manifest
from backend_api.c3vdv2_study_bundle import C3VDv2BundleError, inspect_registered_archive, load_registered_truth_frame
from backend_api.c3vdv2_truth_projection import C3VDv2TruthProjectionError, project_registered_truth_frame


class C3VDv2PoseSafetyContractTests(unittest.TestCase):
    def _write_bundle(self, path: Path, pose_line: str) -> str:
        with ZipFile(path, "w") as bundle:
            bundle.writestr("rgb/0000.png", b"fixture-rgb")
            bundle.writestr("depth/0000_depth.tiff", b"fixture-depth")
            bundle.writestr("pose.txt", pose_line + "\n")
            bundle.writestr("coverage_mesh.obj", "v 0 0 0\n")
        return hashlib.md5(path.read_bytes()).hexdigest()

    def test_timestamped_pose_log_is_recorded_as_unverified_not_reinterpreted(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "registered-video.zip"
            checksum = self._write_bundle(
                archive,
                "0.033 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1",
            )
            inspection = inspect_registered_archive(archive, expected_md5=checksum)
        self.assertEqual(inspection.pose_layout, "unverified_timestamp_plus_16")

    def test_metric_projection_refuses_to_run_before_it_touches_any_archive_or_model(self) -> None:
        with self.assertRaisesRegex(C3VDv2TruthProjectionError, "disabled pending official pose-layout"):
            project_registered_truth_frame(Path("missing.zip"), Path("missing-intrinsics.txt"), 0)

    def test_truth_frame_reader_refuses_an_unverified_16_value_pose_before_image_decoding(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "registered-video.zip"
            checksum = self._write_bundle(archive, "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1")
            with self.assertRaisesRegex(C3VDv2BundleError, "pose values remain unavailable"):
                load_registered_truth_frame(archive, 0, expected_md5=checksum)

    def test_timestamped_pose_cannot_make_candidate_benchmark_research_ready(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "timestamped-c3vdv2.zip"
            archive_checksum = self._write_bundle(
                archive,
                "0.033 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1",
            )
            intrinsics = root / "camera.txt"
            intrinsics.write_text("fixture-only", encoding="utf-8")
            prediction = root / "prediction.npz"
            np.savez(
                prediction,
                depth_mm=np.ones((2, 2), dtype=np.float64),
                pose_c2w=np.eye(4),
                confidence=np.ones((2, 2), dtype=np.float64),
                valid_mask=np.ones((2, 2), dtype=bool),
            )
            loader = root / "exampleDataLoader.py"
            loader.write_text("official loader fixture", encoding="utf-8")
            evidence = {
                "schema_version": 1,
                "dataset_id": "C3VDv2",
                "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                "archive_md5": archive_checksum,
                "official_loader_source_relative_path": loader.name,
                "official_loader": {
                    "repository_url": "https://github.com/DurrLab/C3VD",
                    "immutable_commit": "a" * 40,
                    "source_sha256": hashlib.sha256(loader.read_bytes()).hexdigest(),
                },
                "pose_contract": {"record_layout": "timestamp_plus_16", "timestamp_unit": "seconds", "matrix_storage": "column_major"},
                "comparison_thresholds": {"max_camera_origin_error_mm": 0.1, "max_point_surface_error_mm": 0.5, "max_reprojection_error_px": 0.5},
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
                "independent_review": {"reviewer_id": "separate-reviewer", "independent_from_adapter_author": True, "reviewed_at": "2026-07-22T10:00:00+08:00"},
            }
            evidence_path = root / "pose-equivalence.json"
            evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
            registry = root / "truth-registry.json"
            registry.write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "bundles": [
                            {
                                "bundle_id": "timestamped-unverified",
                                "dataset_id": "C3VDv2",
                                "source_url": "https://example.invalid/c3vdv2-fixture",
                                "archive": archive.name,
                                "intrinsics": intrinsics.name,
                                "archive_md5": archive_checksum,
                                "intrinsics_sha256": hashlib.sha256(intrinsics.read_bytes()).hexdigest(),
                                "allowed_frame_indices": [0],
                                "stride": 1,
                                "pose_equivalence_record": evidence_path.name,
                                "pose_equivalence_record_sha256": hashlib.sha256(evidence_path.read_bytes()).hexdigest(),
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            manifest = root / "candidate.json"
            manifest.write_text(
                json.dumps(
                    {
                        "candidate_id": "fixture-depth-pose",
                        "truth_bundle_id": "timestamped-unverified",
                        "cases": [{"case_id": "frame-0", "frame_index": 0, "prediction_npz": prediction.name}],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(C3VDv2CandidateBenchmarkError, "disabled pending official pose-layout"):
                evaluate_c3vdv2_candidate_manifest(manifest, truth_registry_path=registry)


if __name__ == "__main__":
    unittest.main()
