from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from backend_api.dense_fusion_authorization import (
    DenseFusionAuthorizationError,
    DenseFusionAuthorizationService,
    VerifiedDenseFusionContext,
)
from backend_api.dense_reconstruction_service import DenseReconstructionError, fuse_verified_depth_sequence


CAPABILITY = {"state": "device_case_approved", "mesh_enabled": True, "model_id": "depth-v1", "version": "1.0.0", "checkpoint_sha256": "a" * 64}
QUALITY = {"state": "relative_map_candidate", "source_video_sha256": "b" * 64, "report_sha256": "c" * 64, "window_start_ms": 0, "window_end_ms": 1000, "checked_frames": 24}
CALIBRATION = {"state": "matched_validated", "profile_id": "calibration_fixture", "profile_sha256": "d" * 64, "camera_matrix": [1.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0], "distortion_coefficients": [0.0, 0.0, 0.0, 0.0]}
PROVENANCE = {"model_id": "depth-v1", "version": "1.0.0", "checkpoint_sha256": "a" * 64}
DOCTOR_APPROVAL = {
    "doctor_id": "reviewer_fixture",
    "scope": "research_dense_mesh",
    "approved_at": datetime.now(timezone.utc).isoformat(),
}


def verified_frame(index: int, timestamp_ms: int, **overrides: object) -> dict[str, object]:
    """A minimal frame that reached the admitted model-output boundary."""
    frame: dict[str, object] = {
        "color_rgb": np.zeros((12, 12, 3), dtype=np.uint8),
        "depth_mm": np.full((12, 12), 30.0, dtype=np.float32),
        "confidence": np.full((12, 12), 0.95, dtype=np.float32),
        "pose_c2w": np.eye(4, dtype=np.float64),
        "source_frame_index": index,
        "source_timestamp_ms": timestamp_ms,
        "source_video_sha256": "b" * 64,
        "frame_sha256": sha256(np.zeros((12, 12, 3), dtype=np.uint8).tobytes()).hexdigest(),
        "calibration_profile_id": "calibration_fixture",
        "undistorted": True,
        "depth_unit": "mm",
        "pose_convention": "c2w_meters",
    }
    frame.update(overrides)
    return frame


def verified_sequence(**overrides: object) -> list[dict[str, object]]:
    return [verified_frame(index, index * 40, **overrides) for index in range(24)]


def frame_manifest() -> dict[str, object]:
    return {
        "source_video_sha256": "b" * 64,
        "preprocessing": {
            "color_order": "rgb",
            "undistorted": True,
            "calibration_profile_id": "calibration_fixture",
            "calibration_profile_sha256": "d" * 64,
        },
        "frames": [
            {
                "source_frame_index": index,
                "source_timestamp_ms": index * 40,
                "frame_sha256": sha256(np.zeros((12, 12, 3), dtype=np.uint8).tobytes()).hexdigest(),
            }
            for index in range(24)
        ],
    }


class DenseReconstructionContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = TemporaryDirectory()
        self._authorization = DenseFusionAuthorizationService(Path(self._temporary.name))

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def approved_authorization(self, **overrides: object) -> object:
        capability = dict(overrides.get("capability") or CAPABILITY)
        quality_gate = dict(overrides.get("quality_gate") or QUALITY)
        camera_calibration = dict(overrides.get("camera_calibration") or CALIBRATION)
        model_provenance = dict(overrides.get("model_provenance") or PROVENANCE)
        manifest = dict(overrides.get("frame_manifest") or frame_manifest())
        return self._authorization._issue_after_external_verified_receipt(
            exam_id="CASE-123456",
            capability=capability,
            quality_gate=quality_gate,
            camera_calibration=camera_calibration,
            model_provenance=model_provenance,
            frame_manifest=manifest,
            doctor_approval=DOCTOR_APPROVAL,
        )

    def approved_context(self, **overrides: object) -> object:
        authorization = self.approved_authorization(**overrides)
        return self._authorization.verify(authorization, exam_id="CASE-123456")

    def test_research_candidate_cannot_enter_patient_tsdf(self) -> None:
        with self.assertRaises(DenseFusionAuthorizationError) as raised:
            self.approved_context(capability={"state": "research_candidate", "mesh_enabled": False})
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_NOT_APPROVED")

    def test_public_issuance_refuses_caller_supplied_status_dictionaries(self) -> None:
        with self.assertRaises(DenseFusionAuthorizationError) as raised:
            self._authorization.issue_for_verified_case(
                exam_id="CASE-123456",
                capability=CAPABILITY,
                quality_gate=QUALITY,
                camera_calibration=CALIBRATION,
                model_provenance=PROVENANCE,
                frame_manifest=frame_manifest(),
                doctor_approval=DOCTOR_APPROVAL,
            )
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_ISSUANCE_DISABLED")

    def test_quality_gate_blocks_dense_fusion_before_runtime_load(self) -> None:
        with self.assertRaises(DenseFusionAuthorizationError) as raised:
            self.approved_context(quality_gate={"state": "relative_map_only"})
        self.assertEqual(raised.exception.code, "DENSE_EVIDENCE_NOT_APPROVED")

    def test_unvalidated_calibration_blocks_dense_fusion_before_runtime_load(self) -> None:
        with self.assertRaises(DenseFusionAuthorizationError) as raised:
            self.approved_context(camera_calibration={"state": "uncalibrated"})
        self.assertEqual(raised.exception.code, "DENSE_EVIDENCE_NOT_APPROVED")

    def test_short_sequence_never_generates_a_mesh(self) -> None:
        with self.assertRaises(DenseReconstructionError) as raised:
            fuse_verified_depth_sequence([], context=self.approved_context())
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_FUSION_DISABLED")

    def test_output_from_another_checkpoint_cannot_enter_tsdf(self) -> None:
        with self.assertRaises(DenseFusionAuthorizationError) as raised:
            self.approved_context(model_provenance={**PROVENANCE, "checkpoint_sha256": "b" * 64})
        self.assertEqual(raised.exception.code, "DENSE_MODEL_PROVENANCE_MISMATCH")

    def test_plain_mapping_cannot_be_used_as_a_mesh_approval(self) -> None:
        with self.assertRaises(DenseReconstructionError) as raised:
            fuse_verified_depth_sequence([], context={})  # type: ignore[arg-type]
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_FUSION_DISABLED")

    def test_manually_constructed_verified_context_cannot_generate_a_patient_mesh(self) -> None:
        forged = VerifiedDenseFusionContext(
            exam_id="CASE-123456",
            capability=CAPABILITY,
            quality_gate=QUALITY,
            camera_calibration=CALIBRATION,
            model_provenance=PROVENANCE,
            frame_manifest=frame_manifest(),
            frame_manifest_sha256="e" * 64,
            authorization_id="forged-context",
        )
        with self.assertRaises(DenseReconstructionError) as raised:
            fuse_verified_depth_sequence([], context=forged)
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_FUSION_DISABLED")

    def test_authorization_cannot_be_reused_for_another_case(self) -> None:
        authorization = self.approved_authorization()
        with self.assertRaises(DenseFusionAuthorizationError) as raised:
            self._authorization.verify(authorization, exam_id="CASE-OTHER")
        self.assertEqual(raised.exception.code, "DENSE_AUTHORIZATION_CASE_MISMATCH")

    def test_tampered_authorization_payload_is_rejected(self) -> None:
        authorization = self.approved_authorization()
        authorization.payload["exam_id"] = "CASE-TAMPERED"
        with self.assertRaises(DenseFusionAuthorizationError) as raised:
            self._authorization.verify(authorization, exam_id="CASE-TAMPERED")
        self.assertEqual(raised.exception.code, "DENSE_AUTHORIZATION_INTEGRITY_FAILED")

    def test_short_frame_manifest_cannot_be_authorized(self) -> None:
        invalid_manifest = frame_manifest()
        invalid_manifest["frames"] = invalid_manifest["frames"][:23]
        with self.assertRaises(DenseFusionAuthorizationError) as raised:
            self.approved_authorization(frame_manifest=invalid_manifest)
        self.assertEqual(raised.exception.code, "DENSE_FRAME_MANIFEST_INVALID")

    def test_manifest_with_unproven_preprocessing_cannot_be_authorized(self) -> None:
        invalid_manifest = frame_manifest()
        invalid_manifest["preprocessing"] = {"color_order": "bgr", "undistorted": False}
        with self.assertRaises(DenseFusionAuthorizationError) as raised:
            self.approved_authorization(frame_manifest=invalid_manifest)
        self.assertEqual(raised.exception.code, "DENSE_FRAME_MANIFEST_INVALID")

    def test_low_confidence_depth_never_reaches_the_tsdf_runtime(self) -> None:
        frames = verified_sequence()
        frames[0] = verified_frame(0, 0, confidence=np.zeros((12, 12), dtype=np.float32))
        with self.assertRaises(DenseReconstructionError) as raised:
            fuse_verified_depth_sequence(frames, context=self.approved_context())
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_FUSION_DISABLED")

    def test_out_of_envelope_depth_never_reaches_the_tsdf_runtime(self) -> None:
        frames = verified_sequence()
        frames[0] = verified_frame(0, 0, depth_mm=np.full((12, 12), 900.0, dtype=np.float32))
        with self.assertRaises(DenseReconstructionError) as raised:
            fuse_verified_depth_sequence(frames, context=self.approved_context())
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_FUSION_DISABLED")

    def test_abrupt_depth_scale_drift_never_reaches_the_tsdf_runtime(self) -> None:
        frames = verified_sequence()
        frames[1] = verified_frame(1, 40, depth_mm=np.full((12, 12), 150.0, dtype=np.float32))
        with self.assertRaises(DenseReconstructionError) as raised:
            fuse_verified_depth_sequence(frames, context=self.approved_context())
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_FUSION_DISABLED")

    def test_duplicate_or_out_of_order_source_frames_never_reach_the_tsdf_runtime(self) -> None:
        frames = verified_sequence()
        frames[-1] = verified_frame(1, 920)
        with self.assertRaises(DenseReconstructionError) as raised:
            fuse_verified_depth_sequence(frames, context=self.approved_context())
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_FUSION_DISABLED")

    def test_frame_without_matching_undistortion_proof_never_reaches_the_tsdf_runtime(self) -> None:
        frames = verified_sequence()
        frames[1] = verified_frame(1, 40, undistorted=False)
        with self.assertRaises(DenseReconstructionError) as raised:
            fuse_verified_depth_sequence(frames, context=self.approved_context())
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_FUSION_DISABLED")

    def test_non_rigid_pose_never_reaches_the_tsdf_runtime(self) -> None:
        invalid_pose = np.eye(4, dtype=np.float64)
        invalid_pose[0, 0] = 1.2
        frames = verified_sequence()
        frames[1] = verified_frame(1, 40, pose_c2w=invalid_pose)
        with self.assertRaises(DenseReconstructionError) as raised:
            fuse_verified_depth_sequence(frames, context=self.approved_context())
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_FUSION_DISABLED")

    def test_replaced_rgb_pixels_never_reach_the_tsdf_runtime(self) -> None:
        frames = verified_sequence()
        replacement = np.full((12, 12, 3), 255, dtype=np.uint8)
        frames[2] = verified_frame(2, 80, color_rgb=replacement)
        with self.assertRaises(DenseReconstructionError) as raised:
            fuse_verified_depth_sequence(frames, context=self.approved_context())
        self.assertEqual(raised.exception.code, "DENSE_PATIENT_MESH_FUSION_DISABLED")


if __name__ == "__main__":
    unittest.main()
