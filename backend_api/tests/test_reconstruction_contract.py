"""Safety contracts for the local relative point-cloud feature."""

from __future__ import annotations

from pathlib import Path
import unittest
from unittest.mock import patch

from backend_api.app import create_app
from backend_api.reconstruction_service import reconstruct_sparse_point_cloud
from backend_api.schemas import ReconstructionCapabilityResponse, ReconstructionJobRequest, ReconstructionResponse
from backend_api.video_service import VideoServiceError


class ReconstructionContractTests(unittest.TestCase):
    def test_runtime_missing_fails_closed_without_a_result(self) -> None:
        with patch("backend_api.reconstruction_service.importlib.import_module", side_effect=ImportError("missing")):
            with self.assertRaises(VideoServiceError) as raised:
                reconstruct_sparse_point_cloud(
                    Path("C:/selected/exam.mp4"),
                    quality_gate={"state": "relative_map_only"},
                )
        self.assertEqual(raised.exception.code, "RECONSTRUCTION_RUNTIME_NOT_READY")
        self.assertTrue(raised.exception.retryable)

    def test_cancellation_stops_before_opening_video(self) -> None:
        with self.assertRaises(VideoServiceError) as raised:
            reconstruct_sparse_point_cloud(
                Path("C:/selected/exam.mp4"),
                quality_gate={"state": "relative_map_only"},
                should_cancel=lambda: True,
            )
        self.assertEqual(raised.exception.code, "RECONSTRUCTION_CANCELLED")

    def test_missing_quality_evidence_is_rejected_before_opening_video(self) -> None:
        with self.assertRaises(VideoServiceError) as raised:
            reconstruct_sparse_point_cloud(Path("C:/selected/exam.mp4"), quality_gate=None)  # type: ignore[arg-type]
        self.assertEqual(raised.exception.code, "RECONSTRUCTION_QUALITY_EVIDENCE_MISSING")

    def test_request_bounds_prevent_unbounded_frame_work(self) -> None:
        self.assertEqual(ReconstructionJobRequest(video_session_id="video_0123456789abcdef").max_frames, 36)
        self.assertEqual(
            ReconstructionJobRequest(
                video_session_id="video_0123456789abcdef", exam_id="exam-001"
            ).exam_id,
            "exam-001",
        )
        with self.assertRaises(ValueError):
            ReconstructionJobRequest(video_session_id="video_0123456789abcdef", max_frames=80)

    def test_response_retains_case_persistence_metadata(self) -> None:
        response = ReconstructionResponse(
            point_count=180,
            accepted_pairs=3,
            frame_count_used=8,
            source_window_start_ms=100,
            source_window_end_ms=1000,
            source_frame_indices=[0, 1, 2, 3],
            points=[{
                "x": 0, "y": 0, "z": 0, "r": 0, "g": 0, "b": 0,
                "source_frame_index": 0, "source_timestamp_ms": 0,
                "source_pixel_x": 0, "source_pixel_y": 0,
            }] * 180,
            camera_trajectory=[
                {"source_frame_index": 0, "source_timestamp_ms": 0, "x": 0, "y": 0, "z": 0},
                {"source_frame_index": 1, "source_timestamp_ms": 100, "x": 1, "y": 0, "z": 0},
            ],
            reconstruction_provenance={"representation": "relative_sparse_point_cloud"},
            persistence={
                "reconstruction_id": "reconstruction_123",
                "exam_id": "exam-001",
                "video_source_hash": "a" * 64,
                "stored": True,
            },
            notice="not diagnostic",
            quality_message="not diagnostic",
        )
        self.assertEqual(response.persistence.reconstruction_id, "reconstruction_123")
        self.assertEqual(response.reconstruction_provenance["representation"], "relative_sparse_point_cloud")
        self.assertFalse(response.mesh_generated)
        self.assertEqual(response.clinical_scope, "relative_sparse_map_only_no_mesh_or_measurement")

    def test_response_requires_a_real_bounded_point_cloud(self) -> None:
        with self.assertRaises(ValueError):
            ReconstructionResponse(
                point_count=1,
                accepted_pairs=1,
                frame_count_used=1,
                points=[{"x": 0, "y": 0, "z": 0, "r": 0, "g": 0, "b": 0}],
                notice="not diagnostic",
                quality_message="not diagnostic",
            )

    def test_local_api_exposes_a_job_not_a_fake_static_model(self) -> None:
        app = create_app(api_token="test-token")
        route_paths = {getattr(route, "path", "") for route in app.routes}
        self.assertIn("/api/v1/reconstruction/jobs", route_paths)
        self.assertIn("/api/v1/capabilities/reconstruction", route_paths)

    def test_research_candidate_capability_state_matches_the_model_registry(self) -> None:
        response = ReconstructionCapabilityResponse(
            dense_research_state="research_candidate_local_evidence",
            dense_research_message="候选模型仅可用于研究验证。",
        )
        self.assertEqual(response.dense_research_state, "research_candidate_local_evidence")
        self.assertFalse(response.mesh_enabled)


if __name__ == "__main__":
    unittest.main()
