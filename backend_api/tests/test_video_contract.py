"""Contract tests for local video metadata without loading OpenCV or AI."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import importlib

import numpy as np

from backend_api.video_service import VideoServiceError, inspect_video
from backend_api.video_analysis_service import _segments, analyze_video_progressively
from backend_api.media_grants import LocalFileGrantStore


video_service_module = importlib.import_module("backend_api.video_service")
video_analysis_module = importlib.import_module("backend_api.video_analysis_service")


class _Buffer:
    def tobytes(self) -> bytes:
        return b"bounded-jpeg-thumbnail"


class _Capture:
    def __init__(self, *, fps: float = 25.0) -> None:
        self.fps = fps
        self.released = False
        self.position = 0

    def isOpened(self) -> bool:
        return True

    def get(self, key: int) -> float:
        return {
            1: self.fps,
            2: 250,
            3: 1920,
            4: 1080,
            5: 0,
            6: self.position + 1,
        }[key]

    def set(self, _key: int, value: int) -> bool:
        self.position = value
        return True

    def read(self):
        return True, np.full((24, 32, 3), 120, dtype=np.uint8)

    def release(self) -> None:
        self.released = True


class _FakeCv2:
    CAP_PROP_FPS = 1
    CAP_PROP_FRAME_COUNT = 2
    CAP_PROP_FRAME_WIDTH = 3
    CAP_PROP_FRAME_HEIGHT = 4
    CAP_PROP_FOURCC = 5
    CAP_PROP_POS_FRAMES = 6
    INTER_AREA = 7
    IMWRITE_JPEG_QUALITY = 8
    CAP_FFMPEG = 9
    CAP_PROP_OPEN_TIMEOUT_MSEC = 10
    CAP_PROP_READ_TIMEOUT_MSEC = 11
    COLOR_BGR2GRAY = 12
    CV_64F = 13

    def __init__(self, *, fps: float = 25.0) -> None:
        self.capture = _Capture(fps=fps)

    def VideoCapture(self, _source: str, _backend: int, _parameters: list[int]) -> _Capture:
        return self.capture

    @staticmethod
    def resize(frame: object, _size: tuple[int, int], interpolation: int):
        assert frame is not None and interpolation == _FakeCv2.INTER_AREA
        return frame

    @staticmethod
    def imencode(_suffix: str, _frame: object, _options: list[int]):
        return True, _Buffer()

    @staticmethod
    def cvtColor(frame: np.ndarray, _mode: int) -> np.ndarray:
        return frame.mean(axis=2).astype(np.uint8)

    @staticmethod
    def Laplacian(frame: np.ndarray, _mode: int) -> np.ndarray:
        return np.zeros_like(frame, dtype=np.float64)


class VideoContractTests(unittest.TestCase):
    def test_video_segment_identity_remains_stable_when_partial_results_grow(self) -> None:
        finding = {
            "label": "疑似息肉区域",
            "confidence": 0.72,
            "risk_level": "high",
            "box": {"x": 0.2, "y": 0.2, "width": 0.3, "height": 0.3},
            "source_models": ["current_best"],
        }
        first = [{"timestamp_ms": 1000, "findings": [dict(finding)]}]
        extended = [
            *first,
            {"timestamp_ms": 1400, "findings": [dict(finding, confidence=0.78)]},
        ]

        initial_segment = _segments(first, 1500)[0]
        updated_segment = _segments(extended, 1500)[0]

        self.assertEqual(initial_segment["segment_id"], updated_segment["segment_id"])
        self.assertEqual(updated_segment["start_ms"], 1000)
        self.assertEqual(updated_segment["end_ms"], 1400)

    def test_same_frame_same_label_distinct_boxes_receive_distinct_segment_ids(self) -> None:
        frame = {
            "timestamp_ms": 1000,
            "findings": [
                {
                    "label": "疑似息肉区域",
                    "confidence": 0.72,
                    "risk_level": "high",
                    "box": {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.2},
                    "source_models": ["current_best"],
                },
                {
                    "label": "疑似息肉区域",
                    "confidence": 0.68,
                    "risk_level": "review",
                    "box": {"x": 0.65, "y": 0.6, "width": 0.2, "height": 0.2},
                    "source_models": ["polyp_specialist_v23"],
                },
            ],
        }
        segments = _segments([frame], 1500)
        self.assertEqual(len(segments), 2)
        self.assertEqual(len({segment["segment_id"] for segment in segments}), 2)

    def test_non_video_grant_uses_standard_sha256_for_case_binding(self) -> None:
        with TemporaryDirectory() as temporary:
            selected = Path(temporary) / "selected.jpg"
            content = b"\xff\xd8\xff" + b"verified-image-content"
            selected.write_bytes(content)
            grant = LocalFileGrantStore().grant(str(selected))
            self.assertEqual(grant.fingerprint, sha256(content).hexdigest())

    def test_media_grant_rejects_video_renamed_as_image(self) -> None:
        with TemporaryDirectory() as temporary:
            disguised = Path(temporary) / "renamed.jpg"
            disguised.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 32)
            with self.assertRaises(ValueError):
                LocalFileGrantStore().grant(str(disguised))

    def test_media_grant_rejects_file_replaced_after_selection(self) -> None:
        with TemporaryDirectory() as temporary:
            selected = Path(temporary) / "selected.jpg"
            selected.write_bytes(b"\xff\xd8\xff" + b"image" * 20)
            store = LocalFileGrantStore()
            grant = store.grant(str(selected))
            selected.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 32)
            with self.assertRaises(PermissionError):
                store.resolve_grant(grant.grant_id)

    def test_image_grant_full_hash_detects_middle_rewrite_with_preserved_metadata(self) -> None:
        with TemporaryDirectory() as temporary:
            selected = Path(temporary) / "selected.jpg"
            selected.write_bytes(b"\xff\xd8\xff" + b"A" * (2 * 1024 * 1024) + b"tail")
            store = LocalFileGrantStore()
            grant = store.grant(str(selected))
            original_stat = selected.stat()
            with selected.open("r+b") as stream:
                stream.seek(1024 * 1024)
                stream.write(b"B" * 4096)
            os.utime(selected, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
            with self.assertRaises(PermissionError):
                store.resolve_grant(grant.grant_id)

    def test_video_inspection_returns_real_timeline_contract_without_ai_claim(self) -> None:
        cv2 = _FakeCv2()
        quality = {
            "state": "relative_map_only", "score": 66.0, "checked_frames": 18, "valid_frames": 18,
            "sharpness_mean": 68.0, "specular_ratio": 0.0, "stable_pair_ratio": 0.65,
            "median_motion_px": 7.0, "calibrated_camera": False, "reasons": [],
            "message": "仅可生成相对空间地图。", "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
        }
        with patch.object(video_service_module.importlib, "import_module", side_effect=lambda name: cv2 if name == "cv2" else __import__(name)), patch.object(video_service_module, "assess_reconstruction_quality", return_value=quality):
            result = inspect_video(Path("C:/selected/exam.mp4"), sample_count=5)
        self.assertEqual(result["duration_ms"], 10_000)
        self.assertEqual(result["fps"], 25.0)
        self.assertEqual(result["frame_count"], 250)
        self.assertEqual(len(result["keyframes"]), 5)
        self.assertIn(result["keyframes"][0]["quality"]["state"], {"usable", "limited", "not_usable"})
        self.assertIn(result["reconstruction_quality"]["state"], {"relative_map_candidate", "relative_map_only", "not_reconstructable"})
        self.assertEqual(result["analysis_state"], "not_analyzed")
        self.assertIn("尚未调用图像 AI", result["notice"])
        self.assertFalse(any("path" in key.casefold() for key in result))
        self.assertTrue(cv2.capture.released)

    def test_invalid_video_metadata_fails_closed_and_releases_capture(self) -> None:
        cv2 = _FakeCv2(fps=0)
        with patch("backend_api.video_service.importlib.import_module", side_effect=lambda name: cv2 if name == "cv2" else __import__(name)):
            with self.assertRaises(VideoServiceError) as raised:
                inspect_video(Path("C:/selected/broken.mp4"))
        self.assertEqual(raised.exception.code, "VIDEO_METADATA_INVALID")
        self.assertTrue(cv2.capture.released)

    def test_progressive_video_uses_decoded_frame_position_and_cpu_fallback(self) -> None:
        class OffsetCapture(_Capture):
            def get(self, key: int) -> float:
                if key == _FakeCv2.CAP_PROP_POS_FRAMES:
                    # Some compressed sources land at the nearest keyframe. The
                    # analysis result must use the frame actually decoded.
                    return self.position + 2
                return super().get(key)

        cv2 = _FakeCv2(fps=1.0)
        cv2.capture = OffsetCapture(fps=1.0)
        cv2.Laplacian = staticmethod(lambda frame, _mode: np.indices(frame.shape).sum(axis=0).astype(np.float64))
        published: list[dict[str, object]] = []
        gpu_arguments: list[bool] = []

        def local_model(frame: np.ndarray, *, use_gpu: bool) -> dict[str, object]:
            self.assertIsNotNone(frame)
            gpu_arguments.append(use_gpu)
            return {"status": "NO_CLEAR_FINDING", "lesion_candidates": [], "obstruction_candidates": []}

        def import_runtime(name: str):
            if name == "cv2":
                return cv2
            if name == "numpy":
                return np
            return importlib.import_module(name)

        with patch.object(video_analysis_module.importlib, "import_module", side_effect=import_runtime), patch.object(
            video_analysis_module,
            "open_video_capture_with_timeout",
            return_value=cv2.capture,
        ), patch.object(video_analysis_module.legacy_bridge, "model_status", return_value={"cuda": {"available": False}}), patch.object(
            video_analysis_module.legacy_bridge,
            "analyze_geometry_frame",
            side_effect=local_model,
        ):
            result = analyze_video_progressively(
                Path("C:/selected/offset.mp4"),
                request_id="request-offset",
                exam_id="EXAM-OFFSET",
                video_session_id="video-offset",
                source_fingerprint="a" * 64,
                duration_ms=4_000,
                fps=1.0,
                frame_count=4,
                use_gpu=True,
                report_progress=lambda _progress, _message: None,
                cancelled=lambda: False,
                publish_partial=published.append,
            )

        self.assertEqual(result["analysis_state"], "completed")
        self.assertEqual(result["model_versions"][0]["device"], "cpu")
        self.assertTrue(gpu_arguments)
        self.assertEqual(gpu_arguments, [False] * len(gpu_arguments))
        self.assertEqual(result["frames"][0]["frame_index"], 1)
        self.assertEqual(published[0]["frame"]["frame_index"], 1)
        self.assertTrue(cv2.capture.released)


if __name__ == "__main__":
    unittest.main()
