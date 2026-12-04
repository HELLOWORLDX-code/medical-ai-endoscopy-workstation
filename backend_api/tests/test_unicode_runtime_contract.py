from __future__ import annotations

import unittest

from backend_api.video_service import MEDICAL_NOTICE, VIDEO_NOTICE


class UnicodeRuntimeContractTests(unittest.TestCase):
    def test_video_notice_is_exact_utf8_medical_notice(self) -> None:
        self.assertEqual(MEDICAL_NOTICE, "AI结果仅供医生复核参考，不作为独立诊断结论。")
        self.assertIn("尚未调用图像 AI", VIDEO_NOTICE)
        self.assertTrue(VIDEO_NOTICE.endswith(MEDICAL_NOTICE))
        self.assertNotIn("�", VIDEO_NOTICE)


if __name__ == "__main__":
    unittest.main()
