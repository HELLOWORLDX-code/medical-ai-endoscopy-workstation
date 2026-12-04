"""Progressive local three-model analysis for imported endoscopy videos."""

from __future__ import annotations

import importlib
import hashlib
import math
from pathlib import Path
import time
from typing import Any, Callable

from . import legacy_bridge
from .reconstruction_quality import keyframe_quality_from_metrics
from .video_service import VideoServiceError, open_video_capture_with_timeout


MEDICAL_NOTICE = "AI结果仅供医生复核参考，不作为独立诊断结论。"
MAX_SAMPLE_FRAMES = 900


def _risk(status: str, confidence: float) -> str:
    normalized = status.upper()
    if normalized == "HIGH_PRIORITY_POLYP" or confidence >= 0.70:
        return "high"
    if normalized in {"MEDIUM_PRIORITY_POLYP", "POLYP_REVIEW", "CLEANLINESS_REVIEW", "RESIDUE_HIGH"} or confidence >= 0.40:
        return "review"
    return "low"


def _box(raw: Any) -> dict[str, float] | None:
    if not isinstance(raw, dict) or not {"x", "y", "w", "h"}.issubset(raw):
        return None
    try:
        center_x, center_y = float(raw["x"]), float(raw["y"])
        width, height = float(raw["w"]), float(raw["h"])
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(value) for value in (center_x, center_y, width, height)):
        return None
    width = max(0.0, min(1.0, width))
    height = max(0.0, min(1.0, height))
    if width <= 0 or height <= 0:
        return None
    return {
        "x": max(0.0, min(1.0 - width, center_x - width / 2)),
        "y": max(0.0, min(1.0 - height, center_y - height / 2)),
        "width": width,
        "height": height,
    }


def _finding(raw: dict[str, Any], status: str, frame_index: int, finding_index: int) -> dict[str, Any] | None:
    class_name = str(raw.get("class_name") or "").lower()
    if class_name == "polyp":
        label = "疑似息肉区域"
    elif class_name == "residue":
        label = "残渣、泡沫或遮挡区域"
    else:
        return None
    confidence = max(0.0, min(1.0, float(raw.get("final_conf") or raw.get("conf") or 0.0)))
    return {
        "finding_id": f"video-{frame_index}-{finding_index}",
        "label": label,
        "confidence": confidence,
        "risk_level": _risk(status, confidence),
        "box": _box(raw.get("box")),
        "source_models": [str(value) for value in raw.get("evidence_models") or []],
        "evidence": str(raw.get("reason") or "") or None,
    }


def _iou(first: dict[str, float] | None, second: dict[str, float] | None) -> float:
    if not first or not second:
        return 0.0
    left = max(first["x"], second["x"])
    top = max(first["y"], second["y"])
    right = min(first["x"] + first["width"], second["x"] + second["width"])
    bottom = min(first["y"] + first["height"], second["y"] + second["height"])
    intersection = max(0.0, right - left) * max(0.0, bottom - top)
    union = first["width"] * first["height"] + second["width"] * second["height"] - intersection
    return intersection / max(union, 1e-9)


def _segment_id(label: str, start_ms: int, box: dict[str, float] | None) -> str:
    spatial_key = ",".join(
        f"{float(box.get(key, 0.0)):.3f}" for key in ("x", "y", "width", "height")
    ) if box else "no-box"
    identity = f"{label}\0{start_ms}\0{spatial_key}".encode("utf-8")
    return f"segment_{hashlib.sha256(identity).hexdigest()[:20]}"


def _segments(frames: list[dict[str, Any]], gap_ms: int) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    for frame in frames:
        timestamp = int(frame["timestamp_ms"])
        for finding in frame["findings"]:
            match = next(
                (
                    segment for segment in reversed(segments)
                    if segment["label"] == finding["label"]
                    and timestamp - segment["end_ms"] <= gap_ms
                    and _iou(segment.get("box"), finding.get("box")) >= 0.20
                ),
                None,
            )
            if match is None:
                segments.append({
                    "segment_id": _segment_id(finding["label"], timestamp, finding.get("box")),
                    "label": finding["label"],
                    "start_ms": timestamp,
                    "end_ms": timestamp,
                    "representative_timestamp_ms": timestamp,
                    "confidence": finding["confidence"],
                    "risk_level": finding["risk_level"],
                    "box": finding.get("box"),
                    "source_models": list(finding.get("source_models") or []),
                    "frame_count": 1,
                })
                continue
            match["end_ms"] = timestamp
            match["frame_count"] += 1
            match["source_models"] = sorted(set(match["source_models"]) | set(finding.get("source_models") or []))
            if finding["confidence"] > match["confidence"]:
                match["confidence"] = finding["confidence"]
                match["risk_level"] = finding["risk_level"]
                match["box"] = finding.get("box")
                match["representative_timestamp_ms"] = timestamp
    return segments


def analyze_video_progressively(
    source: Path,
    *,
    request_id: str,
    exam_id: str,
    video_session_id: str,
    source_fingerprint: str,
    duration_ms: int,
    fps: float,
    frame_count: int,
    use_gpu: bool,
    report_progress: Callable[[int, str], None],
    cancelled: Callable[[], bool],
    publish_partial: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    try:
        cv2 = importlib.import_module("cv2")
        np = importlib.import_module("numpy")
    except Exception as exc:
        raise VideoServiceError("VIDEO_RUNTIME_NOT_READY", "本机视频分析组件未就绪。", retryable=True) from exc

    if (
        not math.isfinite(fps)
        or fps <= 0
        or frame_count <= 0
        or duration_ms <= 0
    ):
        raise VideoServiceError("VIDEO_METADATA_INVALID", "视频分析会话的时长、帧率或帧数无效，请重新导入视频。")

    runtime_state = legacy_bridge.model_status()
    cuda_available = bool((runtime_state.get("cuda") or {}).get("available"))
    effective_use_gpu = bool(use_gpu and cuda_available)
    target_fps = 5.0 if effective_use_gpu else 1.5
    duration_seconds = max(duration_ms / 1000.0, 0.001)
    target_fps = max(0.2, min(target_fps, MAX_SAMPLE_FRAMES / duration_seconds))
    stride = max(1, int(round(fps / target_fps)))
    frame_indexes = list(range(0, frame_count, stride))
    if frame_indexes[-1] != frame_count - 1:
        frame_indexes.append(frame_count - 1)
    if len(frame_indexes) > MAX_SAMPLE_FRAMES:
        frame_indexes = sorted({
            int(round((frame_count - 1) * index / max(1, MAX_SAMPLE_FRAMES - 1)))
            for index in range(MAX_SAMPLE_FRAMES)
        })
    total = len(frame_indexes)
    frames: list[dict[str, Any]] = []
    effective_target_fps = target_fps
    processing_seconds_ema: float | None = None
    adaptive_skip = 1
    model_device = "cuda" if effective_use_gpu else "cpu"
    models = [
        {"name": name, "version": name, "ready": True, "device": model_device}
        for name in ("current_best", "polyp_specialist_v23", "v15_residue_specialist")
    ]

    def shared_response_fields(state: str) -> dict[str, Any]:
        analyzed_until = int(frames[-1]["timestamp_ms"]) if frames else 0
        return {
            "request_id": request_id,
            "exam_id": exam_id,
            "video_session_id": video_session_id,
            "source_fingerprint": source_fingerprint,
            "analysis_state": state,
            "duration_ms": duration_ms,
            "target_sample_fps": round(effective_target_fps, 3),
            "total_sample_frames": total,
            "sampled_frame_count": len(frames),
            "analyzed_until_ms": analyzed_until,
            "model_versions": [dict(model) for model in models],
            "notice": MEDICAL_NOTICE,
        }

    def response(state: str) -> dict[str, Any]:
        return {
            **shared_response_fields(state),
            "frames": [dict(frame) for frame in frames],
            "segments": _segments(frames, max(1200, int(round(2500 / effective_target_fps)))),
        }

    def partial_update(frame: dict[str, Any]) -> dict[str, Any]:
        return {
            "_task_protocol": "video_frame_v1",
            **shared_response_fields("partial"),
            "frame": dict(frame),
            "segments": _segments(frames, max(1200, int(round(2500 / effective_target_fps)))),
        }

    capture = open_video_capture_with_timeout(source, cv2)
    try:
        report_progress(
            12,
            "正在复用本地三模型并准备视频随播识别。"
            if effective_use_gpu or not use_gpu
            else "未检测到可用 CUDA，已自动切换至 CPU 进行本地视频识别。",
        )
        seen_frame_indexes: set[int] = set()
        for position, frame_index in enumerate(frame_indexes, start=1):
            if cancelled():
                return response("partial")
            is_last_frame = frame_index == frame_indexes[-1]
            if adaptive_skip > 1 and (position - 1) % adaptive_skip and not is_last_frame:
                progress = min(95, 12 + int(position / total * 82))
                report_progress(
                    progress,
                    f"本机推理速度较慢，已自动降至约 {effective_target_fps:.1f} FPS；播放不受影响。",
                )
                continue
            if not capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index):
                continue
            ok, frame = capture.read()
            if not ok or frame is None:
                continue
            started_at = time.perf_counter()
            raw_actual_position = float(capture.get(cv2.CAP_PROP_POS_FRAMES))
            actual_frame_index = (
                max(0, min(frame_count - 1, int(round(raw_actual_position)) - 1))
                if math.isfinite(raw_actual_position) and raw_actual_position > 0
                else frame_index
            )
            if actual_frame_index in seen_frame_indexes:
                continue
            seen_frame_indexes.add(actual_frame_index)
            timestamp_ms = int(round(actual_frame_index / fps * 1000))
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            maximum = frame.max(axis=2)
            minimum = frame.min(axis=2)
            reflection_ratio = float(np.mean((maximum >= 235) & ((maximum - minimum) <= 60)))
            quality = keyframe_quality_from_metrics(sharpness=sharpness, specular_ratio=reflection_ratio)
            findings: list[dict[str, Any]] = []
            status = "QUALITY_INSUFFICIENT"
            if quality["state"] != "not_usable":
                raw = legacy_bridge.analyze_geometry_frame(frame, use_gpu=effective_use_gpu)
                status = str(raw.get("status") or "NO_CLEAR_FINDING")
                candidates = [*(raw.get("lesion_candidates") or []), *(raw.get("obstruction_candidates") or [])]
                findings = [
                    normalized
                    for index, item in enumerate(candidates, start=1)
                    if isinstance(item, dict)
                    for normalized in [_finding(item, status, actual_frame_index, index)]
                    if normalized is not None
                ]
            primary = max(findings, key=lambda item: item["confidence"], default=None)
            analyzed_frame = {
                "frame_index": actual_frame_index,
                "timestamp_ms": timestamp_ms,
                "status": status,
                "quality": quality,
                "findings": findings,
                "label": primary["label"] if primary else None,
                "confidence": primary["confidence"] if primary else None,
                "box": primary.get("box") if primary else None,
                "risk_level": primary["risk_level"] if primary else None,
                "evidence_models": primary.get("source_models") if primary else [],
                "notice": MEDICAL_NOTICE,
            }
            frames.append(analyzed_frame)
            elapsed = max(0.001, time.perf_counter() - started_at)
            processing_seconds_ema = elapsed if processing_seconds_ema is None else (
                processing_seconds_ema * 0.75 + elapsed * 0.25
            )
            desired_interval = 1.0 / max(target_fps, 0.2)
            adaptive_skip = max(1, min(12, int(math.ceil(processing_seconds_ema / desired_interval))))
            effective_target_fps = max(0.2, target_fps / adaptive_skip)
            progress = min(95, 12 + int(position / total * 82))
            report_progress(progress, f"正在分析视频画面：已完成 {position}/{total} 个采样帧。")
            publish_partial(partial_update(analyzed_frame))
        if not frames:
            raise VideoServiceError("VIDEO_FRAME_EXTRACTION_FAILED", "视频已打开，但未能读取可供本地识别的画面。", retryable=True)
        return response("completed")
    finally:
        capture.release()
