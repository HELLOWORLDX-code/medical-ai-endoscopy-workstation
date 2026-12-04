"""Local-only video metadata and keyframe extraction.

This module never calls the image AI runtime. It establishes the real video
timeline contract first, so a selected frame can be reviewed or analyzed only
through a later, explicit user action.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from hashlib import sha256
import importlib
import math
from pathlib import Path
from threading import RLock
import time
from typing import Any
from uuid import uuid4

from .reconstruction_quality import assess_reconstruction_quality, keyframe_quality_from_metrics


MEDICAL_NOTICE = "AI结果仅供医生复核参考，不作为独立诊断结论。"
VIDEO_NOTICE = f"视频元数据和关键帧仅用于本地阅片；尚未调用图像 AI。{MEDICAL_NOTICE}"


class VideoServiceError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def open_video_capture_with_timeout(source: Path, cv2: Any) -> Any:
    """Open an authorized video through the same bounded FFMPEG path everywhere."""

    required_timeout_constants = (
        "CAP_FFMPEG",
        "CAP_PROP_OPEN_TIMEOUT_MSEC",
        "CAP_PROP_READ_TIMEOUT_MSEC",
    )
    if any(not hasattr(cv2, name) for name in required_timeout_constants):
        raise VideoServiceError(
            "VIDEO_RUNTIME_NOT_READY",
            "本地视频组件不支持安全读取超时，已阻止打开视频。",
            retryable=True,
        )
    try:
        capture = cv2.VideoCapture(
            str(source),
            cv2.CAP_FFMPEG,
            [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
                4000,
                cv2.CAP_PROP_READ_TIMEOUT_MSEC,
                4000,
            ],
        )
    except Exception as exc:
        raise VideoServiceError(
            "VIDEO_RUNTIME_NOT_READY",
            "无法启用带超时保护的本地视频读取器。",
            retryable=True,
        ) from exc
    if not capture.isOpened():
        capture.release()
        raise VideoServiceError("VIDEO_OPEN_FAILED", "无法读取所选视频，请确认文件未损坏且编码受支持。")
    return capture


@dataclass(frozen=True)
class VideoKeyframeEvidence:
    keyframe_id: str
    frame_index: int
    timestamp_ms: int
    thumbnail_sha256: str


@dataclass(frozen=True)
class VideoReviewSession:
    session_id: str
    source_grant_id: str
    source_fingerprint: str
    expires_at: float
    duration_ms: int
    fps: float
    frame_count: int
    keyframes: dict[str, VideoKeyframeEvidence]
    reconstruction_quality: dict[str, Any]
    calibration: dict[str, Any]


class VideoSessionStore:
    """Bounded in-memory proof that a keyframe came from one authorized video."""

    def __init__(self, *, ttl_seconds: int = 15 * 60, max_sessions: int = 64) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_sessions = max_sessions
        self._sessions: dict[str, VideoReviewSession] = {}
        self._lock = RLock()

    def register(self, inspection: dict[str, Any], *, source_grant_id: str, source_fingerprint: str) -> None:
        session_id = str(inspection.get("video_session_id") or "")
        fingerprint = str(source_fingerprint or "").lower()
        if not session_id or len(fingerprint) != 64:
            raise VideoServiceError("VIDEO_SESSION_INVALID", "视频复核会话缺少可信来源信息，请重新导入视频。")
        keyframes: dict[str, VideoKeyframeEvidence] = {}
        for raw in inspection.get("keyframes") or []:
            keyframe_id = str(raw.get("keyframe_id") or "")
            thumbnail = str(raw.get("thumbnail_jpeg_base64") or "")
            try:
                thumbnail_bytes = base64.b64decode(thumbnail, validate=True)
            except (ValueError, TypeError) as exc:
                raise VideoServiceError("VIDEO_SESSION_INVALID", "视频关键帧证据无效，请重新导入视频。") from exc
            if not keyframe_id or not thumbnail_bytes:
                raise VideoServiceError("VIDEO_SESSION_INVALID", "视频关键帧证据不完整，请重新导入视频。")
            keyframes[keyframe_id] = VideoKeyframeEvidence(
                keyframe_id=keyframe_id,
                frame_index=int(raw.get("frame_index") or 0),
                timestamp_ms=int(raw.get("timestamp_ms") or 0),
                thumbnail_sha256=sha256(thumbnail_bytes).hexdigest(),
            )
        if not keyframes:
            raise VideoServiceError("VIDEO_SESSION_INVALID", "视频没有可供复核的关键帧。")
        reconstruction_quality = inspection.get("reconstruction_quality")
        if not isinstance(reconstruction_quality, dict) or reconstruction_quality.get("state") not in {
            "relative_map_candidate", "relative_map_only", "not_reconstructable"
        }:
            raise VideoServiceError("VIDEO_SESSION_INVALID", "视频缺少可验证的本地重建质量结论，请重新导入视频。")
        calibration = inspection.get("calibration")
        if not isinstance(calibration, dict) or calibration.get("state") not in {
            "uncalibrated", "resolution_mismatch", "profile_not_validated", "matched_validated"
        }:
            raise VideoServiceError("VIDEO_SESSION_INVALID", "视频缺少可验证的设备标定状态，请重新导入视频。")
        now = time.monotonic()
        session = VideoReviewSession(
            session_id=session_id,
            source_grant_id=source_grant_id,
            source_fingerprint=fingerprint,
            expires_at=now + self._ttl_seconds,
            duration_ms=int(inspection.get("duration_ms") or 0),
            fps=float(inspection.get("fps") or 0),
            frame_count=int(inspection.get("frame_count") or 0),
            keyframes=keyframes,
            reconstruction_quality=reconstruction_quality,
            calibration=calibration,
        )
        with self._lock:
            self._prune(now)
            self._sessions[session_id] = session
            while len(self._sessions) > self._max_sessions:
                oldest = min(self._sessions.values(), key=lambda item: item.expires_at)
                self._sessions.pop(oldest.session_id, None)

    def resolve(self, session_id: str, keyframe_id: str) -> tuple[VideoReviewSession, VideoKeyframeEvidence]:
        session = self.resolve_session(session_id)
        keyframe = session.keyframes.get(str(keyframe_id or ""))
        if keyframe is None:
            raise VideoServiceError("VIDEO_KEYFRAME_NOT_FOUND", "所选关键帧不属于当前视频，请重新选择。")
        return session, keyframe

    def resolve_session(self, session_id: str) -> VideoReviewSession:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            session = self._sessions.get(str(session_id or ""))
            if session is None:
                raise VideoServiceError("VIDEO_SESSION_EXPIRED", "视频复核会话已过期，请重新导入视频。", retryable=True)
            return session

    def _prune(self, now: float) -> None:
        expired = [session_id for session_id, session in self._sessions.items() if session.expires_at <= now]
        for session_id in expired:
            self._sessions.pop(session_id, None)


def inspect_video(
    source: Path,
    sample_count: int = 8,
    *,
    calibration_store: Any | None = None,
    calibration_profile_id: str | None = None,
) -> dict[str, Any]:
    """Read trusted local video metadata and return bounded JPEG thumbnails."""

    try:
        cv2 = importlib.import_module("cv2")
        np = importlib.import_module("numpy")
    except Exception as exc:
        raise VideoServiceError(
            "VIDEO_RUNTIME_NOT_READY",
            "本地视频组件不可用，当前未修改或替代任何图像 AI 功能。",
            retryable=True,
        ) from exc

    capture = open_video_capture_with_timeout(source, cv2)
    try:
        raw_fps = float(capture.get(cv2.CAP_PROP_FPS))
        raw_frame_count = float(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        raw_width = float(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        raw_height = float(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if not all(math.isfinite(value) for value in (raw_fps, raw_frame_count, raw_width, raw_height)):
            raise VideoServiceError("VIDEO_METADATA_INVALID", "视频帧率、帧数或画面尺寸不是有限数值，已停止读取。")
        fps = raw_fps
        frame_count = int(raw_frame_count)
        width = int(raw_width)
        height = int(raw_height)
        if (
            not math.isfinite(fps)
            or fps <= 0
            or fps > 240
            or frame_count <= 0
            or width <= 0
            or height <= 0
            or width > 4096
            or height > 4096
            or width * height > 16_777_216
        ):
            raise VideoServiceError("VIDEO_METADATA_INVALID", "视频帧率、帧数或画面尺寸无效，已停止读取。")
        calibration = (
            calibration_store.match_video(calibration_profile_id, width=width, height=height)
            if calibration_store is not None
            else {
                "state": "uncalibrated",
                "profile": None,
                "message": "当前未配置设备标定档案：本次仅可生成非计量相对空间地图。",
                "notice": MEDICAL_NOTICE,
            }
        )
        duration_ms = int(round(frame_count / fps * 1000))
        if duration_ms <= 0 or duration_ms > 4 * 60 * 60 * 1000:
            raise VideoServiceError("VIDEO_DURATION_UNSUPPORTED", "仅支持时长不超过 4 小时的本地检查视频。")
        codec_value = int(capture.get(cv2.CAP_PROP_FOURCC))
        codec = "".join(
            chr(value) for index in range(4)
            if 32 <= (value := (codec_value >> (8 * index)) & 0xFF) <= 126
        ).strip()
        requested = max(3, min(12, int(sample_count)))
        frame_indexes = sorted({
            int(round((frame_count - 1) * index / max(1, requested - 1)))
            for index in range(requested)
        })
        keyframes: list[dict[str, Any]] = []
        deadline = time.monotonic() + 20
        for frame_index in frame_indexes:
            if time.monotonic() >= deadline:
                raise VideoServiceError("VIDEO_INSPECTION_TIMEOUT", "视频关键帧读取超时，已停止本次检查。", retryable=True)
            if not capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index):
                continue
            ok, frame = capture.read()
            if not ok or frame is None:
                continue
            raw_actual_position = float(capture.get(cv2.CAP_PROP_POS_FRAMES))
            if not math.isfinite(raw_actual_position) or raw_actual_position <= 0:
                continue
            actual_frame_index = max(0, min(frame_count - 1, int(round(raw_actual_position)) - 1))
            thumb_width = min(240, width)
            thumb_height = max(1, int(round(height * thumb_width / width)))
            thumbnail = cv2.resize(frame, (thumb_width, thumb_height), interpolation=cv2.INTER_AREA)
            encoded, buffer = cv2.imencode(".jpg", thumbnail, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
            if not encoded:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            maximum = frame.max(axis=2)
            minimum = frame.min(axis=2)
            reflection_ratio = float(np.mean((maximum >= 235) & ((maximum - minimum) <= 60)))
            keyframes.append({
                "keyframe_id": f"keyframe_{uuid4().hex}",
                "frame_index": actual_frame_index,
                "timestamp_ms": int(round(actual_frame_index / fps * 1000)),
                "thumbnail_jpeg_base64": base64.b64encode(buffer.tobytes()).decode("ascii"),
                "quality": keyframe_quality_from_metrics(sharpness=sharpness, specular_ratio=reflection_ratio),
            })
        if not keyframes:
            raise VideoServiceError("VIDEO_FRAME_EXTRACTION_FAILED", "视频已打开，但未能提取可用关键帧。", retryable=True)
        reconstruction_quality = assess_reconstruction_quality(
            capture,
            cv2,
            np,
            fps=fps,
            frame_count=frame_count,
            calibrated_camera=calibration.get("state") == "matched_validated",
        )
        return {
            "video_session_id": f"video_{uuid4().hex}",
            "file_name": source.name,
            "duration_ms": duration_ms,
            "fps": round(fps, 3),
            "frame_count": frame_count,
            "width": width,
            "height": height,
            "codec": codec or None,
            "keyframes": keyframes,
            "reconstruction_quality": reconstruction_quality,
            "calibration": calibration,
            "analysis_state": "not_analyzed",
            "notice": VIDEO_NOTICE,
        }
    except VideoServiceError:
        raise
    except Exception as exc:
        raise VideoServiceError("VIDEO_INSPECTION_FAILED", "视频读取发生异常，已安全停止本次检查。", retryable=True) from exc
    finally:
        capture.release()


def extract_relative_research_frame_manifest(
    source: Path,
    *,
    source_video_sha256: str,
    calibration: dict[str, Any],
    frame_count_requested: int = 24,
) -> dict[str, Any]:
    """Extract an auditable continuous RGB window from an authorized video.

    This function is intentionally separate from model inference.  It reads
    the original video selected through a local grant, optionally undistorts
    with a matched profile, and records the exact RGB bytes that an external
    relative-depth candidate is later allowed to process.
    """
    if not 24 <= frame_count_requested <= 72:
        raise VideoServiceError("RELATIVE_EVIDENCE_FRAME_COUNT_INVALID", "相对空间候选帧数必须在 24 至 72 之间。")
    try:
        cv2 = importlib.import_module("cv2")
        np = importlib.import_module("numpy")
    except Exception as exc:
        raise VideoServiceError("RELATIVE_EVIDENCE_RUNTIME_NOT_READY", "本机缺少生成相对空间帧证据所需的组件。", retryable=True) from exc
    required = ("CAP_FFMPEG", "CAP_PROP_OPEN_TIMEOUT_MSEC", "CAP_PROP_READ_TIMEOUT_MSEC")
    if any(not hasattr(cv2, name) for name in required):
        raise VideoServiceError("RELATIVE_EVIDENCE_RUNTIME_NOT_READY", "本地视频组件不支持安全读取超时，未生成帧证据。", retryable=True)
    try:
        capture = cv2.VideoCapture(str(source), cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 4000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 4000])
    except Exception as exc:
        raise VideoServiceError("RELATIVE_EVIDENCE_RUNTIME_NOT_READY", "无法启用安全视频读取器，未生成帧证据。", retryable=True) from exc
    if not capture.isOpened():
        capture.release()
        raise VideoServiceError("VIDEO_OPEN_FAILED", "无法读取当前检查视频，未生成相对空间帧证据。")
    try:
        fps = float(capture.get(cv2.CAP_PROP_FPS))
        available = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if not math.isfinite(fps) or fps <= 0 or available < frame_count_requested:
            raise VideoServiceError("RELATIVE_EVIDENCE_INPUT_INSUFFICIENT", "视频帧数或帧率不足，未生成相对空间帧证据。")
        window = min(available, max(int(round(fps * 6)), frame_count_requested))
        start = max(0, (available - window) // 2)
        indexes = sorted({start + int(round((window - 1) * position / max(1, frame_count_requested - 1))) for position in range(frame_count_requested)})
        if len(indexes) != frame_count_requested:
            raise VideoServiceError("RELATIVE_EVIDENCE_INPUT_INSUFFICIENT", "连续视频窗口不足以生成唯一候选帧证据。")
        matched = calibration.get("state") == "matched_validated"
        matrix = distortion = None
        profile = calibration.get("profile") if isinstance(calibration.get("profile"), dict) else calibration
        if matched:
            try:
                matrix = np.asarray(calibration.get("camera_matrix"), dtype=np.float64).reshape((3, 3))
                distortion = np.asarray(calibration.get("distortion_coefficients"), dtype=np.float64)
                if not np.isfinite(matrix).all() or not np.isfinite(distortion).all() or matrix[0, 0] <= 0 or matrix[1, 1] <= 0:
                    raise ValueError("invalid calibration")
            except Exception as exc:
                raise VideoServiceError("RELATIVE_EVIDENCE_CALIBRATION_INVALID", "已匹配标定档案无效，未生成帧证据。") from exc
        frames: list[dict[str, Any]] = []
        deadline = time.monotonic() + 30
        for index in indexes:
            if time.monotonic() >= deadline:
                raise VideoServiceError("RELATIVE_EVIDENCE_TIMEOUT", "提取候选视频帧证据超时，未生成结果。", retryable=True)
            if not capture.set(cv2.CAP_PROP_POS_FRAMES, index):
                raise VideoServiceError("RELATIVE_EVIDENCE_FRAME_READ_FAILED", "无法定位连续视频帧，未生成帧证据。", retryable=True)
            ok, frame = capture.read()
            if not ok or frame is None:
                raise VideoServiceError("RELATIVE_EVIDENCE_FRAME_READ_FAILED", "无法读取连续视频帧，未生成帧证据。", retryable=True)
            if matched:
                frame = cv2.undistort(frame, matrix, distortion)
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            raw_position = float(capture.get(cv2.CAP_PROP_POS_FRAMES))
            if not math.isfinite(raw_position) or raw_position <= 0:
                raise VideoServiceError("RELATIVE_EVIDENCE_FRAME_READ_FAILED", "视频帧位置无效，未生成帧证据。", retryable=True)
            actual = max(0, min(available - 1, int(round(raw_position)) - 1))
            frames.append({"source_frame_index": actual, "source_timestamp_ms": int(round(actual / fps * 1000)), "rgb": rgb})
        calibration_state = str(calibration.get("state") or "")
        preprocessing: dict[str, Any] = {"color_order": "rgb", "undistorted": matched, "calibration_state": calibration_state}
        if matched:
            preprocessing["calibration_profile_id"] = str(profile.get("profile_id") or "")
            preprocessing["calibration_profile_sha256"] = str(calibration.get("profile_sha256") or profile.get("profile_sha256") or "")
        from .dense_frame_manifest import build_preprocessed_frame_manifest

        # The dense helper is only used when the calibration is fully matched.
        if matched:
            manifest = build_preprocessed_frame_manifest(frames, source_video_sha256=source_video_sha256, window_start_ms=frames[0]["source_timestamp_ms"], window_end_ms=frames[-1]["source_timestamp_ms"], calibration={"state": "matched_validated", "profile_id": preprocessing["calibration_profile_id"], "profile_sha256": preprocessing["calibration_profile_sha256"]})
            manifest["preprocessing"]["calibration_state"] = "matched_validated"
            return manifest
        records = [{"source_frame_index": item["source_frame_index"], "source_timestamp_ms": item["source_timestamp_ms"], "frame_sha256": sha256(item["rgb"].tobytes()).hexdigest()} for item in frames]
        if len({record["frame_sha256"] for record in records}) != len(records):
            raise VideoServiceError("RELATIVE_EVIDENCE_SEQUENCE_STATIC", "连续视频帧重复度过高，未生成相对空间帧证据。")
        return {"source_video_sha256": source_video_sha256, "preprocessing": preprocessing, "frames": records}
    finally:
        capture.release()
