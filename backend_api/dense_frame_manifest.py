"""Evidence-preserving frame manifests for a future dense reconstruction runtime.

This module deliberately does not infer depth or create a mesh.  It describes
the exact RGB frames a verified depth/pose runtime may process after the video
reader has applied the matched calibration.  The manifest is later signed into
a case-level dense-fusion authorization.
"""

from __future__ import annotations

from hashlib import sha256
from typing import Any, Mapping, Sequence


class DenseFrameManifestError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def build_preprocessed_frame_manifest(
    frames: Sequence[Mapping[str, Any]],
    *,
    source_video_sha256: str,
    window_start_ms: int,
    window_end_ms: int,
    calibration: Mapping[str, Any],
) -> dict[str, Any]:
    """Hash an ordered, calibrated RGB window before any model runs.

    ``frames`` must be produced by the local video reader, not by UI uploads.
    Each record contains ``rgb`` (uint8 HxWx3), the original frame index, and
    its source timestamp.  This pure function makes the evidence contract
    testable without loading a video decoder or a depth model.
    """
    try:
        import numpy as np
    except Exception as exc:
        raise DenseFrameManifestError("DENSE_MANIFEST_RUNTIME_NOT_READY", "本机缺少生成视频帧清单所需的数值组件。") from exc
    video_hash = _sha256(source_video_sha256, "DENSE_MANIFEST_VIDEO_HASH_INVALID")
    if not isinstance(window_start_ms, int) or not isinstance(window_end_ms, int) or window_start_ms < 0 or window_end_ms <= window_start_ms:
        raise DenseFrameManifestError("DENSE_MANIFEST_WINDOW_INVALID", "稠密融合视频窗口无效。")
    if calibration.get("state") != "matched_validated":
        raise DenseFrameManifestError("DENSE_MANIFEST_CALIBRATION_REQUIRED", "稠密融合帧清单必须来自已匹配且验证过的设备标定。")
    profile_id = str(calibration.get("profile_id") or "").strip()
    profile_hash = _sha256(calibration.get("profile_sha256"), "DENSE_MANIFEST_CALIBRATION_INVALID")
    if not profile_id:
        raise DenseFrameManifestError("DENSE_MANIFEST_CALIBRATION_INVALID", "稠密融合帧清单缺少设备标定档案标识。")
    if not 24 <= len(frames) <= 72:
        raise DenseFrameManifestError("DENSE_MANIFEST_FRAME_COUNT_INVALID", "稠密融合帧清单必须包含 24 至 72 帧连续画面。")

    records: list[dict[str, Any]] = []
    previous_index = -1
    previous_timestamp = -1
    for position, frame in enumerate(frames, start=1):
        index = frame.get("source_frame_index")
        timestamp = frame.get("source_timestamp_ms")
        rgb = np.asarray(frame.get("rgb"))
        if not isinstance(index, int) or not isinstance(timestamp, int):
            raise DenseFrameManifestError("DENSE_MANIFEST_FRAME_INVALID", f"第 {position} 帧缺少原始帧号或时间戳。")
        if index <= previous_index or timestamp <= previous_timestamp or not window_start_ms <= timestamp <= window_end_ms:
            raise DenseFrameManifestError("DENSE_MANIFEST_SEQUENCE_INVALID", "稠密融合帧必须在同一已批准窗口内连续递增，不能重复或倒序。")
        if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8 or rgb.shape[0] < 160 or rgb.shape[1] < 160:
            raise DenseFrameManifestError("DENSE_MANIFEST_FRAME_INVALID", f"第 {position} 帧不是可用于模型输入的 uint8 RGB 画面。")
        records.append({
            "source_frame_index": index,
            "source_timestamp_ms": timestamp,
            "frame_sha256": sha256(rgb.tobytes()).hexdigest(),
            "width": int(rgb.shape[1]),
            "height": int(rgb.shape[0]),
        })
        previous_index = index
        previous_timestamp = timestamp
    return {
        "source_video_sha256": video_hash,
        "frames": records,
        "preprocessing": {
            "color_order": "rgb",
            "undistorted": True,
            "calibration_profile_id": profile_id,
            "calibration_profile_sha256": profile_hash,
        },
        "notice": "该清单只记录经标定预处理后的连续视频帧证据；不包含深度、网格、病灶尺寸或诊断结论。",
    }


def _sha256(value: Any, code: str) -> str:
    text = str(value or "").lower()
    if len(text) != 64 or any(character not in "0123456789abcdef" for character in text):
        raise DenseFrameManifestError(code, "稠密融合帧清单缺少有效 SHA-256 证据。")
    return text
