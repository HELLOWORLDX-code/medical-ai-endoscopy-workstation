from __future__ import annotations

from hashlib import sha256
import unittest

import numpy as np

from backend_api.depth_pose_runtime_contract import DepthPoseRuntimeContractError, normalize_research_depth_pose_outputs


VIDEO_HASH = "a" * 64
PROFILE_HASH = "b" * 64
CALIBRATION = {"state": "matched_validated", "profile_id": "scope-a", "profile_sha256": PROFILE_HASH}
CAPABILITY = {
    "state": "research_candidate_local_evidence",
    "mesh_enabled": False,
    "device_profiles": ["scope-a"],
    "validated_calibration_profiles": {"scope-a": PROFILE_HASH},
    "runtime_output_contract": {
        "depth_unit": "mm",
        "pose_conventions": ["c2w_meters_column", "c2w_millimeters_row"],
        "scope": "research_candidate_only_no_patient_mesh",
        "minimum_depth_mm": 5.0,
        "maximum_depth_mm": 250.0,
        "minimum_valid_depth_ratio": 0.15,
        "max_adjacent_median_depth_ratio": 3.0,
    },
}


def rgb(index: int) -> np.ndarray:
    return np.full((160, 240, 3), index, dtype=np.uint8)


def manifest() -> dict[str, object]:
    return {
        "source_video_sha256": VIDEO_HASH,
        "preprocessing": {"color_order": "rgb", "undistorted": True, "calibration_profile_id": "scope-a", "calibration_profile_sha256": PROFILE_HASH},
        "frames": [{"source_frame_index": index, "source_timestamp_ms": index * 40, "frame_sha256": sha256(rgb(index).tobytes()).hexdigest()} for index in range(24)],
    }


def outputs() -> list[dict[str, object]]:
    return [{
        "color_rgb": rgb(index), "depth_mm": np.full((160, 240), 20.0, dtype=np.float32),
        "confidence": np.full((160, 240), 0.95, dtype=np.float32), "pose_c2w": np.eye(4, dtype=np.float64),
        "source_frame_index": index, "source_timestamp_ms": index * 40,
    } for index in range(24)]


class DepthPoseRuntimeContractTests(unittest.TestCase):
    def normalize(self, **overrides: object) -> list[dict[str, object]]:
        return normalize_research_depth_pose_outputs(
            overrides.get("outputs", outputs()), capability=overrides.get("capability", CAPABILITY),
            calibration=overrides.get("calibration", CALIBRATION), frame_manifest=overrides.get("frame_manifest", manifest()),
            pose_convention=overrides.get("pose_convention", "c2w_meters_column"), depth_unit=overrides.get("depth_unit", "mm"),
        )

    def test_research_candidate_normalizes_only_to_research_records(self) -> None:
        result = self.normalize()
        self.assertEqual(len(result), 24)
        self.assertEqual(result[0]["clinical_scope"], "research_candidate_only_no_patient_mesh")
        self.assertEqual(result[0]["pose_convention"], "c2w_meters")

    def test_c3vd_row_millimeter_pose_is_converted_explicitly(self) -> None:
        candidate_outputs = outputs()
        row_pose = np.eye(4, dtype=np.float64)
        row_pose[3, 0] = 125.0
        candidate_outputs[0]["pose_c2w"] = row_pose
        result = self.normalize(outputs=candidate_outputs, pose_convention="c2w_millimeters_row")
        self.assertAlmostEqual(float(result[0]["pose_c2w"][0, 3]), 0.125)

    def test_candidate_cannot_run_on_another_scope_profile(self) -> None:
        with self.assertRaises(DepthPoseRuntimeContractError) as raised:
            self.normalize(calibration={**CALIBRATION, "profile_id": "scope-b"})
        self.assertEqual(raised.exception.code, "DEPTH_POSE_DEVICE_PROFILE_MISMATCH")

    def test_replaced_rgb_cannot_reach_research_validation(self) -> None:
        candidate_outputs = outputs()
        candidate_outputs[3]["color_rgb"] = np.zeros((160, 240, 3), dtype=np.uint8)
        with self.assertRaises(DepthPoseRuntimeContractError) as raised:
            self.normalize(outputs=candidate_outputs)
        self.assertEqual(raised.exception.code, "DEPTH_POSE_RGB_HASH_MISMATCH")

    def test_ambiguous_pose_convention_is_rejected(self) -> None:
        with self.assertRaises(DepthPoseRuntimeContractError) as raised:
            self.normalize(pose_convention="maybe_c2w")
        self.assertEqual(raised.exception.code, "DEPTH_POSE_CONVENTION_UNSUPPORTED")

    def test_unregistered_model_pose_convention_is_rejected(self) -> None:
        contract = {**CAPABILITY["runtime_output_contract"], "pose_conventions": ["c2w_meters_column"]}
        with self.assertRaises(DepthPoseRuntimeContractError) as raised:
            self.normalize(capability={**CAPABILITY, "runtime_output_contract": contract}, pose_convention="c2w_millimeters_row")
        self.assertEqual(raised.exception.code, "DEPTH_POSE_MODEL_CONTRACT_MISMATCH")

    def test_changed_calibration_hash_cannot_reach_candidate_validation(self) -> None:
        with self.assertRaises(DepthPoseRuntimeContractError) as raised:
            self.normalize(calibration={**CALIBRATION, "profile_sha256": "c" * 64})
        self.assertEqual(raised.exception.code, "DEPTH_POSE_DEVICE_PROFILE_MISMATCH")

    def test_out_of_range_depth_is_not_accepted_as_valid_coverage(self) -> None:
        candidate_outputs = outputs()
        candidate_outputs[0]["depth_mm"] = np.full((160, 240), 480.0, dtype=np.float32)
        with self.assertRaises(DepthPoseRuntimeContractError) as raised:
            self.normalize(outputs=candidate_outputs)
        self.assertEqual(raised.exception.code, "DEPTH_POSE_DEPTH_COVERAGE_INSUFFICIENT")

    def test_abrupt_adjacent_depth_scale_drift_is_rejected(self) -> None:
        candidate_outputs = outputs()
        candidate_outputs[1]["depth_mm"] = np.full((160, 240), 100.0, dtype=np.float32)
        with self.assertRaises(DepthPoseRuntimeContractError) as raised:
            self.normalize(outputs=candidate_outputs)
        self.assertEqual(raised.exception.code, "DEPTH_POSE_SCALE_DRIFT")

    def test_reordered_manifest_cannot_enter_candidate_validation(self) -> None:
        candidate_manifest = manifest()
        candidate_manifest["frames"][7], candidate_manifest["frames"][8] = candidate_manifest["frames"][8], candidate_manifest["frames"][7]
        with self.assertRaises(DepthPoseRuntimeContractError) as raised:
            self.normalize(frame_manifest=candidate_manifest)
        self.assertEqual(raised.exception.code, "DEPTH_POSE_MANIFEST_INVALID")


if __name__ == "__main__":
    unittest.main()
