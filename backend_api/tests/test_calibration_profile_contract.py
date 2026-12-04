from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from backend_api.calibration_service import CalibrationError, CalibrationProfileStore, calibrate_checkerboard_images, profile_from_payload


def valid_profile(**changes: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "profile_id": "calibration_0123456789abcdef",
        "device_label": "本地测试内镜设备 A",
        "width": 1920,
        "height": 1080,
        "camera_matrix": [1250.0, 0.0, 960.0, 0.0, 1248.0, 540.0, 0.0, 0.0, 1.0],
        "distortion_coefficients": [-0.18, 0.04, 0.0, 0.0, 0.0],
        "source": "checkerboard",
        "status": "validated",
        "checkerboard_images": 14,
        "reprojection_error_px": 0.42,
        "field_of_view_degrees": 140.0,
        "illumination_profile": "fixed_white_led",
        "optical_metadata_source": "manufacturer",
    }
    payload.update(changes)
    return payload


class CalibrationProfileContractTests(unittest.TestCase):
    def test_validated_checkerboard_profile_matches_exact_video_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = CalibrationProfileStore(Path(directory))
            saved = store.save(valid_profile())
            matched = store.match_video(saved.profile_id, width=1920, height=1080)

        self.assertEqual(matched["state"], "matched_validated")
        self.assertEqual(matched["profile"]["device_label"], "本地测试内镜设备 A")
        self.assertEqual(len(matched["camera_matrix"]), 9)
        self.assertEqual(len(matched["profile_sha256"]), 64)
        self.assertEqual(matched["profile_sha256"], matched["profile"]["profile_sha256"])
        self.assertEqual(matched["profile"]["field_of_view_degrees"], 140.0)
        self.assertEqual(matched["profile"]["illumination_profile"], "fixed_white_led")

    def test_resolution_mismatch_never_uses_calibration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = CalibrationProfileStore(Path(directory))
            saved = store.save(valid_profile())
            matched = store.match_video(saved.profile_id, width=1280, height=720)

        self.assertEqual(matched["state"], "resolution_mismatch")
        self.assertNotIn("camera_matrix", matched)

    def test_manual_or_low_quality_profile_cannot_be_marked_validated(self) -> None:
        with self.assertRaises(CalibrationError):
            profile_from_payload(valid_profile(source="manual"))
        with self.assertRaises(CalibrationError):
            profile_from_payload(valid_profile(checkerboard_images=5))
        with self.assertRaises(CalibrationError):
            profile_from_payload(valid_profile(reprojection_error_px=1.1))

    def test_optical_metadata_is_validated_without_promoting_manual_calibration(self) -> None:
        with self.assertRaises(CalibrationError):
            profile_from_payload(valid_profile(field_of_view_degrees=300.0))
        with self.assertRaises(CalibrationError):
            profile_from_payload(valid_profile(illumination_profile="x" * 81))
        with self.assertRaises(CalibrationError):
            profile_from_payload(valid_profile(optical_metadata_source="guess"))
        with self.assertRaises(CalibrationError):
            profile_from_payload(valid_profile(source="manual", optical_metadata_source="manufacturer"))

    def test_store_rejects_tampered_profile_identifier(self) -> None:
        with self.assertRaises(CalibrationError):
            profile_from_payload(valid_profile(profile_id="../calibration_forged"))

    def test_checkerboard_workflow_requires_a_meaningful_local_image_set(self) -> None:
        with self.assertRaises(CalibrationError) as raised:
            calibrate_checkerboard_images(
                [Path("image-1.png")] * 9,
                device_label="本地测试内镜设备 A",
                board_columns=9,
                board_rows=6,
                square_size_mm=10.0,
            )
        self.assertEqual(raised.exception.code, "CALIBRATION_INPUT_INSUFFICIENT")


if __name__ == "__main__":
    unittest.main()
