from __future__ import annotations

import unittest

import cv2
import numpy as np

from backend_api.geometry_preprocess import endoscopy_geometry_feature_mask, endoscopy_view_mask


class GeometryPreprocessContractTests(unittest.TestCase):
    def test_central_endoscopy_view_masks_black_border_without_generating_content(self) -> None:
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        cv2.circle(frame, (80, 60), 48, (70, 110, 160), thickness=-1)

        mask, report = endoscopy_view_mask(frame, cv2, np)

        self.assertEqual(report["state"], "central_view_mask_applied")
        self.assertLess(float(report["view_coverage_ratio"]), 0.8)
        self.assertEqual(int(mask[60, 80]), 255)
        self.assertEqual(int(mask[4, 4]), 0)

    def test_dark_frame_is_not_artificially_cropped_or_filled(self) -> None:
        frame = np.zeros((96, 128, 3), dtype=np.uint8)

        mask, report = endoscopy_view_mask(frame, cv2, np)

        self.assertEqual(report["state"], "border_not_reliably_detected")
        self.assertTrue(np.all(mask == 255))
        self.assertNotIn("depth", report)
        self.assertNotIn("mesh", report)

    def test_geometry_feature_mask_excludes_only_obvious_specular_pixels(self) -> None:
        frame = np.zeros((160, 160, 3), dtype=np.uint8)
        cv2.circle(frame, (80, 80), 62, (75, 110, 155), thickness=-1)
        cv2.circle(frame, (80, 80), 4, (255, 255, 255), thickness=-1)

        mask, report = endoscopy_geometry_feature_mask(frame, cv2, np)

        self.assertEqual(report["state"], "view_and_specular_feature_mask_applied")
        self.assertEqual(int(mask[80, 80]), 0)
        self.assertEqual(int(mask[80, 45]), 255)
        self.assertGreater(float(report["specular_pixel_ratio"]), 0.0)
        self.assertIn("不分割或补全组织", str(report["notice"]))


if __name__ == "__main__":
    unittest.main()
