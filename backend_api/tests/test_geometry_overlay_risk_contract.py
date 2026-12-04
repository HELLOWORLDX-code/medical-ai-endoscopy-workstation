from __future__ import annotations

import unittest

import cv2
import numpy as np

from backend_api.geometry_overlay_risk import persistent_corner_overlay_masks


class GeometryOverlayRiskContractTests(unittest.TestCase):
    def test_excludes_only_persistent_bright_corner_components(self) -> None:
        frames = [np.full((80, 120, 3), (60, 80, 120), dtype=np.uint8) for _ in range(5)]
        for frame in frames:
            frame[5:10, 6:12] = (245, 245, 245)
        # A bright central feature is deliberately out of scope for this
        # conservative corner-only heuristic.
        for frame in frames:
            frame[38:43, 55:61] = (245, 245, 245)

        masks, report = persistent_corner_overlay_masks(frames, cv2, np)

        self.assertEqual(report["state"], "persistent_corner_overlay_risk_mask_applied")
        self.assertEqual(len(masks), 5)
        self.assertEqual(int(masks[0][7, 8]), 0)
        self.assertEqual(int(masks[0][40, 58]), 255)
        self.assertIn("not text recognition", str(report["notice"]))

    def test_does_not_mask_a_moving_corner_feature(self) -> None:
        frames = [np.full((80, 120, 3), (60, 80, 120), dtype=np.uint8) for _ in range(5)]
        for index, frame in enumerate(frames):
            frame[5 + index * 7:9 + index * 7, 5:10] = (245, 245, 245)

        masks, report = persistent_corner_overlay_masks(frames, cv2, np)

        self.assertEqual(report["state"], "no_persistent_corner_overlay_risk")
        self.assertTrue(np.all(masks[0] == 255))

    def test_requires_multiple_frames_before_applying_a_temporal_mask(self) -> None:
        frame = np.full((80, 120, 3), (60, 80, 120), dtype=np.uint8)
        frame[5:10, 6:12] = (245, 245, 245)

        masks, report = persistent_corner_overlay_masks([frame, frame.copy()], cv2, np)

        self.assertEqual(report["state"], "not_assessable")
        self.assertTrue(np.all(masks[0] == 255))


if __name__ == "__main__":
    unittest.main()
