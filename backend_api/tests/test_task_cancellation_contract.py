from __future__ import annotations

import threading
import unittest

from backend_api.jobs import LocalTaskManager


class TaskCancellationContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manager = LocalTaskManager()

    def tearDown(self) -> None:
        self.manager._executor.shutdown(wait=True, cancel_futures=True)
        self.manager._cpu_executor.shutdown(wait=True, cancel_futures=True)

    def test_cancelled_running_task_never_calls_finalize(self) -> None:
        started = threading.Event()
        release = threading.Event()
        finalized: list[dict[str, object]] = []

        def work() -> dict[str, object]:
            started.set()
            self.assertTrue(release.wait(timeout=3))
            return {"result": "legacy"}

        def finalize(result: dict[str, object]) -> dict[str, object]:
            finalized.append(dict(result))
            return result

        task = self.manager.start("image", work, finalize)
        self.assertTrue(started.wait(timeout=3))
        self.manager.cancel(task.task_id)
        release.set()
        self.assertIsNotNone(task.future)
        task.future.result(timeout=3)

        snapshot = self.manager.snapshot(task)
        self.assertEqual(snapshot["state"], "cancelled")
        self.assertEqual(finalized, [])

    def test_terminal_task_is_not_relabelled_as_cancelled(self) -> None:
        task = self.manager.start("image", lambda: {"result": "legacy"})
        self.assertIsNotNone(task.future)
        task.future.result(timeout=3)

        returned = self.manager.cancel(task.task_id)
        self.assertIsNotNone(returned)
        self.assertEqual(self.manager.snapshot(task)["state"], "completed")

    def test_progress_reporter_is_monotonic_and_does_not_expose_work_payload(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def work(report_progress: object) -> dict[str, object]:
            self.assertTrue(callable(report_progress))
            report_progress(42, "正在执行本地模型阶段。")  # type: ignore[operator]
            report_progress(18, "旧阶段不能回退进度。")  # type: ignore[operator]
            started.set()
            self.assertTrue(release.wait(timeout=3))
            return {"result": "legacy"}

        task = self.manager.start("image", work)
        self.assertTrue(started.wait(timeout=3))
        snapshot = self.manager.snapshot(task)
        self.assertEqual(snapshot["state"], "running")
        self.assertEqual(snapshot["progress"], 42)
        self.assertEqual(snapshot["message"], "正在执行本地模型阶段。")
        release.set()
        self.assertIsNotNone(task.future)
        task.future.result(timeout=3)
        self.assertEqual(self.manager.snapshot(task)["state"], "completed")

    def test_progressive_video_task_exposes_partial_result_without_finishing(self) -> None:
        partial_published = threading.Event()
        release = threading.Event()

        def work(report_progress: object, cancelled: object, publish_partial: object) -> dict[str, object]:
            self.assertTrue(callable(report_progress))
            self.assertTrue(callable(cancelled))
            self.assertTrue(callable(publish_partial))
            publish_partial({  # type: ignore[operator]
                "exam_id": "EXAM-VIDEO-001",
                "video_session_id": "video-session-001",
                "analysis_state": "partial",
                "frames": [{"frame_index": 12, "timestamp_ms": 480}],
                "segments": [],
            })
            report_progress(35, "正在分析后续视频画面。")  # type: ignore[operator]
            partial_published.set()
            self.assertTrue(release.wait(timeout=3))
            return {
                "exam_id": "EXAM-VIDEO-001",
                "video_session_id": "video-session-001",
                "analysis_state": "completed",
                "frames": [{"frame_index": 12, "timestamp_ms": 480}],
                "segments": [],
            }

        task = self.manager.start("video", work)
        self.assertTrue(partial_published.wait(timeout=3))
        snapshot = self.manager.snapshot(task)
        self.assertEqual(snapshot["kind"], "video")
        self.assertEqual(snapshot["state"], "running")
        self.assertEqual(snapshot["progress"], 35)
        self.assertEqual(snapshot["result"]["analysis_state"], "partial")
        release.set()
        self.assertIsNotNone(task.future)
        task.future.result(timeout=3)
        completed = self.manager.snapshot(task)
        self.assertEqual(completed["state"], "completed")
        self.assertEqual(completed["result"]["analysis_state"], "completed")

    def test_video_progress_cursor_returns_only_new_frames_while_running(self) -> None:
        partial_published = threading.Event()
        release = threading.Event()

        def update(frame_index: int, timestamp_ms: int) -> dict[str, object]:
            return {
                "_task_protocol": "video_frame_v1",
                "request_id": "request-video-incremental",
                "exam_id": "EXAM-VIDEO-DELTA",
                "video_session_id": "video-session-delta",
                "source_fingerprint": "a" * 64,
                "analysis_state": "partial",
                "duration_ms": 10_000,
                "target_sample_fps": 1.5,
                "total_sample_frames": 10,
                "analyzed_until_ms": timestamp_ms,
                "model_versions": [],
                "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
                "frame": {
                    "frame_index": frame_index,
                    "timestamp_ms": timestamp_ms,
                    "status": "NO_CLEAR_FINDING",
                    "quality": {"state": "usable"},
                    "findings": [],
                    "label": None,
                    "confidence": None,
                    "box": None,
                    "risk_level": None,
                    "evidence_models": [],
                    "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
                },
                "segments": [],
            }

        def work(_progress: object, _cancelled: object, publish_partial: object) -> dict[str, object]:
            publish_partial(update(8, 320))  # type: ignore[operator]
            publish_partial(update(24, 960))  # type: ignore[operator]
            partial_published.set()
            self.assertTrue(release.wait(timeout=3))
            return {
                "request_id": "request-video-incremental",
                "exam_id": "EXAM-VIDEO-DELTA",
                "video_session_id": "video-session-delta",
                "source_fingerprint": "a" * 64,
                "analysis_state": "completed",
                "duration_ms": 10_000,
                "target_sample_fps": 1.5,
                "total_sample_frames": 10,
                "sampled_frame_count": 2,
                "analyzed_until_ms": 960,
                "frames": [],
                "segments": [],
                "model_versions": [],
                "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
            }

        task = self.manager.start("video", work)
        self.assertTrue(partial_published.wait(timeout=3))
        running = self.manager.snapshot(task, video_frame_cursor=1)
        self.assertEqual(running["state"], "running")
        self.assertIsNone(running["result"])
        self.assertEqual(running["result_delta"]["frame_cursor"], 1)
        self.assertEqual([frame["frame_index"] for frame in running["result_delta"]["frames"]], [24])

        release.set()
        self.assertIsNotNone(task.future)
        task.future.result(timeout=3)
        completed = self.manager.snapshot(task, video_frame_cursor=2)
        self.assertEqual(completed["state"], "completed")
        self.assertIsNone(completed["result_delta"])
        self.assertEqual(completed["result"]["analysis_state"], "completed")

    def test_cpu_only_rules_work_can_overlap_but_two_heavy_tasks_cannot(self) -> None:
        heavy_started = threading.Event()
        release_heavy = threading.Event()
        second_heavy_started = threading.Event()
        rules_finished = threading.Event()

        def first_heavy() -> dict[str, object]:
            heavy_started.set()
            self.assertTrue(release_heavy.wait(timeout=3))
            return {"result": "first"}

        def second_heavy() -> dict[str, object]:
            second_heavy_started.set()
            return {"result": "second"}

        def rules_only() -> dict[str, object]:
            rules_finished.set()
            return {"result": "rules"}

        first = self.manager.start("image", first_heavy, resource_class="exclusive_ai")
        self.assertTrue(heavy_started.wait(timeout=3))
        second = self.manager.start("ocr", second_heavy, resource_class="exclusive_ai")
        rules = self.manager.start("ocr", rules_only, resource_class="cpu_only")

        self.assertTrue(rules_finished.wait(timeout=3))
        self.assertFalse(second_heavy_started.is_set())
        release_heavy.set()
        self.assertIsNotNone(first.future)
        self.assertIsNotNone(second.future)
        self.assertIsNotNone(rules.future)
        first.future.result(timeout=3)
        second.future.result(timeout=3)
        rules.future.result(timeout=3)
        self.assertTrue(second_heavy_started.is_set())

    def test_exact_active_request_is_coalesced_without_running_twice(self) -> None:
        started = threading.Event()
        release = threading.Event()
        calls: list[str] = []

        def work() -> dict[str, object]:
            calls.append("work")
            started.set()
            self.assertTrue(release.wait(timeout=3))
            return {"result": "once"}

        first = self.manager.start("image", work, dedupe_key="sha256:exact-request")
        self.assertTrue(started.wait(timeout=3))
        duplicate = self.manager.start(
            "image",
            lambda: self.fail("duplicate work must not run"),
            dedupe_key="sha256:exact-request",
        )

        self.assertEqual(first.task_id, duplicate.task_id)
        release.set()
        self.assertIsNotNone(first.future)
        first.future.result(timeout=3)
        self.assertEqual(calls, ["work"])

    def test_different_request_keys_remain_separate_tasks(self) -> None:
        first = self.manager.start("image", lambda: {"result": "first"}, dedupe_key="sha256:first")
        second = self.manager.start("image", lambda: {"result": "second"}, dedupe_key="sha256:second")

        self.assertNotEqual(first.task_id, second.task_id)
        self.assertIsNotNone(first.future)
        self.assertIsNotNone(second.future)
        first.future.result(timeout=3)
        second.future.result(timeout=3)

    def test_successful_task_discards_patient_artifacts_before_finalize(self) -> None:
        events: list[str] = []

        def finalize(result: dict[str, object]) -> dict[str, object]:
            events.append("finalize")
            return result

        task = self.manager.start(
            "image",
            lambda: {"result": "legacy"},
            finalize,
            discard=lambda: events.append("discard"),
        )
        self.assertIsNotNone(task.future)
        task.future.result(timeout=3)

        self.assertEqual(self.manager.snapshot(task)["state"], "completed")
        self.assertEqual(events, ["discard", "finalize"])

    def test_cleanup_failure_prevents_case_persistence(self) -> None:
        finalized: list[str] = []

        def discard() -> None:
            raise PermissionError("persistent file lock")

        task = self.manager.start(
            "ocr",
            lambda: {"result": "legacy"},
            lambda result: finalized.append("finalize") or result,
            discard=discard,
        )
        self.assertIsNotNone(task.future)
        task.future.result(timeout=6)

        snapshot = self.manager.snapshot(task)
        self.assertEqual(snapshot["state"], "failed")
        self.assertEqual(snapshot["error"]["code"], "ARTIFACT_CLEANUP_FAILED")
        self.assertEqual(finalized, [])

    def test_cancel_after_persistence_boundary_does_not_deadlock_or_discard(self) -> None:
        finalize_started = threading.Event()
        release_finalize = threading.Event()

        def finalize(result: dict[str, object]) -> dict[str, object]:
            finalize_started.set()
            self.assertTrue(release_finalize.wait(timeout=3))
            return result

        task = self.manager.start("image", lambda: {"result": "legacy"}, finalize)
        self.assertTrue(finalize_started.wait(timeout=3))
        returned = self.manager.cancel(task.task_id)
        self.assertIsNotNone(returned)
        self.assertTrue(task.persistence_started)
        release_finalize.set()
        self.assertIsNotNone(task.future)
        task.future.result(timeout=3)
        self.assertEqual(self.manager.snapshot(task)["state"], "completed")

    def test_cancelled_running_task_discards_its_task_artifacts(self) -> None:
        started = threading.Event()
        release = threading.Event()
        discarded: list[str] = []

        def work() -> dict[str, object]:
            started.set()
            self.assertTrue(release.wait(timeout=3))
            return {"result": "legacy"}

        task = self.manager.start(
            "ocr",
            work,
            discard=lambda: discarded.append("task-artifacts"),
        )
        self.assertTrue(started.wait(timeout=3))
        self.manager.cancel(task.task_id)
        release.set()
        self.assertIsNotNone(task.future)
        task.future.result(timeout=3)

        self.assertEqual(self.manager.snapshot(task)["state"], "cancelled")
        self.assertEqual(discarded, ["task-artifacts"])

    def test_cleanup_retries_a_transient_windows_file_lock(self) -> None:
        started = threading.Event()
        release = threading.Event()
        attempts: list[str] = []

        def work() -> dict[str, object]:
            started.set()
            self.assertTrue(release.wait(timeout=3))
            return {"result": "legacy"}

        def discard() -> None:
            attempts.append("cleanup")
            if len(attempts) == 1:
                raise PermissionError("transient file lock")

        task = self.manager.start("ocr", work, discard=discard)
        self.assertTrue(started.wait(timeout=3))
        self.manager.cancel(task.task_id)
        release.set()
        self.assertIsNotNone(task.future)
        task.future.result(timeout=3)

        self.assertEqual(self.manager.snapshot(task)["state"], "cancelled")
        self.assertEqual(attempts, ["cleanup", "cleanup"])

    def test_exhausted_cleanup_retries_are_not_reported_as_cancelled(self) -> None:
        started = threading.Event()
        release = threading.Event()
        attempts: list[str] = []

        def work() -> dict[str, object]:
            started.set()
            self.assertTrue(release.wait(timeout=3))
            return {"result": "legacy"}

        def discard() -> None:
            attempts.append("cleanup")
            raise PermissionError("persistent file lock")

        task = self.manager.start("ocr", work, discard=discard)
        self.assertTrue(started.wait(timeout=3))
        self.manager.cancel(task.task_id)
        release.set()
        self.assertIsNotNone(task.future)
        task.future.result(timeout=3)

        snapshot = self.manager.snapshot(task)
        self.assertEqual(snapshot["state"], "failed")
        self.assertEqual(snapshot["error"]["code"], "ARTIFACT_CLEANUP_FAILED")
        self.assertEqual(len(attempts), 4)


if __name__ == "__main__":
    unittest.main()
