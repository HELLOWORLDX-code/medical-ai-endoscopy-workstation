from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend_api.depth_candidate_registration import (
    DepthCandidateRegistrationError,
    register_research_candidate,
)
from backend_api.depth_model_registry import dense_model_capability


METRICS = {
    "depth_error_mm": 1.0,
    "trajectory_drift": 1.0,
    "point_surface_distance_mm": 1.0,
    "valid_reconstruction_rate": 0.9,
}
THRESHOLDS = {
    "max_depth_error_mm": 2.0,
    "max_trajectory_drift": 2.0,
    "max_point_surface_distance_mm": 2.0,
    "min_valid_reconstruction_rate": 0.8,
}
RUNTIME_OUTPUT_CONTRACT = {
    "depth_unit": "mm",
    "pose_conventions": ["c2w_meters_column"],
    "scope": "research_candidate_only_no_patient_mesh",
    "minimum_depth_mm": 5.0,
    "maximum_depth_mm": 250.0,
    "minimum_valid_depth_ratio": 0.15,
    "max_adjacent_median_depth_ratio": 3.0,
}
CALIBRATION_PROFILES = {"scope-a-1080p": "a" * 64}
MODEL_PROVENANCE = {
    "source_repository_url": "https://example.invalid/endo-depth",
    "code_license": "MIT",
    "weights_license": "Research evaluation only",
    "runtime_entrypoint": "runner:predict_depth_pose",
    "runtime_environment": {"python_version": "3.10", "platform": "windows", "acceleration": "cpu_or_cuda"},
}


class DepthCandidateRegistrationContractTests(unittest.TestCase):
    def _write_evidence(self, root: Path, *, metrics: dict[str, float] | None = None) -> tuple[Path, Path]:
        checkpoint = root / "candidate.bin"
        checkpoint.write_bytes(b"depth-candidate")
        report = root / "benchmark.json"
        report.write_text(json.dumps({
            "status": "research_evidence_ready",
            "valid_case_count": 12,
            "metrics": metrics or METRICS,
        }), encoding="utf-8")
        return checkpoint, report

    def test_registers_only_a_research_candidate_and_keeps_mesh_disabled(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkpoint, report = self._write_evidence(root)
            manifest = root / "candidate.manifest.json"
            registered = register_research_candidate(
                candidate_id="endo-depth-v1",
                version="1.0.0",
                checkpoint=checkpoint,
                benchmark_report=report,
                output_manifest=manifest,
                device_profiles=["scope-a-1080p"],
                validated_calibration_profiles=CALIBRATION_PROFILES,
                model_provenance=MODEL_PROVENANCE,
                minimum_validation_case_count=10,
                research_acceptance_thresholds=THRESHOLDS,
                runtime_output_contract=RUNTIME_OUTPUT_CONTRACT,
            )
            capability = dense_model_capability(manifest)
        self.assertEqual(registered["validation_status"], "local_evidence_candidate")
        self.assertEqual(registered["checkpoint_sha256"], sha256(b"depth-candidate").hexdigest())
        self.assertEqual(capability["state"], "research_candidate_local_evidence")
        self.assertFalse(capability["mesh_enabled"])

    def test_rejects_metrics_that_miss_pre_registered_thresholds(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkpoint, report = self._write_evidence(root, metrics={**METRICS, "depth_error_mm": 3.0})
            with self.assertRaises(DepthCandidateRegistrationError):
                register_research_candidate(
                    candidate_id="endo-depth-v1", version="1.0.0", checkpoint=checkpoint,
                    benchmark_report=report, output_manifest=root / "candidate.manifest.json",
                    device_profiles=["scope-a-1080p"], minimum_validation_case_count=10,
                    validated_calibration_profiles=CALIBRATION_PROFILES,
                    model_provenance=MODEL_PROVENANCE,
                    research_acceptance_thresholds=THRESHOLDS,
                    runtime_output_contract=RUNTIME_OUTPUT_CONTRACT,
                )

    def test_tampered_benchmark_report_disables_the_registered_candidate(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkpoint, report = self._write_evidence(root)
            manifest = root / "candidate.manifest.json"
            register_research_candidate(
                candidate_id="endo-depth-v1", version="1.0.0", checkpoint=checkpoint,
                benchmark_report=report, output_manifest=manifest, device_profiles=["scope-a-1080p"],
                validated_calibration_profiles=CALIBRATION_PROFILES,
                model_provenance=MODEL_PROVENANCE,
                minimum_validation_case_count=10, research_acceptance_thresholds=THRESHOLDS,
                runtime_output_contract=RUNTIME_OUTPUT_CONTRACT,
            )
            report.write_text(json.dumps({"status": "research_evidence_ready", "valid_case_count": 12, "metrics": METRICS, "changed": True}), encoding="utf-8")
            capability = dense_model_capability(manifest)
        self.assertEqual(capability["state"], "unavailable")

    def test_rejects_evidence_outside_the_manifest_model_folder(self) -> None:
        with TemporaryDirectory() as temporary, TemporaryDirectory() as external:
            root = Path(temporary)
            checkpoint, report = self._write_evidence(Path(external))
            with self.assertRaises(DepthCandidateRegistrationError):
                register_research_candidate(
                    candidate_id="endo-depth-v1", version="1.0.0", checkpoint=checkpoint,
                    benchmark_report=report, output_manifest=root / "candidate.manifest.json",
                    device_profiles=["scope-a-1080p"], minimum_validation_case_count=10,
                    validated_calibration_profiles=CALIBRATION_PROFILES,
                    model_provenance=MODEL_PROVENANCE,
                    research_acceptance_thresholds=THRESHOLDS,
                    runtime_output_contract=RUNTIME_OUTPUT_CONTRACT,
                )

    def test_rejects_unknown_weight_license(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkpoint, report = self._write_evidence(root)
            with self.assertRaises(DepthCandidateRegistrationError):
                register_research_candidate(
                    candidate_id="endo-depth-v1", version="1.0.0", checkpoint=checkpoint,
                    benchmark_report=report, output_manifest=root / "candidate.manifest.json",
                    device_profiles=["scope-a-1080p"], validated_calibration_profiles=CALIBRATION_PROFILES,
                    model_provenance={**MODEL_PROVENANCE, "weights_license": "unknown"},
                    minimum_validation_case_count=10, research_acceptance_thresholds=THRESHOLDS,
                    runtime_output_contract=RUNTIME_OUTPUT_CONTRACT,
                )


if __name__ == "__main__":
    unittest.main()
