from __future__ import annotations

import unittest

import cv2
import numpy as np

from backend_api.reconstruction_service import _screen_geometry_frames


class ReconstructionSemanticScreenContractTests(unittest.TestCase):
    def test_screens_every_geometry_frame_and_never_masks_polyp_box(self) -> None:
        frame = np.full((96, 128, 3), 120, dtype=np.uint8)
        view_mask = np.full((96, 128), 255, dtype=np.uint8)
        frames = [(index, frame.copy(), view_mask.copy()) for index in range(14)]
        for _frame_index, candidate_frame, _candidate_view_mask in frames:
            candidate_frame[5:10, 6:12] = (245, 245, 245)

        def fake_screen(_frame: np.ndarray) -> dict[str, object]:
            return {
                "state": "completed",
                "obstruction_candidates": [
                    {
                        "type": "quality_or_obstruction",
                        "class_name": "residue",
                        "box": {"x": 0.5, "y": 0.5, "w": 0.2, "h": 0.2},
                    }
                ],
                "lesion_candidates": [
                    {
                        "type": "lesion_review",
                        "class_name": "polyp",
                        "box": {"x": 0.15, "y": 0.15, "w": 0.2, "h": 0.2},
                    }
                ],
            }

        retained, report = _screen_geometry_frames(
            frames,
            cv2=cv2,
            np=np,
            semantic_screen=fake_screen,
            progress=None,
            should_cancel=None,
        )

        self.assertEqual(report["state"], "completed")
        self.assertEqual(report["screened_frame_count"], 14)
        self.assertEqual(len(retained), 14)
        self.assertEqual(report["frame_reports"][0]["minimum_valid_pixel_ratio"], 0.18)
        self.assertEqual(int(retained[0][2][48, 64]), 0)
        self.assertEqual(int(retained[0][2][14, 19]), 255)
        self.assertEqual(int(retained[0][2][7, 8]), 0)
        self.assertEqual(report["frame_reports"][0]["lesion_candidate_count"], 1)
        self.assertIn("corner_overlay_risk", report)
        self.assertIn("不会被直接塑造成三维表面", str(report["notice"]))

    def test_keeps_screening_after_early_frames_are_rejected(self) -> None:
        frame = np.full((96, 128, 3), 120, dtype=np.uint8)
        view_mask = np.full((96, 128), 255, dtype=np.uint8)
        frames = [(index, frame.copy(), view_mask.copy()) for index in range(24)]
        calls = 0

        def fake_screen(_frame: np.ndarray) -> dict[str, object]:
            nonlocal calls
            calls += 1
            if calls <= 5:
                return {
                    "state": "completed",
                    "obstruction_candidates": [
                        {
                            "type": "quality_or_obstruction",
                            "class_name": "residue",
                            "box": {"x": 0.5, "y": 0.5, "w": 1.0, "h": 1.0},
                        }
                    ],
                    "lesion_candidates": [],
                }
            return {
                "state": "completed",
                "obstruction_candidates": [],
                "lesion_candidates": [],
            }

        retained, report = _screen_geometry_frames(
            frames,
            cv2=cv2,
            np=np,
            semantic_screen=fake_screen,
            progress=None,
            should_cancel=None,
        )

        self.assertEqual(report["state"], "completed")
        self.assertEqual(report["screened_frame_count"], 24)
        self.assertEqual(len(retained), 19)
        self.assertGreaterEqual(len(retained), 8)

    def test_rejects_a_fully_obstructed_frame(self) -> None:
        frame = np.full((96, 128, 3), 120, dtype=np.uint8)
        view_mask = np.full((96, 128), 255, dtype=np.uint8)

        retained, report = _screen_geometry_frames(
            [(0, frame, view_mask)],
            cv2=cv2,
            np=np,
            semantic_screen=lambda _frame: {
                "state": "completed",
                "obstruction_candidates": [
                    {
                        "type": "quality_or_obstruction",
                        "class_name": "residue",
                        "box": {"x": 0.5, "y": 0.5, "w": 1.0, "h": 1.0},
                    }
                ],
                "lesion_candidates": [],
            },
            progress=None,
            should_cancel=None,
        )

        self.assertEqual(retained, [])
        self.assertFalse(report["frame_reports"][0]["accepted"])

    def test_fails_closed_when_explicit_screen_is_not_auditable(self) -> None:
        frame = np.full((96, 128, 3), 120, dtype=np.uint8)
        view_mask = np.full((96, 128), 255, dtype=np.uint8)
        with self.assertRaisesRegex(Exception, "遮挡筛查"):
            _screen_geometry_frames(
                [(0, frame, view_mask)],
                cv2=cv2,
                np=np,
                semantic_screen=lambda _value: {"state": "unavailable"},
                progress=None,
                should_cancel=None,
            )


if __name__ == "__main__":
    unittest.main()
