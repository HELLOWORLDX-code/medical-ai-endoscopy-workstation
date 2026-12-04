from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from backend_api.c3vdv2_candidate_benchmark import (
    C3VDv2CandidateBenchmarkError,
    evaluate_c3vdv2_candidate_manifest,
)


class C3VDv2CandidateBenchmarkContractTests(unittest.TestCase):
    def _write_registered_truth(self, root: Path) -> tuple[Path, np.ndarray]:
        archive = root / "truth.zip"
        intrinsics = root / "camera_intrinsics.txt"
        rgb = np.zeros((4, 6, 3), dtype=np.uint8)
        raw_depth = np.full((4, 6), 32768, dtype=np.uint16)
        _, rgb_bytes = cv2.imencode(".png", rgb)
        _, depth_bytes = cv2.imencode(".tiff", raw_depth)
        with ZipFile(archive, "w") as bundle:
            for index in range(3):
                bundle.writestr(f"rgb/{index:04d}.png", rgb_bytes.tobytes())
                bundle.writestr(f"depth/{index:04d}_depth.tiff", depth_bytes.tobytes())
            bundle.writestr("pose.txt", "\n".join("1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1" for _ in range(3)) + "\n")
            bundle.writestr("coverage_mesh.obj", "v 0 0 0\n")
        intrinsics.write_text(
            "\n".join(["width = 6", "height = 4", "cx = 2.5", "cy = 1.5", "a0 = 1", "a1 = 0", "a2 = 0", "a3 = 0", "a4 = 0", "c = 1", "d = 0", "e = 0"]),
            encoding="utf-8",
        )
        loader = root / "exampleDataLoader.py"
        loader.write_text("official loader fixture", encoding="utf-8")
        evidence = {
            "schema_version": 1,
            "dataset_id": "C3VDv2",
            "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            "archive_md5": hashlib.md5(archive.read_bytes()).hexdigest(),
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
        registry = root / "trusted-truth-registry.json"
        registry.write_text(json.dumps({
            "schema_version": 2,
            "bundles": [{
                "bundle_id": "fixture-c3vdv2-locked",
                "dataset_id": "C3VDv2-fixture",
                "source_url": "https://example.invalid/c3vdv2-fixture",
                "archive": archive.name,
                "intrinsics": intrinsics.name,
                "archive_md5": hashlib.md5(archive.read_bytes()).hexdigest(),
                "intrinsics_sha256": hashlib.sha256(intrinsics.read_bytes()).hexdigest(),
                "allowed_frame_indices": [0, 1, 2],
                "stride": 1,
                "pose_equivalence_record": evidence_path.name,
                "pose_equivalence_record_sha256": hashlib.sha256(evidence_path.read_bytes()).hexdigest(),
            }],
        }), encoding="utf-8")
        return registry, raw_depth.astype(np.float64) * (100.0 / 65535.0)

    @staticmethod
    def _manifest(case: dict | list[dict], **extra: object) -> dict:
        return {
            "candidate_id": "fixture_depth_pose_v1",
            "truth_bundle_id": "fixture-c3vdv2-locked",
            "minimum_valid_ratio": 0.65,
            "cases": case if isinstance(case, list) else [case],
            **extra,
        }

    def test_candidate_cannot_be_admitted_until_truth_projection_is_verified(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            registry, depth_mm = self._write_registered_truth(root)
            for index in range(3):
                np.savez(root / f"prediction-{index}.npz", depth_mm=depth_mm, pose_c2w=np.eye(4), confidence=np.ones_like(depth_mm), valid_mask=np.ones_like(depth_mm, dtype=bool))
            source = root / "candidate.json"
            source.write_text(json.dumps(self._manifest([{"case_id": f"phantom-{index}", "frame_index": index, "prediction_npz": f"prediction-{index}.npz"} for index in range(3)])), encoding="utf-8")
            with self.assertRaisesRegex(C3VDv2CandidateBenchmarkError, "disabled pending official pose-layout"):
                evaluate_c3vdv2_candidate_manifest(source, truth_registry_path=registry)

    def test_candidate_cannot_supply_its_own_truth_paths_or_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            registry, depth_mm = self._write_registered_truth(root)
            np.savez(root / "prediction.npz", depth_mm=depth_mm, pose_c2w=np.eye(4), confidence=np.ones_like(depth_mm), valid_mask=np.ones_like(depth_mm, dtype=bool))
            source = root / "candidate.json"
            payload = self._manifest({"case_id": "phantom-0", "frame_index": 0, "prediction_npz": "prediction.npz"}, truth_bundle_id="not-project-registered", archive="forged.zip", expected_archive_md5="0" * 32)
            source.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(C3VDv2CandidateBenchmarkError, "not registered"):
                evaluate_c3vdv2_candidate_manifest(source, truth_registry_path=registry)

    def test_candidate_is_rejected_when_frame_is_not_in_the_locked_truth_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            registry, depth_mm = self._write_registered_truth(root)
            np.savez(root / "prediction.npz", depth_mm=depth_mm, pose_c2w=np.eye(4), confidence=np.ones_like(depth_mm), valid_mask=np.ones_like(depth_mm, dtype=bool))
            source = root / "candidate.json"
            source.write_text(json.dumps(self._manifest({"case_id": "forged-frame", "frame_index": 5, "prediction_npz": "prediction.npz"})), encoding="utf-8")
            with self.assertRaisesRegex(C3VDv2CandidateBenchmarkError, "not part of the registered truth bundle"):
                evaluate_c3vdv2_candidate_manifest(source, truth_registry_path=registry)

    def test_missing_uncertainty_outputs_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            registry, depth_mm = self._write_registered_truth(root)
            np.savez(root / "prediction.npz", depth_mm=depth_mm, pose_c2w=np.eye(4))
            source = root / "candidate.json"
            source.write_text(json.dumps(self._manifest({"case_id": "no-mask", "frame_index": 0, "prediction_npz": "prediction.npz"})), encoding="utf-8")
            with self.assertRaisesRegex(C3VDv2CandidateBenchmarkError, "missing candidate keys"):
                evaluate_c3vdv2_candidate_manifest(source, truth_registry_path=registry)


if __name__ == "__main__":
    unittest.main()
