"""Small local task manager for model/OCR work.

The preserved V24 runtime is synchronous and cannot be forcefully interrupted
inside Ultralytics. Cancellation is therefore cooperative: queued work is
cancelled immediately and a running task discards its result after the legacy
call returns.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
import copy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import inspect
import json
from threading import Event, Lock, RLock
import time
from typing import Any, Callable, Literal, Mapping
from uuid import uuid4

from .public_errors import public_message


TaskKind = Literal["image", "video", "ocr", "reconstruction", "calibration"]
TaskState = Literal["queued", "running", "completed", "failed", "cancelled"]
TaskResourceClass = Literal["exclusive_ai", "cpu_only"]
_TERMINAL_RETENTION_SECONDS = 30 * 60
_MAX_TERMINAL_TASKS = 128
_VIDEO_INCREMENTAL_PROTOCOL = "video_frame_v1"


class TaskArtifactCleanupError(RuntimeError):
    code = "ARTIFACT_CLEANUP_FAILED"
    retryable = True


@dataclass
class LocalTask:
    task_id: str
    kind: TaskKind
    resource_class: TaskResourceClass = "exclusive_ai"
    # An opaque digest supplied by the API layer. It is deliberately never
    # returned in task snapshots or logs: its only purpose is to collapse an
    # exact duplicate while the original task is still active.
    dedupe_key: str | None = None
    state: TaskState = "queued"
    progress: int = 0
    message: str = "等待本地任务执行。"
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    cancel_requested: Event = field(default_factory=Event)
    future: Future[None] | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    trace: dict[str, str] = field(default_factory=dict)
    discard: Callable[[], None] | None = None
    discarded: bool = False
    cleanup_attempts: int = 0
    persistence_started: bool = False
    terminal_at: float | None = None


class LocalTaskManager:
    def __init__(self) -> None:
        # Keep independent queues instead of having a second heavy task occupy
        # a shared worker while it waits for the model lane. This lets one
        # deterministic text/rule task finish during inference, while image
        # inference and real OCR remain strictly serial.
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="endoscopy-exclusive-ai")
        self._cpu_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="endoscopy-rules")
        self._exclusive_ai_lock = Lock()
        self._tasks: dict[str, LocalTask] = {}
        self._lock = RLock()

    def start(
        self,
        kind: TaskKind,
        work: Callable[..., dict[str, Any]],
        finalize: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        trace: Mapping[str, str | None] | None = None,
        discard: Callable[[], None] | None = None,
        resource_class: TaskResourceClass = "exclusive_ai",
        dedupe_key: str | None = None,
    ) -> LocalTask:
        task = LocalTask(
            task_id=f"task_{uuid4().hex}",
            kind=kind,
            trace=self._safe_trace(trace),
            discard=discard,
            resource_class=resource_class,
            dedupe_key=self._safe_dedupe_key(dedupe_key),
        )
        with self._lock:
            self._purge_terminal_locked()
            if task.dedupe_key:
                existing = self._find_active_duplicate_locked(task.dedupe_key)
                if existing is not None:
                    self._log_event(existing, "deduplicated")
                    return existing
            self._tasks[task.task_id] = task
            self._log_event(task, "queued")
            executor = self._cpu_executor if resource_class == "cpu_only" else self._executor
            task.future = executor.submit(self._run, task, work, finalize)
        return task

    def get(self, task_id: str) -> LocalTask | None:
        with self._lock:
            self._purge_terminal_locked()
            return self._tasks.get(task_id)

    def has_active_case_task(self, exam_id: str) -> bool:
        normalized = str(exam_id or "").strip()
        if not normalized:
            return False
        with self._lock:
            return any(
                task.state in {"queued", "running"}
                and task.trace.get("exam_id") == normalized
                for task in self._tasks.values()
            )

    def _find_active_duplicate_locked(self, dedupe_key: str) -> LocalTask | None:
        for task in self._tasks.values():
            if task.state in {"queued", "running"} and task.dedupe_key == dedupe_key:
                return task
        return None

    def cancel(self, task_id: str) -> LocalTask | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            if task.state in {"completed", "failed", "cancelled"}:
                self._log_event(task, "cancel_ignored_terminal")
                return task
            if task.persistence_started:
                task.message = "病例写入已经开始，本次任务不能再取消。"
                self._log_event(task, "cancel_ignored_persisting")
                return task
            task.cancel_requested.set()
            if task.state == "queued" and task.future and task.future.cancel():
                self._mark_cancelled(task, "任务已取消。", "cancelled_queued")
            elif task.state == "running":
                task.message = "已请求取消；当前模型调用结束后将丢弃结果。"
                self._log_event(task, "cancel_requested")
            return task

    def snapshot(
        self,
        task: LocalTask,
        *,
        video_frame_cursor: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            result: dict[str, Any] | None
            result_delta: dict[str, Any] | None = None
            if (
                video_frame_cursor is not None
                and task.kind == "video"
                and task.state in {"queued", "running"}
            ):
                result_delta = self._video_result_delta(task.result, video_frame_cursor)
                if result_delta is not None:
                    # The desktop polls several times per second. Returning only
                    # newly analyzed frames prevents the response from growing
                    # quadratically as an imported video is processed.
                    result = None
                else:
                    result = copy.deepcopy(task.result)
            else:
                result = copy.deepcopy(task.result)
            return {
                "task_id": task.task_id,
                "kind": task.kind,
                "state": task.state,
                "progress": task.progress,
                "message": task.message,
                "result": result,
                "result_delta": result_delta,
                "error": copy.deepcopy(task.error),
            }

    def _run(
        self,
        task: LocalTask,
        work: Callable[..., dict[str, Any]],
        finalize: Callable[[dict[str, Any]], dict[str, Any]] | None,
    ) -> None:
        with self._lock:
            if task.cancel_requested.is_set():
                self._mark_cancelled(task, "任务已取消。", "cancelled_before_start")
                return
            task.state = "running"
            task.progress = 10
            task.message = "正在调用本地业务模块。"
            self._log_event(task, "running")
        try:
            if task.resource_class == "exclusive_ai":
                with self._exclusive_ai_lock:
                    result = self._invoke_work(task, work)
            else:
                result = self._invoke_work(task, work)
            with self._lock:
                if task.cancel_requested.is_set():
                    self._mark_cancelled(task, "任务已取消，临时资料已清理且结果未写入病例库。", "cancelled_after_work")
                    return
            # The normalized response and raw clinical values are already in
            # memory. Remove copied patient media before entering SQLite so a
            # successful task cannot leave full source replicas behind.
            if not self._discard_artifacts(task):
                raise TaskArtifactCleanupError("临时资料未能安全清理，已阻止写入病例库。")
            with self._lock:
                if task.cancel_requested.is_set():
                    self._mark_cancelled(task, "任务已取消，临时资料已清理且结果未写入病例库。", "cancelled_before_persist")
                    return
                if finalize is not None:
                    task.persistence_started = True
                    task.message = "正在写入本地病例库。"
                    self._log_event(task, "persisting")
            # Never hold the task lock while entering the case-store write lock.
            # Once persistence_started is set, cancel() reports that the write
            # has crossed its commit boundary instead of trying to discard it.
            if finalize is not None:
                result = finalize(result)
            with self._lock:
                task.result = result
                task.state = "completed"
                task.terminal_at = time.monotonic()
                task.progress = 100
                task.message = "本地分析完成。"
                self._log_event(task, "completed")
        except Exception as exc:
            with self._lock:
                if task.cancel_requested.is_set():
                    self._mark_cancelled(task, "任务已取消，临时资料已清理。", "cancelled_after_error")
                    return
                cleanup_ok = self._discard_artifacts(task)
                task.state = "failed"
                task.terminal_at = time.monotonic()
                task.progress = 100
                task.message = "本地分析失败。"
                task.error = {
                    "code": "ARTIFACT_CLEANUP_FAILED" if not cleanup_ok else str(getattr(exc, "code", "BACKEND_OFFLINE")),
                    "message": public_message(getattr(exc, "message", str(exc))),
                    "retryable": bool(getattr(exc, "retryable", False)),
                }
                self._log_event(task, "failed", error_code=task.error["code"])

    def _invoke_work(
        self,
        task: LocalTask,
        work: Callable[..., dict[str, Any]],
    ) -> dict[str, Any]:
        """Run legacy work with an optional, bounded progress reporter.

        Older task call sites remain zero-argument. New analysis adapters may
        accept one callback and report only fixed workflow stages; paths,
        OCR text, identifiers, and model output never enter task messages.
        """

        try:
            parameter_count = len(inspect.signature(work).parameters)
        except (TypeError, ValueError):
            parameter_count = 0
        if parameter_count >= 3:
            return work(
                lambda progress, message: self._report_progress(task, progress, message),
                task.cancel_requested.is_set,
                lambda result: self._publish_partial_result(task, result),
            )
        if parameter_count >= 2:
            return work(
                lambda progress, message: self._report_progress(task, progress, message),
                task.cancel_requested.is_set,
            )
        if parameter_count == 1:
            return work(lambda progress, message: self._report_progress(task, progress, message))
        return work()

    def _publish_partial_result(self, task: LocalTask, result: Mapping[str, Any]) -> None:
        """Expose bounded, non-sensitive incremental results to task polling."""

        if not isinstance(result, Mapping):
            return
        with self._lock:
            if task.state != "running" or task.cancel_requested.is_set():
                return
            if result.get("_task_protocol") == _VIDEO_INCREMENTAL_PROTOCOL:
                self._publish_video_frame_locked(task, result)
            else:
                task.result = copy.deepcopy(dict(result))

    @staticmethod
    def _publish_video_frame_locked(task: LocalTask, update: Mapping[str, Any]) -> None:
        """Merge one video frame into the task's private cumulative result."""

        required = {
            "request_id",
            "exam_id",
            "video_session_id",
            "source_fingerprint",
            "duration_ms",
            "target_sample_fps",
            "total_sample_frames",
            "analyzed_until_ms",
            "model_versions",
            "notice",
        }
        frame = update.get("frame")
        if not required.issubset(update) or not isinstance(frame, Mapping):
            return
        previous = task.result if isinstance(task.result, Mapping) else {}
        same_stream = all(
            str(previous.get(key) or "") == str(update.get(key) or "")
            for key in ("request_id", "exam_id", "video_session_id", "source_fingerprint")
        )
        frames = copy.deepcopy(list(previous.get("frames") or [])) if same_stream else []
        normalized_frame = copy.deepcopy(dict(frame))
        frame_index = normalized_frame.get("frame_index")
        replaced = False
        for index, existing in enumerate(frames):
            if isinstance(existing, Mapping) and existing.get("frame_index") == frame_index:
                frames[index] = normalized_frame
                replaced = True
                break
        if not replaced:
            frames.append(normalized_frame)
        frames.sort(key=lambda item: int(item.get("timestamp_ms") or 0) if isinstance(item, Mapping) else 0)
        task.result = {
            key: copy.deepcopy(update[key])
            for key in required
        }
        task.result.update(
            {
                "analysis_state": "partial",
                "sampled_frame_count": len(frames),
                "frames": frames,
                "segments": copy.deepcopy(list(update.get("segments") or [])),
            }
        )

    @staticmethod
    def _video_result_delta(
        result: Mapping[str, Any] | None,
        frame_cursor: int,
    ) -> dict[str, Any] | None:
        if not isinstance(result, Mapping) or result.get("analysis_state") != "partial":
            return None
        frames = result.get("frames")
        if not isinstance(frames, list):
            return None
        cursor = max(0, min(int(frame_cursor), len(frames)))
        required = (
            "request_id",
            "exam_id",
            "video_session_id",
            "source_fingerprint",
            "analysis_state",
            "duration_ms",
            "target_sample_fps",
            "total_sample_frames",
            "sampled_frame_count",
            "analyzed_until_ms",
            "model_versions",
            "notice",
        )
        if any(key not in result for key in required):
            return None
        delta = {key: copy.deepcopy(result[key]) for key in required}
        delta.update(
            {
                "frame_cursor": cursor,
                "frames": copy.deepcopy(frames[cursor:]),
                "segments": copy.deepcopy(list(result.get("segments") or [])),
            }
        )
        return delta

    def _report_progress(self, task: LocalTask, progress: int, message: str) -> None:
        """Publish a monotonic in-task stage without changing cancellation rules."""

        safe_message = str(message or "").strip()[:160]
        if not safe_message:
            return
        bounded_progress = max(10, min(95, int(progress)))
        with self._lock:
            if task.state != "running" or task.cancel_requested.is_set():
                return
            if bounded_progress < task.progress:
                return
            task.progress = bounded_progress
            task.message = safe_message
            self._log_event(task, "progress")

    def _mark_cancelled(self, task: LocalTask, message: str, event: str) -> None:
        if not self._discard_artifacts(task):
            task.state = "failed"
            task.terminal_at = time.monotonic()
            task.progress = 100
            task.message = "任务取消后未能确认清理临时资料。"
            task.error = {
                "code": "ARTIFACT_CLEANUP_FAILED",
                "message": "任务取消后未能确认清理临时资料，请查看本机日志并联系维护人员。",
                "retryable": False,
            }
            self._log_event(task, "cleanup_failed", error_code="ARTIFACT_CLEANUP_FAILED")
            return
        task.state = "cancelled"
        task.terminal_at = time.monotonic()
        task.progress = 100
        task.message = message
        self._log_event(task, event)

    def _discard_artifacts(self, task: LocalTask) -> bool:
        if task.discarded:
            return True
        if task.discard is None:
            task.discarded = True
            return True
        # Antivirus scanners and image libraries can briefly retain Windows
        # file handles. Retry a bounded number of times before declaring the
        # cancellation unsafe; never silently mark a failed deletion complete.
        for delay_seconds in (0.0, 0.08, 0.2, 0.5):
            if delay_seconds:
                time.sleep(delay_seconds)
            task.cleanup_attempts += 1
            try:
                task.discard()
                task.discarded = True
                self._log_event(task, "artifacts_discarded")
                return True
            except Exception:
                continue
        return False

    def _purge_terminal_locked(self) -> None:
        now = time.monotonic()
        terminal = [
            task
            for task in self._tasks.values()
            if task.terminal_at is not None
        ]
        for task in terminal:
            if now - float(task.terminal_at) >= _TERMINAL_RETENTION_SECONDS:
                self._tasks.pop(task.task_id, None)
        remaining = sorted(
            (task for task in self._tasks.values() if task.terminal_at is not None),
            key=lambda item: float(item.terminal_at or 0.0),
        )
        for task in remaining[:-_MAX_TERMINAL_TASKS]:
            self._tasks.pop(task.task_id, None)

    @staticmethod
    def _safe_trace(trace: Mapping[str, str | None] | None) -> dict[str, str]:
        if not trace:
            return {}
        allowed_keys = {"request_id", "exam_id"}
        return {
            key: value.strip()[:128]
            for key, value in trace.items()
            if key in allowed_keys and isinstance(value, str) and value.strip()
        }

    @staticmethod
    def _safe_dedupe_key(value: str | None) -> str | None:
        """Keep task coalescing bounded and opaque to public task output."""

        if not isinstance(value, str):
            return None
        normalized = value.strip()
        return normalized[:256] or None

    @staticmethod
    def _log_event(task: LocalTask, event: str, *, error_code: str | None = None) -> None:
        # This line is written to the local backend log by the Tauri child
        # process. It deliberately omits source paths, OCR text and tokens.
        payload: dict[str, str] = {
            "component": "local_task",
            "event": event,
            "task_id": task.task_id,
            "kind": task.kind,
        }
        payload.update(task.trace)
        if error_code:
            payload["error_code"] = error_code
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True), flush=True)
