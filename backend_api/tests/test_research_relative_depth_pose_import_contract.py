from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from backend_api.relative_frame_evidence import RelativeFrameEvidenceError, RelativeFrameEvidenceStore
from backend_api.relative_model_evidence import RelativeModelEvidenceError, RelativeModelEvidenceStore
from backend_api.research_relative_depth_pose_import import ResearchRelativeDepthPoseImportError, import_relative_depth_pose_bundle


VIDEO_HASH = "b" * 64
SESSION_ID = "video_1234567890abcdef"


class ResearchRelativeDepthPoseImportContractTests(unittest.TestCase):
    def _bundle(self, root: Path, store: RelativeFrameEvidenceStore, model_store: RelativeModelEvidenceStore) -> Path:
        model_bytes = b"relative-depth-pose-candidate"
        (root / "candidate.bin").write_bytes(model_bytes)
        metrics = {"depth_error_mm": 1.0, "trajectory_drift": 1.0, "point_surface_distance_mm": 1.0, "valid_reconstruction_rate": 0.9}
        report = root / "report.json"
        report.write_text(json.dumps({"status": "research_evidence_ready", "valid_case_count": 12, "metrics": metrics}), encoding="utf-8")
        (root / "model.manifest.json").write_text(json.dumps({
            "model_id": "endo3r-research", "version": "candidate", "validation_status": "local_evidence_candidate",
            "device_profiles": ["scope-a"], "validated_calibration_profiles": {"scope-a": "a" * 64},
            "model_provenance": {"source_repository_url": "https://github.com/wrld/Endo3R", "code_license": "MIT", "weights_license": "Research evaluation only", "runtime_entrypoint": "demo.py", "runtime_environment": {"python_version": "3.11", "platform": "windows", "acceleration": "cpu_or_cuda"}},
            "model_path": "candidate.bin", "checkpoint_sha256": sha256(model_bytes).hexdigest(),
            "geometry_benchmark_report": "report.json", "geometry_benchmark_report_sha256": sha256(report.read_bytes()).hexdigest(),
            "minimum_validation_case_count": 10,
            "research_acceptance_thresholds": {"max_depth_error_mm": 2, "max_trajectory_drift": 2, "max_point_surface_distance_mm": 2, "min_valid_reconstruction_rate": 0.8},
            "relative_runtime_output_contract": {"depth_unit": "model_relative", "pose_conventions": ["c2w_model_relative"], "scope": "relative_geometry_research_only_no_mesh_or_measurement", "allow_uncalibrated_video": True},
            "metrics": metrics,
        }), encoding="utf-8")
        entries: list[dict[str, object]] = []
        records: list[dict[str, object]] = []
        for index in range(24):
            color = np.full((160, 160, 3), index, dtype=np.uint8)
            np.savez_compressed(root / f"frame-{index}.npz", color_rgb=color, depth_relative=np.full((160, 160), 0.5, dtype=np.float32), confidence=np.full((160, 160), 0.95, dtype=np.float32), pose_c2w=np.eye(4, dtype=np.float64))
            entries.append({"prediction_npz": f"frame-{index}.npz", "source_frame_index": index, "source_timestamp_ms": index * 40})
            records.append({"source_frame_index": index, "source_timestamp_ms": index * 40, "frame_sha256": sha256(color.tobytes()).hexdigest()})
        evidence = store.issue_from_verified_video(
            video_session_id=SESSION_ID,
            source_video_sha256=VIDEO_HASH,
            reconstruction_quality={"state": "relative_map_only"},
            calibration={"state": "uncalibrated"},
            frame_manifest={"source_video_sha256": VIDEO_HASH, "preprocessing": {"color_order": "rgb", "undistorted": False, "calibration_state": "uncalibrated"}, "frames": records},
        )
        # The public importer is intentionally disabled until the model runs
        # in a managed, attested local runtime. A syntactically valid ID keeps
        # this fixture focused on proving that no external result can bypass it.
        model_evidence = {"evidence_id": "relative_model_" + "c" * 32}
        bundle = root / "bundle.json"
        bundle.write_text(json.dumps({"trusted_model_evidence_id": model_evidence["evidence_id"], "source_video_sha256": VIDEO_HASH, "trusted_evidence_id": evidence["evidence_id"], "depth_unit": "model_relative", "pose_convention": "c2w_model_relative", "frames": entries}), encoding="utf-8")
        return bundle

    def test_external_relative_bundle_is_disabled_before_any_output_is_read(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = RelativeFrameEvidenceStore(root / "evidence")
            model_store = RelativeModelEvidenceStore(root / "model-evidence")
            with self.assertRaises(ResearchRelativeDepthPoseImportError) as raised:
                import_relative_depth_pose_bundle(self._bundle(root, store, model_store), evidence_store=store, model_evidence_store=model_store)
        self.assertIn("RELATIVE_DEPTH_POSE_EXTERNAL_IMPORT_DISABLED", str(raised.exception))

    def test_changed_rgb_cannot_enter_relative_geometry_review(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = RelativeFrameEvidenceStore(root / "evidence")
            model_store = RelativeModelEvidenceStore(root / "model-evidence")
            bundle = self._bundle(root, store, model_store)
            with np.load(root / "frame-3.npz", allow_pickle=False) as output:
                np.savez_compressed(root / "frame-3.npz", color_rgb=np.full((160, 160, 3), 255, dtype=np.uint8), depth_relative=output["depth_relative"], confidence=output["confidence"], pose_c2w=output["pose_c2w"])
            with self.assertRaises(ResearchRelativeDepthPoseImportError) as raised:
                import_relative_depth_pose_bundle(bundle, evidence_store=store, model_evidence_store=model_store)
        self.assertIn("RELATIVE_DEPTH_POSE_EXTERNAL_IMPORT_DISABLED", str(raised.exception))

    def test_metric_unit_cannot_be_claimed_by_the_relative_importer(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = RelativeFrameEvidenceStore(root / "evidence")
            model_store = RelativeModelEvidenceStore(root / "model-evidence")
            bundle = self._bundle(root, store, model_store)
            payload = json.loads(bundle.read_text(encoding="utf-8"))
            payload["depth_unit"] = "mm"
            bundle.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ResearchRelativeDepthPoseImportError) as raised:
                import_relative_depth_pose_bundle(bundle, evidence_store=store, model_evidence_store=model_store)
        self.assertIn("RELATIVE_DEPTH_POSE_EXTERNAL_IMPORT_DISABLED", str(raised.exception))

    def test_changed_model_manifest_invalidates_signed_candidate_evidence(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = RelativeFrameEvidenceStore(root / "evidence")
            model_store = RelativeModelEvidenceStore(root / "model-evidence")
            bundle = self._bundle(root, store, model_store)
            manifest = root / "model.manifest.json"
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            payload["version"] = "replaced-after-registration"
            manifest.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ResearchRelativeDepthPoseImportError) as raised:
                import_relative_depth_pose_bundle(bundle, evidence_store=store, model_evidence_store=model_store)
        self.assertIn("RELATIVE_DEPTH_POSE_EXTERNAL_IMPORT_DISABLED", str(raised.exception))

    def test_bundle_cannot_replace_signed_model_evidence_with_manifest_path(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = RelativeFrameEvidenceStore(root / "evidence")
            model_store = RelativeModelEvidenceStore(root / "model-evidence")
            bundle = self._bundle(root, store, model_store)
            payload = json.loads(bundle.read_text(encoding="utf-8"))
            payload.pop("trusted_model_evidence_id")
            payload["model_manifest"] = "model.manifest.json"
            bundle.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ResearchRelativeDepthPoseImportError) as raised:
                import_relative_depth_pose_bundle(bundle, evidence_store=store, model_evidence_store=model_store)
        self.assertIn("RELATIVE_DEPTH_POSE_EXTERNAL_IMPORT_DISABLED", str(raised.exception))

    def test_local_manifest_cannot_self_issue_model_evidence(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = RelativeFrameEvidenceStore(root / "evidence")
            model_store = RelativeModelEvidenceStore(root / "model-evidence")
            self._bundle(root, store, model_store)
            with self.assertRaises(RelativeModelEvidenceError) as raised:
                model_store.issue_from_local_registry(root / "model.manifest.json")
        self.assertEqual(str(raised.exception), "RELATIVE_MODEL_EVIDENCE_EXTERNAL_ATTESTATION_REQUIRED")

    def test_repeated_screenshot_sequence_cannot_be_sealed_as_video_evidence(self) -> None:
        with TemporaryDirectory() as temporary:
            store = RelativeFrameEvidenceStore(Path(temporary) / "evidence")
            color = np.zeros((160, 160, 3), dtype=np.uint8)
            records = [{"source_frame_index": index, "source_timestamp_ms": index * 40, "frame_sha256": sha256(color.tobytes()).hexdigest()} for index in range(24)]
            with self.assertRaises(RelativeFrameEvidenceError) as raised:
                store.issue_from_verified_video(video_session_id=SESSION_ID, source_video_sha256=VIDEO_HASH, reconstruction_quality={"state": "relative_map_only"}, calibration={"state": "uncalibrated"}, frame_manifest={"source_video_sha256": VIDEO_HASH, "preprocessing": {"color_order": "rgb", "undistorted": False, "calibration_state": "uncalibrated"}, "frames": records})
        self.assertEqual(str(raised.exception), "RELATIVE_EVIDENCE_SEQUENCE_INVALID")


if __name__ == "__main__":
    unittest.main()
