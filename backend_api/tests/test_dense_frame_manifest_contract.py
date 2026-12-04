from __future__ import annotations

from hashlib import sha256
import unittest

import numpy as np

from backend_api.dense_frame_manifest import DenseFrameManifestError, build_preprocessed_frame_manifest


VIDEO_HASH = "a" * 64
CALIBRATION = {
    "state": "matched_validated",
    "profile_id": "calibration_fixture",
    "profile_sha256": "b" * 64,
}


def source_frames() -> list[dict[str, object]]:
    return [
        {
            "source_frame_index": index,
            "source_timestamp_ms": index * 40,
            "rgb": np.full((160, 240, 3), index, dtype=np.uint8),
        }
        for index in range(24)
    ]


class DenseFrameManifestContractTests(unittest.TestCase):
    def test_manifest_hashes_exact_calibrated_rgb_frames(self) -> None:
        frames = source_frames()
        manifest = build_preprocessed_frame_manifest(
            frames,
            source_video_sha256=VIDEO_HASH,
            window_start_ms=0,
            window_end_ms=1000,
            calibration=CALIBRATION,
        )
        self.assertEqual(manifest["preprocessing"]["color_order"], "rgb")
        self.assertEqual(manifest["preprocessing"]["calibration_profile_id"], "calibration_fixture")
        self.assertEqual(manifest["frames"][5]["frame_sha256"], sha256(frames[5]["rgb"].tobytes()).hexdigest())

    def test_unvalidated_calibration_cannot_create_a_manifest(self) -> None:
        with self.assertRaises(DenseFrameManifestError) as raised:
            build_preprocessed_frame_manifest(
                source_frames(),
                source_video_sha256=VIDEO_HASH,
                window_start_ms=0,
                window_end_ms=1000,
                calibration={"state": "uncalibrated"},
            )
        self.assertEqual(raised.exception.code, "DENSE_MANIFEST_CALIBRATION_REQUIRED")

    def test_out_of_order_or_window_escape_cannot_create_a_manifest(self) -> None:
        frames = source_frames()
        frames[5]["source_timestamp_ms"] = 10
        with self.assertRaises(DenseFrameManifestError) as raised:
            build_preprocessed_frame_manifest(
                frames,
                source_video_sha256=VIDEO_HASH,
                window_start_ms=0,
                window_end_ms=1000,
                calibration=CALIBRATION,
            )
        self.assertEqual(raised.exception.code, "DENSE_MANIFEST_SEQUENCE_INVALID")

    def test_small_or_non_rgb_frame_cannot_create_a_manifest(self) -> None:
        frames = source_frames()
        frames[2]["rgb"] = np.zeros((120, 120, 3), dtype=np.uint8)
        with self.assertRaises(DenseFrameManifestError) as raised:
            build_preprocessed_frame_manifest(
                frames,
                source_video_sha256=VIDEO_HASH,
                window_start_ms=0,
                window_end_ms=1000,
                calibration=CALIBRATION,
            )
        self.assertEqual(raised.exception.code, "DENSE_MANIFEST_FRAME_INVALID")


if __name__ == "__main__":
    unittest.main()
