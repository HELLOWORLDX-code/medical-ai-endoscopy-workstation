from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from core.safety_guard import _rotate_log_if_needed


class LogRotationTests(unittest.TestCase):
    def test_log_is_rotated_at_size_limit_and_only_one_archive_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "app.log"
            archive = Path(temporary) / "app.log.1"
            archive.write_text("old", encoding="utf-8")
            path.write_text("123456", encoding="utf-8")

            _rotate_log_if_needed(path, max_bytes=6)

            self.assertFalse(path.exists())
            self.assertEqual(archive.read_text(encoding="utf-8"), "123456")


if __name__ == "__main__":
    unittest.main()
