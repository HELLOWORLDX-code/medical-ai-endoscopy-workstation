from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import json
import unittest

from backend_api.depth_model_registry import dense_model_capability


class DepthModelRegistryTests(unittest.TestCase):
    def test_missing_manifest_fails_closed(self) -> None:
        self.assertFalse(dense_model_capability(Path("missing.manifest.json"))["mesh_enabled"])

    def test_even_approved_manifest_does_not_open_mesh(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "model.bin").write_bytes(b"candidate")
            model_hash = sha256(b"candidate").hexdigest()
            (root / "benchmark.json").write_text(json.dumps({
                "status": "research_evidence_ready",
                "valid_case_count": 3,
                "metrics": {key: 1 for key in ["depth_error_mm","trajectory_drift","point_surface_distance_mm","lesion_localization_error_mm","valid_reconstruction_rate"]},
            }), encoding="utf-8")
            manifest = root / "model.manifest.json"
            manifest.write_text(json.dumps({"model_id":"depth", "version":"1", "validation_status":"approved", "device_profiles":["device"], "validated_calibration_profiles":{"device":"a" * 64}, "model_provenance":{"source_repository_url":"https://example.invalid/endo-depth","code_license":"MIT","weights_license":"research","runtime_entrypoint":"runner:predict_depth_pose","runtime_environment":{"python_version":"3.10","platform":"windows","acceleration":"cpu_or_cuda"}}, "model_path":"model.bin", "checkpoint_sha256":model_hash, "geometry_benchmark_report":"benchmark.json", "minimum_validation_case_count":3, "research_acceptance_thresholds": {"max_depth_error_mm":2, "max_trajectory_drift":2, "max_point_surface_distance_mm":2, "max_lesion_localization_error_mm":2, "min_valid_reconstruction_rate":0.8}, "metrics": {key: 1 for key in ["depth_error_mm","trajectory_drift","point_surface_distance_mm","lesion_localization_error_mm","valid_reconstruction_rate"]}}), encoding="utf-8")
            result = dense_model_capability(manifest)
        self.assertEqual(result["state"], "research_candidate_local_evidence")
        self.assertFalse(result["mesh_enabled"])

    def test_missing_geometry_report_fails_closed(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "model.bin").write_bytes(b"candidate")
            model_hash = sha256(b"candidate").hexdigest()
            manifest = root / "model.manifest.json"
            manifest.write_text(json.dumps({"model_id":"depth", "version":"1", "validation_status":"approved", "device_profiles":["device"], "validated_calibration_profiles":{"device":"a" * 64}, "model_provenance":{"source_repository_url":"https://example.invalid/endo-depth","code_license":"MIT","weights_license":"research","runtime_entrypoint":"runner:predict_depth_pose","runtime_environment":{"python_version":"3.10","platform":"windows","acceleration":"cpu_or_cuda"}}, "model_path":"model.bin", "checkpoint_sha256":model_hash, "geometry_benchmark_report":"missing.json", "minimum_validation_case_count":3, "research_acceptance_thresholds": {"max_depth_error_mm":2, "max_trajectory_drift":2, "max_point_surface_distance_mm":2, "max_lesion_localization_error_mm":2, "min_valid_reconstruction_rate":0.8}, "metrics": {key: 1 for key in ["depth_error_mm","trajectory_drift","point_surface_distance_mm","lesion_localization_error_mm","valid_reconstruction_rate"]}}), encoding="utf-8")
            result = dense_model_capability(manifest)
        self.assertEqual(result["state"], "unavailable")

    def test_malformed_device_profile_scope_fails_closed(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "model.bin").write_bytes(b"candidate")
            model_hash = sha256(b"candidate").hexdigest()
            metrics = {key: 1 for key in ["depth_error_mm", "trajectory_drift", "point_surface_distance_mm", "lesion_localization_error_mm", "valid_reconstruction_rate"]}
            (root / "benchmark.json").write_text(json.dumps({"status": "research_evidence_ready", "valid_case_count": 3, "metrics": metrics}), encoding="utf-8")
            manifest = root / "model.manifest.json"
            manifest.write_text(json.dumps({"model_id":"depth", "version":"1", "validation_status":"approved", "device_profiles":"scope-a", "model_path":"model.bin", "checkpoint_sha256":model_hash, "geometry_benchmark_report":"benchmark.json", "minimum_validation_case_count":3, "research_acceptance_thresholds": {"max_depth_error_mm":2, "max_trajectory_drift":2, "max_point_surface_distance_mm":2, "max_lesion_localization_error_mm":2, "min_valid_reconstruction_rate":0.8}, "metrics": metrics}), encoding="utf-8")
            result = dense_model_capability(manifest)
        self.assertEqual(result["state"], "unavailable")

    def test_metrics_outside_pre_registered_research_thresholds_fail_closed(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "model.bin").write_bytes(b"candidate")
            model_hash = sha256(b"candidate").hexdigest()
            metrics = {key: 1 for key in ["depth_error_mm", "trajectory_drift", "point_surface_distance_mm", "lesion_localization_error_mm", "valid_reconstruction_rate"]}
            metrics["depth_error_mm"] = 50
            (root / "benchmark.json").write_text(json.dumps({"status": "research_evidence_ready", "valid_case_count": 3, "metrics": metrics}), encoding="utf-8")
            manifest = root / "model.manifest.json"
            manifest.write_text(json.dumps({"model_id":"depth", "version":"1", "validation_status":"approved", "device_profiles":["device"], "validated_calibration_profiles":{"device":"a" * 64}, "model_provenance":{"source_repository_url":"https://example.invalid/endo-depth","code_license":"MIT","weights_license":"research","runtime_entrypoint":"runner:predict_depth_pose","runtime_environment":{"python_version":"3.10","platform":"windows","acceleration":"cpu_or_cuda"}}, "model_path":"model.bin", "checkpoint_sha256":model_hash, "geometry_benchmark_report":"benchmark.json", "minimum_validation_case_count":3, "research_acceptance_thresholds": {"max_depth_error_mm":2, "max_trajectory_drift":2, "max_point_surface_distance_mm":2, "max_lesion_localization_error_mm":2, "min_valid_reconstruction_rate":0.8}, "metrics": metrics}), encoding="utf-8")
            result = dense_model_capability(manifest)
        self.assertEqual(result["state"], "unavailable")
        self.assertIn("验收阈值", result["message"])


if __name__ == "__main__":
    unittest.main()
