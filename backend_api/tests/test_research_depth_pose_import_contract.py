from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from backend_api.research_depth_pose_import import ResearchDepthPoseImportError, import_research_depth_pose_bundle


class ResearchDepthPoseImportContractTests(unittest.TestCase):
    def _bundle(self, root: Path) -> Path:
        checkpoint = root / "model.bin"
        checkpoint.write_bytes(b"candidate")
        metrics = {"depth_error_mm": 1.0, "trajectory_drift": 1.0, "point_surface_distance_mm": 1.0, "valid_reconstruction_rate": 0.9}
        report = root / "report.json"
        report.write_text(json.dumps({"status": "research_evidence_ready", "valid_case_count": 12, "metrics": metrics}), encoding="utf-8")
        model = root / "model.manifest.json"
        model.write_text(json.dumps({
            "model_id": "depth-v1", "version": "1", "validation_status": "local_evidence_candidate", "device_profiles": ["scope-a"], "validated_calibration_profiles": {"scope-a": "b" * 64}, "model_provenance": {"source_repository_url": "https://example.invalid/endo-depth", "code_license": "MIT", "weights_license": "Research evaluation only", "runtime_entrypoint": "runner:predict_depth_pose", "runtime_environment": {"python_version": "3.10", "platform": "windows", "acceleration": "cpu_or_cuda"}},
            "model_path": "model.bin", "checkpoint_sha256": sha256(b"candidate").hexdigest(), "geometry_benchmark_report": "report.json", "geometry_benchmark_report_sha256": sha256(report.read_bytes()).hexdigest(),
            "minimum_validation_case_count": 10, "research_acceptance_thresholds": {"max_depth_error_mm": 2, "max_trajectory_drift": 2, "max_point_surface_distance_mm": 2, "min_valid_reconstruction_rate": 0.8}, "metrics": metrics,
            "runtime_output_contract": {"depth_unit": "mm", "pose_conventions": ["c2w_meters_column"], "scope": "research_candidate_only_no_patient_mesh", "minimum_depth_mm": 5.0, "maximum_depth_mm": 250.0, "minimum_valid_depth_ratio": 0.15, "max_adjacent_median_depth_ratio": 3.0},
        }), encoding="utf-8")
        video_hash, profile_hash = "a" * 64, "b" * 64
        frames = []
        for index in range(24):
            rgb = np.full((160, 240, 3), index, dtype=np.uint8)
            prediction = root / f"frame-{index:03d}.npz"
            np.savez(prediction, color_rgb=rgb, depth_mm=np.full((160, 240), 20.0, dtype=np.float32), confidence=np.full((160, 240), 0.9, dtype=np.float32), pose_c2w=np.eye(4, dtype=np.float64))
            frames.append({"source_frame_index": index, "source_timestamp_ms": index * 40, "frame_sha256": sha256(rgb.tobytes()).hexdigest(), "prediction_npz": prediction.name})
        bundle = root / "bundle.json"
        bundle.write_text(json.dumps({
            "model_manifest": model.name, "calibration": {"state": "matched_validated", "profile_id": "scope-a", "profile_sha256": profile_hash},
            "frame_manifest": {"source_video_sha256": video_hash, "preprocessing": {"color_order": "rgb", "undistorted": True, "calibration_profile_id": "scope-a", "calibration_profile_sha256": profile_hash}, "frames": [{key: value for key, value in frame.items() if key != "prediction_npz"} for frame in frames]},
            "depth_unit": "mm", "pose_convention": "c2w_meters_column", "frames": [{key: value for key, value in frame.items() if key in {"source_frame_index", "source_timestamp_ms", "prediction_npz"}} for frame in frames],
        }), encoding="utf-8")
        return bundle

    def test_external_metric_bundle_is_disabled_before_any_prediction_is_read(self) -> None:
        with TemporaryDirectory() as temporary:
            with self.assertRaises(ResearchDepthPoseImportError) as raised:
                import_research_depth_pose_bundle(self._bundle(Path(temporary)))
        self.assertIn("DEPTH_POSE_EXTERNAL_IMPORT_DISABLED", str(raised.exception))

    def test_changed_npz_rgb_is_rejected(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            bundle = self._bundle(root)
            np.savez(root / "frame-005.npz", color_rgb=np.zeros((160, 240, 3), dtype=np.uint8), depth_mm=np.full((160, 240), 20.0, dtype=np.float32), confidence=np.full((160, 240), 0.9, dtype=np.float32), pose_c2w=np.eye(4, dtype=np.float64))
            with self.assertRaises(ResearchDepthPoseImportError) as raised:
                import_research_depth_pose_bundle(bundle)
        self.assertIn("DEPTH_POSE_EXTERNAL_IMPORT_DISABLED", str(raised.exception))

    def test_prediction_path_cannot_escape_bundle(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            bundle = self._bundle(root)
            payload = json.loads(bundle.read_text(encoding="utf-8"))
            payload["frames"][0]["prediction_npz"] = "../outside.npz"
            bundle.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ResearchDepthPoseImportError) as raised:
                import_research_depth_pose_bundle(bundle)
        self.assertIn("DEPTH_POSE_EXTERNAL_IMPORT_DISABLED", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
