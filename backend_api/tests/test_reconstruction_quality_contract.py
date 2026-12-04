from __future__ import annotations

import unittest

from backend_api.reconstruction_quality import (
    QUALITY_NOTICE,
    RECONSTRUCTION_WINDOW_VERSION,
    keyframe_quality_from_metrics,
    quality_from_metrics,
    reconstruction_window_spec,
)
from backend_api.reconstruction_service import _require_quality_evidence_for_window
from backend_api.video_service import VideoServiceError


class ReconstructionQualityContractTests(unittest.TestCase):
    def test_reconstruction_uses_only_frames_covered_by_the_shared_quality_window(self) -> None:
        window = reconstruction_window_spec(fps=25.0, frame_count=1_000, reconstruction_frame_count=12)

        self.assertEqual(window["version"], RECONSTRUCTION_WINDOW_VERSION)
        self.assertEqual(window["window_frame_count"], 300)
        self.assertEqual(len(window["quality_frame_indices"]), 36)
        self.assertEqual(len(window["reconstruction_frame_indices"]), 12)
        self.assertTrue(set(window["reconstruction_frame_indices"]).issubset(window["quality_frame_indices"]))

    def test_reconstruction_rejects_missing_or_mismatched_quality_window_evidence(self) -> None:
        window = reconstruction_window_spec(fps=25.0, frame_count=1_000, reconstruction_frame_count=12)
        indexes = list(window["reconstruction_frame_indices"])

        with self.assertRaises(VideoServiceError) as missing:
            _require_quality_evidence_for_window({"state": "relative_map_only"}, window=window, indexes=indexes)
        self.assertEqual(missing.exception.code, "RECONSTRUCTION_QUALITY_EVIDENCE_MISSING")

        with self.assertRaises(VideoServiceError) as mismatch:
            _require_quality_evidence_for_window(
                {
                    "state": "relative_map_only",
                    "assessment_window": {
                        "version": RECONSTRUCTION_WINDOW_VERSION,
                        "window_start_frame": window["window_start_frame"],
                        "window_end_frame": window["window_end_frame"],
                        "quality_frame_indices": indexes[:-1],
                    },
                },
                window=window,
                indexes=indexes,
            )
        self.assertEqual(mismatch.exception.code, "RECONSTRUCTION_QUALITY_EVIDENCE_MISMATCH")

    def test_quality_evidence_accepts_a_valid_window_that_starts_at_frame_zero(self) -> None:
        window = reconstruction_window_spec(fps=25.0, frame_count=132, reconstruction_frame_count=36)
        self.assertEqual(window["window_start_frame"], 0)
        indexes = list(window["reconstruction_frame_indices"])

        _require_quality_evidence_for_window(
            {
                "state": "relative_map_only",
                "assessment_window": {
                    "version": RECONSTRUCTION_WINDOW_VERSION,
                    "window_start_frame": window["window_start_frame"],
                    "window_end_frame": window["window_end_frame"],
                    "quality_frame_indices": list(window["quality_frame_indices"]),
                },
            },
            window=window,
            indexes=indexes,
        )

    def test_good_uncalibrated_video_is_limited_to_relative_map(self) -> None:
        result = quality_from_metrics(
            checked_frames=18,
            valid_frames=18,
            sharpness_mean=104.0,
            specular_ratio=0.08,
            stable_pair_ratio=0.78,
            geometric_inlier_ratio=0.81,
            median_motion_px=8.6,
            calibrated_camera=False,
        )

        self.assertEqual(result["state"], "relative_map_only")
        self.assertFalse(result["calibrated_camera"])
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["notice"], QUALITY_NOTICE)

    def test_blurry_or_unstable_video_fails_closed(self) -> None:
        result = quality_from_metrics(
            checked_frames=18,
            valid_frames=7,
            sharpness_mean=12.0,
            specular_ratio=0.42,
            stable_pair_ratio=0.12,
            geometric_inlier_ratio=0.21,
            median_motion_px=0.1,
        )

        self.assertEqual(result["state"], "not_reconstructable")
        self.assertGreaterEqual(len(result["reasons"]), 4)
        self.assertIn("不建议重建", result["message"])

    def test_calibrated_high_quality_video_can_generate_a_relative_map_only(self) -> None:
        result = quality_from_metrics(
            checked_frames=18,
            valid_frames=18,
            sharpness_mean=115.0,
            specular_ratio=0.06,
            stable_pair_ratio=0.86,
            geometric_inlier_ratio=0.83,
            median_motion_px=12.0,
            calibrated_camera=True,
        )

        self.assertEqual(result["state"], "relative_map_candidate")
        self.assertTrue(result["calibrated_camera"])
        self.assertIn("相对空间地图", result["message"])
        self.assertIn("不会生成患者网格", result["message"])

    def test_keyframe_quality_explains_blur_and_reflection_without_diagnosis(self) -> None:
        result = keyframe_quality_from_metrics(sharpness=18.0, specular_ratio=0.38)

        self.assertEqual(result["state"], "not_usable")
        self.assertIn("清晰度偏低", result["reasons"])
        self.assertIn("强反光偏高", result["reasons"])

    def test_non_rigid_or_occluded_matches_fail_closed_even_when_motion_exists(self) -> None:
        result = quality_from_metrics(
            checked_frames=18,
            valid_frames=18,
            sharpness_mean=110.0,
            specular_ratio=0.08,
            stable_pair_ratio=0.72,
            geometric_inlier_ratio=0.71,
            median_motion_px=9.2,
            calibrated_camera=True,
            nonrigid_or_occluded_pair_ratio=0.62,
        )

        self.assertEqual(result["state"], "not_reconstructable")
        self.assertEqual(result["nonrigid_or_occluded_pair_ratio"], 0.62)
        self.assertLess(result["score"], 78)

    def test_small_valid_view_fails_closed_before_relative_map_candidate(self) -> None:
        result = quality_from_metrics(
            checked_frames=18,
            valid_frames=18,
            sharpness_mean=110.0,
            specular_ratio=0.07,
            stable_pair_ratio=0.82,
            geometric_inlier_ratio=0.81,
            median_motion_px=8.0,
            calibrated_camera=True,
            valid_view_ratio=0.31,
        )

        self.assertEqual(result["state"], "not_reconstructable")
        self.assertIn("有效内镜视野过小", "；".join(result["reasons"]))


if __name__ == "__main__":
    unittest.main()
