from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from core.safety_guard import assess_image_quality


class QualityGateLayoutTests(unittest.TestCase):
    def test_quality_component_failure_is_fail_closed(self) -> None:
        with patch.dict(sys.modules, {"cv2": None}):
            result = assess_image_quality("unreadable-input.jpg")

        self.assertFalse(result["is_usable"])
        self.assertEqual(result["level"], "insufficient")
        self.assertEqual(result["input_kind"], "unknown")
        self.assertIn("质量评估组件不可用", result["severe_issues"])

    def test_tinted_portrait_report_layout_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "tinted_report.jpg"
            image = np.full((1200, 850, 3), (150, 165, 175), dtype=np.uint8)
            for row in range(80, 1120, 34):
                cv2.line(image, (55, row), (795, row), (45, 55, 65), 2)
                for column in range(70, 760, 45):
                    cv2.rectangle(
                        image,
                        (column, row - 15),
                        (column + 12, row - 5),
                        (35, 45, 55),
                        -1,
                    )
            for left in (70, 270, 470, 670):
                cv2.rectangle(image, (left, 260), (left + 150, 430), (40, 70, 155), -1)
            cv2.imwrite(str(path), image)

            result = assess_image_quality(path)

        self.assertFalse(result["is_usable"])
        self.assertEqual(result["level"], "insufficient")
        self.assertEqual(result["input_kind"], "report_document")
        self.assertIn("疑似报告单或非内镜白底图片", result["severe_issues"])

    def test_portrait_endoscopy_like_image_is_not_blocked_as_document(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "portrait_endoscopy.jpg"
            rng = np.random.default_rng(20260710)
            image = np.empty((900, 600, 3), dtype=np.uint8)
            image[:, :, 0] = rng.integers(20, 90, size=(900, 600), dtype=np.uint8)
            image[:, :, 1] = rng.integers(35, 115, size=(900, 600), dtype=np.uint8)
            image[:, :, 2] = rng.integers(120, 235, size=(900, 600), dtype=np.uint8)
            image = cv2.GaussianBlur(image, (7, 7), 0)
            cv2.circle(image, (300, 450), 170, (45, 75, 160), 60)
            cv2.imwrite(str(path), image)

            result = assess_image_quality(path)

        self.assertNotEqual(result["input_kind"], "report_document")
        self.assertNotIn("疑似报告单或非内镜白底图片", result["severe_issues"])


if __name__ == "__main__":
    unittest.main()
