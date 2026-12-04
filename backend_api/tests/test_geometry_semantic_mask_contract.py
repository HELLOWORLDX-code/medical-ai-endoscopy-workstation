from __future__ import annotations

import unittest

import numpy as np

from backend_api.geometry_semantic_mask import obstruction_mask_from_findings


class GeometrySemanticMaskContractTests(unittest.TestCase):
    def test_masks_only_residue_obstruction_boxes(self) -> None:
        findings = [
            {
                "type": "quality_or_obstruction",
                "class_name": "residue",
                "box": {"x": 0.5, "y": 0.5, "w": 0.2, "h": 0.2},
                "evidence_models": ["current_best", "v15_residue_specialist"],
            },
            {
                "type": "lesion_review",
                "class_name": "polyp",
                "box": {"x": 0.2, "y": 0.2, "w": 0.3, "h": 0.3},
            },
        ]

        mask, report = obstruction_mask_from_findings((100, 120, 3), findings, np, padding_ratio=0.0)

        self.assertEqual(report["state"], "obstruction_mask_applied")
        self.assertEqual(report["excluded_box_count"], 1)
        self.assertEqual(int(mask[50, 60]), 0)
        self.assertEqual(int(mask[20, 24]), 255)
        self.assertIn("不会被直接塑造成三维表面", str(report["notice"]))

    def test_keeps_large_detection_box_for_review_without_erasing_tissue(self) -> None:
        findings = [
            {
                "type": "quality_or_obstruction",
                "class_name": "residue",
                "box": {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5},
                "evidence_models": ["current_best", "v15_residue_specialist"],
            }
        ]

        mask, report = obstruction_mask_from_findings((100, 120, 3), findings, np)

        self.assertEqual(report["state"], "large_obstruction_box_review_only")
        self.assertEqual(report["excluded_box_count"], 0)
        self.assertEqual(report["review_only_large_box_count"], 1)
        self.assertTrue(np.all(mask == 255))

    def test_rejects_invalid_boxes_and_keeps_full_valid_mask(self) -> None:
        findings = [
            {
                "type": "quality_or_obstruction",
                "class_name": "residue",
                "box": {"x": 1.2, "y": 0.5, "w": 0.2, "h": 0.2},
            }
        ]

        mask, report = obstruction_mask_from_findings((40, 60, 3), findings, np)

        self.assertEqual(report["state"], "no_obstruction_box_detected")
        self.assertTrue(np.all(mask == 255))


if __name__ == "__main__":
    unittest.main()
