from __future__ import annotations

import os
from pathlib import Path
import unittest

from pydantic import ValidationError

from backend_api.media_grants import LocalFileGrantStore, _file_fingerprint
from backend_api.schemas import MediaGrantRequest


def test_fingerprint_detects_middle_only_mutation_with_same_size_and_timestamp(tmp_path: Path) -> None:
    media = tmp_path / "exam.mp4"
    media.write_bytes(b"A" * (3 * 1024 * 1024))
    original_stat = media.stat()
    original = _file_fingerprint(media)

    with media.open("r+b") as stream:
        stream.seek(1024 * 1024 + 128)
        stream.write(b"changed-middle")
    os.utime(media, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))

    assert media.stat().st_size == original_stat.st_size
    assert media.stat().st_mtime_ns == original_stat.st_mtime_ns
    assert _file_fingerprint(media) != original


class MediaGrantPathContractTests(unittest.TestCase):
    def test_windows_verbatim_drive_path_is_normalized_for_archived_case_media(self) -> None:
        request = MediaGrantRequest(
            source_path=r"\\?\C:\Users\doctor\AppData\Roaming\workstation\case-media\exam.jpg"
        )

        self.assertEqual(
            request.source_path,
            r"C:\Users\doctor\AppData\Roaming\workstation\case-media\exam.jpg",
        )

    def test_network_paths_remain_rejected(self) -> None:
        for source_path in (
            r"\\server\share\exam.jpg",
            r"\\?\UNC\server\share\exam.jpg",
        ):
            with self.subTest(source_path=source_path):
                with self.assertRaises(ValidationError):
                    MediaGrantRequest(source_path=source_path)

    def test_task_lease_renews_a_verified_local_grant_without_changing_its_binding(self) -> None:
        with self.subTest("a selected image keeps its verified fingerprint during a long local task"):
            from tempfile import TemporaryDirectory

            with TemporaryDirectory() as temporary:
                selected = Path(temporary) / "selected.jpg"
                selected.write_bytes(b"\xff\xd8\xff" + b"verified-image-content")
                store = LocalFileGrantStore(lifetime_seconds=1)
                original = store.grant(str(selected))
                renewed = store.lease_for_task(original.grant_id, minimum_lifetime_seconds=30 * 60)

                self.assertEqual(renewed.grant_id, original.grant_id)
                self.assertEqual(renewed.fingerprint, original.fingerprint)
                self.assertGreater(renewed.expires_at, original.expires_at)
                self.assertEqual(store.resolve_grant(original.grant_id).path, selected.resolve())
