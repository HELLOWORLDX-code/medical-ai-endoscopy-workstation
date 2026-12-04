from __future__ import annotations

import secrets
from hashlib import sha256
from threading import RLock
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from . import legacy_bridge
from .case_service import CaseService, CaseServiceError
from .calibration_service import CalibrationError, CalibrationProfileStore, calibrate_checkerboard_images, calibration_data_root
from .depth_model_registry import dense_model_capability
from .document_reader import extract_document_text
from .jobs import LocalTaskManager
from .media_grants import LocalFileGrantStore
from .public_errors import public_message
from .reconstruction_service import reconstruct_sparse_point_cloud
from .relative_frame_evidence import RelativeFrameEvidenceError, RelativeFrameEvidenceStore
from .video_service import VideoServiceError, VideoSessionStore, extract_relative_research_frame_manifest, inspect_video
from .video_analysis_service import analyze_video_progressively

from .schemas import (
    ApiErrorCode,
    AnalysisTaskResponse,
    CalibrationProfileListResponse,
    CalibrationProfileSaveRequest,
    CalibrationProfileSummary,
    CheckerboardCalibrationJobRequest,
    CaseCreateInput,
    CaseDetail,
    CaseSummary,
    CaseWorkspaceArchiveRequest,
    DoctorReview,
    DoctorReviewSaveRequest,
    DoctorReviewSignRequest,
    DocumentExtractRequest,
    DocumentExtractResponse,
    ExternalAiAdoptionRequest,
    ExternalAiAdoptionResponse,
    ExternalAiDraftCacheLookupRequest,
    ExternalAiDraftCacheLookupResponse,
    ExternalAiDraftResponse,
    ExternalAiDraftSaveRequest,
    FusionConfirmationRequest,
    FusionConfirmationResponse,
    HealthResponse,
    HistoricalMediaReauthorizeRequest,
    HistoricalMediaReauthorizeResponse,
    HistoricalReconstructionRestoreRequest,
    HistoricalVideoReauthorizeRequest,
    HistoricalVideoReauthorizeResponse,
    ImageAnalysisResponse,
    ImageAnalysisJobRequest,
    LocalMediaRequest,
    MediaGrantRequest,
    MediaGrantResponse,
    OcrAnalysisJobRequest,
    OcrAnalysisRequest,
    OcrAnalysisResponse,
    ReportRequest,
    ReportResponse,
    ReconstructionCapabilityResponse,
    ReconstructionJobRequest,
    ReconstructionResponse,
    RelativeFrameEvidenceRequest,
    RelativeFrameEvidenceResponse,
    TrainingCandidate,
    TrainingCandidateExportRequest,
    TrainingCandidateExportResponse,
    TrainingCandidateQcRequest,
    VideoInspectRequest,
    VideoInspectResponse,
    VideoAnalysisJobRequest,
    VideoKeyframeReview,
    VideoKeyframeReviewSaveRequest,
    VideoSegmentReviewSaveRequest,
)


def create_app(api_token: str | None = None, instance_nonce: str | None = None) -> FastAPI:
    """Create the local desktop API without import-time AI initialization.

    Model and OCR modules remain lazy. The process token is passed by a future
    Tauri sidecar launcher and is never persisted.
    """

    app = FastAPI(
        title="医学 AI 肠道工作站本地服务",
        version="0.1.0-contract",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.api_token = api_token or secrets.token_urlsafe(32)
    app.state.instance_nonce = instance_nonce
    app.state.media_grants = LocalFileGrantStore()
    app.state.video_sessions = VideoSessionStore()
    app.state.tasks = LocalTaskManager()
    app.state.case_write_lock = RLock()
    app.state.case_service = CaseService()
    app.state.calibration_profiles = CalibrationProfileStore()
    # Evidence must live in the writable local data area, never beside a
    # packaged executable that Windows may install read-only.
    app.state.relative_frame_evidence = RelativeFrameEvidenceStore(
        calibration_data_root().parent / "relative-frame-evidence"
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:1420", "http://tauri.localhost", "https://tauri.localhost"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["X-Workstation-Token", "Content-Type"],
    )

    @app.exception_handler(HTTPException)
    async def http_error(_request: object, exc: HTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        code = detail.get("code", ApiErrorCode.OPERATION_NOT_AVAILABLE)
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "code": code.value if isinstance(code, ApiErrorCode) else str(code),
                "message": str(detail.get("message", "本地服务请求失败。")),
                "retryable": bool(detail.get("retryable", False)),
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: object, exc: RequestValidationError) -> JSONResponse:
        path_error = any("source_path" in error.get("loc", ()) for error in exc.errors())
        return JSONResponse(
            status_code=422,
            content={
                "code": (ApiErrorCode.INVALID_LOCAL_FILE if path_error else ApiErrorCode.INVALID_REQUEST).value,
                "message": "本地文件请求无效，请重新选择文件。" if path_error else "请求参数无效，请检查后重试。",
                "retryable": False,
            },
        )

    def require_local_token(
        x_workstation_token: str | None = Header(default=None),
    ) -> None:
        if not secrets.compare_digest(x_workstation_token or "", app.state.api_token):
            raise HTTPException(
                status_code=401,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_TOKEN,
                    "message": "本地工作站令牌无效或已过期。",
                    "retryable": False,
                },
            )

    local_only: Callable[[], None] = require_local_token

    def analysis_dedupe_key(*parts: str) -> str:
        """Build an opaque exact-request key without retaining clinical text."""

        material = "\x1f".join(parts).encode("utf-8")
        return sha256(material).hexdigest()

    @app.get("/api/v1/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        # Health checks must not trigger model loading.
        # Opening the store here also guarantees that a legacy plaintext
        # database is migrated before the desktop reports the service ready.
        protection_mode = legacy_bridge.exam_store().data_protection_mode
        return HealthResponse(
            instance_nonce=app.state.instance_nonce,
            data_at_rest_protection=protection_mode,
            data_protection_verified=legacy_bridge.exam_store().data_protection_verified,
        )

    def task_response(task_id: str) -> dict[str, object]:
        task = app.state.tasks.get(task_id)
        if task is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "code": ApiErrorCode.RECORD_NOT_FOUND,
                    "message": "未找到本地分析任务。",
                    "retryable": False,
                },
            )
        return app.state.tasks.snapshot(task)

    def storage_error(exc: Exception) -> HTTPException:
        code = str(getattr(exc, "code", "STORAGE_UNAVAILABLE"))
        message = public_message(getattr(exc, "message", str(exc)))
        if code in {"EXAM_NOT_FOUND", "REVIEW_NOT_FOUND", "REPORT_NOT_FOUND", "RECORD_NOT_FOUND"}:
            status_code = 404
        elif code in {"BACKEND_OFFLINE", "STORAGE_UNAVAILABLE"}:
            status_code = 503
        else:
            status_code = 422
        return HTTPException(
            status_code=status_code,
            detail={
                "code": code,
                "message": message,
                "retryable": bool(getattr(exc, "retryable", status_code == 503)),
            },
        )

    @app.post("/api/v1/media/grants", response_model=MediaGrantResponse)
    def create_media_grant(request: MediaGrantRequest, _token: None = Depends(local_only)) -> MediaGrantResponse:
        try:
            grant = app.state.media_grants.grant(request.source_path)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.UNSUPPORTED_MEDIA,
                    "message": public_message(exc),
                    "retryable": False,
                },
            ) from exc
        return MediaGrantResponse(
            grant_id=grant.grant_id,
            file_name=Path(grant.path).name,
            media_kind=grant.media_kind,
            expires_in_seconds=15 * 60,
        )

    @app.post("/api/v1/documents/extract", response_model=DocumentExtractResponse)
    def extract_local_document(
        request: DocumentExtractRequest,
        _token: None = Depends(local_only),
    ) -> DocumentExtractResponse:
        try:
            grant = app.state.media_grants.resolve_grant(request.source_grant_id)
            if grant.media_kind != "document":
                raise ValueError("所选资料不是可提取文字的本地文档。")
            return DocumentExtractResponse(**extract_document_text(grant.path))
        except (ValueError, PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": public_message(exc),
                    "retryable": False,
                },
            ) from exc

    @app.get("/api/v1/calibration/profiles", response_model=CalibrationProfileListResponse)
    def list_calibration_profiles(_token: None = Depends(local_only)) -> dict[str, object]:
        try:
            profiles = [profile.public_dict() for profile in app.state.calibration_profiles.list_profiles()]
            return {"profiles": profiles, "notice": "设备标定档案仅用于本机视频空间建图；不包含患者影像。"}
        except CalibrationError as exc:
            raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message, "retryable": False}) from exc

    @app.post("/api/v1/calibration/profiles", response_model=CalibrationProfileSummary)
    def save_calibration_profile(request: CalibrationProfileSaveRequest, _token: None = Depends(local_only)) -> dict[str, object]:
        try:
            saved = app.state.calibration_profiles.save(request.model_dump(exclude_none=True))
            return saved.public_dict()
        except CalibrationError as exc:
            raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message, "retryable": False}) from exc

    @app.delete("/api/v1/calibration/profiles/{profile_id}", status_code=204, response_class=Response)
    def delete_calibration_profile(profile_id: str, _token: None = Depends(local_only)) -> Response:
        try:
            app.state.calibration_profiles.delete(profile_id)
            return Response(status_code=204)
        except CalibrationError as exc:
            raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message, "retryable": False}) from exc

    @app.post("/api/v1/calibration/checkerboard/jobs", response_model=AnalysisTaskResponse, status_code=202)
    def start_checkerboard_calibration(
        request: CheckerboardCalibrationJobRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            grants = [app.state.media_grants.resolve_grant(grant_id) for grant_id in request.source_grant_ids]
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": ApiErrorCode.INVALID_LOCAL_FILE, "message": "棋盘格图片授权无效、已过期或文件已变化，请重新选择。", "retryable": True},
            ) from exc
        if any(grant.media_kind != "image" for grant in grants):
            raise HTTPException(
                status_code=422,
                detail={"code": ApiErrorCode.UNSUPPORTED_MEDIA, "message": "棋盘格标定只接受本机图片文件。", "retryable": False},
            )
        request_id = uuid4().hex
        artifact_root: Path | None = None

        def task_workspace() -> Path:
            nonlocal artifact_root
            if artifact_root is None:
                artifact_root = legacy_bridge.task_artifact_root(request_id)
            return artifact_root

        def calibrate(
            report_progress: Callable[[int, str], None],
            should_cancel: Callable[[], bool],
        ) -> dict[str, object]:
            report_progress(8, "正在核验棋盘格图片来源。")
            snapshots: list[Path] = []
            try:
                for index, grant_id in enumerate(request.source_grant_ids, start=1):
                    if should_cancel():
                        raise VideoServiceError("CALIBRATION_CANCELLED", "棋盘格标定已取消，未保存设备档案。")
                    snapshot, _grant = app.state.media_grants.materialize_grant(
                        grant_id,
                        task_workspace() / "authorized-calibration-images",
                        {"image"},
                    )
                    snapshots.append(snapshot)
                    report_progress(8 + int(index / len(request.source_grant_ids) * 42), "正在读取棋盘格角点。")
                if should_cancel():
                    raise VideoServiceError("CALIBRATION_CANCELLED", "棋盘格标定已取消，未保存设备档案。")
                report_progress(55, "正在计算相机内参与畸变参数。")
                profile, result = calibrate_checkerboard_images(
                    snapshots,
                    device_label=request.device_label,
                    board_columns=request.board_columns,
                    board_rows=request.board_rows,
                    square_size_mm=request.square_size_mm,
                    field_of_view_degrees=request.field_of_view_degrees,
                    illumination_profile=request.illumination_profile,
                    optical_metadata_source=request.optical_metadata_source,
                )
                if should_cancel():
                    raise VideoServiceError("CALIBRATION_CANCELLED", "棋盘格标定已取消，未保存设备档案。")
                report_progress(88, "正在保存本机设备标定档案。")
                saved = app.state.calibration_profiles.save(profile.__dict__)
                report_progress(96, "设备标定档案已完成本机校验。")
                return {"profile": saved.public_dict(), **result}
            finally:
                for snapshot in snapshots:
                    snapshot.unlink(missing_ok=True)

        task = app.state.tasks.start(
            "calibration",
            calibrate,
            trace={"request_id": request_id},
            discard=lambda: legacy_bridge.discard_task_artifacts(artifact_root)
            if artifact_root is not None
            else None,
            resource_class="cpu_only",
            dedupe_key=analysis_dedupe_key(
                "calibration",
                request.device_label,
                str(request.board_columns),
                str(request.board_rows),
                *(grant.fingerprint for grant in grants),
            ),
        )
        return app.state.tasks.snapshot(task)

    @app.post("/api/v1/video/inspect", response_model=VideoInspectResponse)
    def inspect_local_video(request: VideoInspectRequest, _token: None = Depends(local_only)) -> dict[str, object]:
        try:
            grant = app.state.media_grants.resolve_grant(request.source_grant_id)
            source = grant.path
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "本地视频授权无效、已过期或文件已移动。",
                    "retryable": True,
                },
            ) from exc
        if grant.media_kind != "video":
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.UNSUPPORTED_MEDIA,
                    "message": "所选资料不是受支持的本地检查视频。",
                    "retryable": False,
                },
            )
        try:
            inspection = inspect_video(
                source,
                request.sample_count,
                calibration_store=app.state.calibration_profiles,
                calibration_profile_id=request.calibration_profile_id,
            )
            app.state.video_sessions.register(
                inspection,
                source_grant_id=grant.grant_id,
                source_fingerprint=grant.fingerprint,
            )
            return inspection
        except (VideoServiceError, CalibrationError) as exc:
            retryable = bool(getattr(exc, "retryable", False))
            raise HTTPException(
                status_code=503 if retryable else 422,
                detail={"code": exc.code, "message": public_message(exc.message), "retryable": retryable},
            ) from exc

    @app.get("/api/v1/capabilities/reconstruction", response_model=ReconstructionCapabilityResponse)
    def reconstruction_capability(_token: None = Depends(local_only)) -> ReconstructionCapabilityResponse:
        dense = dense_model_capability()
        return ReconstructionCapabilityResponse(
            dense_research_state=dense["state"],
            dense_research_message=dense["message"],
            mesh_enabled=dense["mesh_enabled"],
        )

    @app.post("/api/v1/reconstruction/relative-frame-evidence", response_model=RelativeFrameEvidenceResponse)
    def issue_relative_frame_evidence(request: RelativeFrameEvidenceRequest, _token: None = Depends(local_only)) -> dict[str, object]:
        """Seal a source-bound video window for an external relative candidate."""
        try:
            session = app.state.video_sessions.resolve_session(request.video_session_id)
            grant = app.state.media_grants.resolve_grant(session.source_grant_id)
        except VideoServiceError as exc:
            raise HTTPException(status_code=422, detail={"code": exc.code, "message": public_message(exc.message), "retryable": exc.retryable}) from exc
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(status_code=422, detail={"code": ApiErrorCode.INVALID_LOCAL_FILE, "message": "视频授权已过期或源文件发生变化，请重新导入视频。", "retryable": True}) from exc
        if grant.media_kind != "video" or grant.fingerprint.lower() != session.source_fingerprint:
            raise HTTPException(status_code=422, detail={"code": "VIDEO_SOURCE_CHANGED", "message": "视频来源已变化，请重新导入视频后再生成候选帧证据。", "retryable": True})
        if session.reconstruction_quality.get("state") == "not_reconstructable":
            raise HTTPException(status_code=422, detail={"code": "RECONSTRUCTION_QUALITY_INSUFFICIENT", "message": str(session.reconstruction_quality.get("message") or "视频质量不足，未生成候选帧证据。"), "retryable": False})
        request_id = uuid4().hex
        workspace = legacy_bridge.task_artifact_root(request_id)
        snapshot: Path | None = None
        try:
            snapshot, verified = app.state.media_grants.materialize_grant(session.source_grant_id, workspace / "authorized-input", {"video"})
            if verified.fingerprint.lower() != session.source_fingerprint:
                raise VideoServiceError("VIDEO_SOURCE_CHANGED", "视频来源已变化，请重新导入视频后再生成候选帧证据。", retryable=True)
            manifest = extract_relative_research_frame_manifest(snapshot, source_video_sha256=session.source_fingerprint, calibration=session.calibration, frame_count_requested=request.frame_count)
            evidence = app.state.relative_frame_evidence.issue_from_verified_video(video_session_id=session.session_id, source_video_sha256=session.source_fingerprint, reconstruction_quality=session.reconstruction_quality, calibration=session.calibration, frame_manifest=manifest)
            return {"evidence_id": evidence["evidence_id"], "source_video_sha256": evidence["source_video_sha256"], "frame_count": len(evidence["frame_manifest"]["frames"]), "metric_scale_available": False, "clinical_scope": "relative_geometry_research_only_no_mesh_or_measurement", "notice": "本地视频服务已签发连续帧证据，仅供相对深度/位姿研究候选使用，不代表毫米尺寸、患者网格或诊断。"}
        except (VideoServiceError, RelativeFrameEvidenceError) as exc:
            retryable = bool(getattr(exc, "retryable", False))
            raise HTTPException(status_code=503 if retryable else 422, detail={"code": getattr(exc, "code", str(exc)), "message": public_message(str(exc)), "retryable": retryable}) from exc
        finally:
            if snapshot is not None:
                snapshot.unlink(missing_ok=True)
            legacy_bridge.discard_task_artifacts(workspace)

    @app.post("/api/v1/reconstruction/jobs", response_model=AnalysisTaskResponse, status_code=202)
    def start_reconstruction(request: ReconstructionJobRequest, _token: None = Depends(local_only)) -> dict[str, object]:
        """Start a bounded, relative point-cloud job for one verified video."""
        try:
            session = app.state.video_sessions.resolve_session(request.video_session_id)
            grant = app.state.media_grants.resolve_grant(session.source_grant_id)
        except VideoServiceError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": public_message(exc.message), "retryable": exc.retryable},
            ) from exc
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "视频授权已过期或源文件发生变化，请重新导入视频。",
                    "retryable": True,
                },
            ) from exc
        if grant.media_kind != "video" or grant.fingerprint.lower() != session.source_fingerprint:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "VIDEO_SOURCE_CHANGED",
                    "message": "视频来源已变化，请重新导入视频后再尝试三维重建。",
                    "retryable": True,
                },
            )
        quality = session.reconstruction_quality
        if quality.get("state") == "not_reconstructable":
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "RECONSTRUCTION_QUALITY_INSUFFICIENT",
                    "message": str(quality.get("message") or "视频质量不足，未启动相对空间地图任务。"),
                    "retryable": False,
                },
            )
        if request.exam_id:
            try:
                with app.state.case_write_lock:
                    app.state.case_service.assert_video_reconstruction_allowed(
                        request.exam_id, session.source_fingerprint
                    )
            except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
                raise storage_error(exc) from exc

        request_id = uuid4().hex
        artifact_root: Path | None = None

        def task_workspace() -> Path:
            nonlocal artifact_root
            if artifact_root is None:
                artifact_root = legacy_bridge.task_artifact_root(request_id)
            return artifact_root

        def reconstruct(
            report_progress: Callable[[int, str], None],
            should_cancel: Callable[[], bool],
        ) -> dict[str, object]:
            # Re-resolve immediately before reading so expiration or a changed
            # source never becomes a stale reconstruction result. A verified
            # snapshot then closes the time-of-check/time-of-use gap while
            # OpenCV is reading the video.
            current_grant = app.state.media_grants.resolve_grant(session.source_grant_id)
            if current_grant.media_kind != "video" or current_grant.fingerprint.lower() != session.source_fingerprint:
                raise VideoServiceError("VIDEO_SOURCE_CHANGED", "视频来源已变化，请重新导入视频后再尝试三维重建。", retryable=True)
            snapshot: Path | None = None
            try:
                report_progress(12, "正在生成已核验的视频快照。")
                snapshot, _verified_grant = app.state.media_grants.materialize_grant(
                    session.source_grant_id,
                    task_workspace() / "authorized-input",
                    {"video"},
                )
                result = reconstruct_sparse_point_cloud(
                    snapshot,
                    max_frames=request.max_frames,
                    quality_gate=quality,
                    camera_calibration=session.calibration,
                    semantic_screen=lambda frame: legacy_bridge.analyze_geometry_frame(frame),
                    progress=report_progress,
                    should_cancel=should_cancel,
                )
                if request.exam_id:
                    with app.state.case_write_lock:
                        persisted = app.state.case_service.persist_reconstruction(
                            request.exam_id,
                            session.source_fingerprint,
                            result,
                        )
                    result["reconstruction_provenance"] = persisted.pop("reconstruction_provenance")
                    result["persistence"] = persisted
                return result
            finally:
                if snapshot is not None:
                    snapshot.unlink(missing_ok=True)

        task = app.state.tasks.start(
            "reconstruction",
            reconstruct,
            trace={"request_id": request_id},
            discard=lambda: legacy_bridge.discard_task_artifacts(artifact_root)
            if artifact_root is not None
            else None,
            resource_class="cpu_only",
            dedupe_key=analysis_dedupe_key("reconstruction", session.source_fingerprint, str(request.max_frames)),
        )
        return app.state.tasks.snapshot(task)

    @app.post("/api/v1/analysis/image/jobs", response_model=AnalysisTaskResponse, status_code=202)
    def start_image_analysis(request: ImageAnalysisJobRequest, _token: None = Depends(local_only)) -> dict[str, object]:
        try:
            grant = app.state.media_grants.resolve_grant(request.source_grant_id)
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "本地文件授权无效、已过期或文件已移动。",
                    "retryable": True,
                },
            ) from exc
        if grant.media_kind != "image":
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.UNSUPPORTED_MEDIA,
                    "message": "单图 AI 仅接受内镜图片，不能把视频或 PDF 伪装成单图分析。",
                    "retryable": False,
                },
            )
        try:
            grant = app.state.media_grants.lease_for_task(
                request.source_grant_id,
                minimum_lifetime_seconds=30 * 60,
            )
            source = grant.path
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "本地文件授权已失效或资料已变化，请重新选择后再分析。",
                    "retryable": True,
                },
            ) from exc
        exam_id = request.exam_id
        if exam_id:
            try:
                with app.state.case_write_lock:
                    app.state.case_service.assert_image_analysis_allowed(exam_id)
            except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
                raise storage_error(exc) from exc
        request_id = uuid4().hex
        artifact_root: Path | None = None
        legacy_result_holder: dict[str, object] = {}

        def task_workspace() -> Path:
            nonlocal artifact_root
            if artifact_root is None:
                artifact_root = legacy_bridge.task_artifact_root(request_id)
            return artifact_root

        def analyze(report_progress: Callable[[int, str], None]) -> dict[str, object]:
            snapshot: Path | None = None
            try:
                workspace = task_workspace()
                report_progress(15, "正在校验原始影像并准备本地分析。")
                snapshot, _verified_grant = app.state.media_grants.materialize_grant(
                    request.source_grant_id, workspace / "authorized-input", {"image"}
                )
                report_progress(24, "原始影像已核验，正在进入本地三模型流程。")
                legacy_result = legacy_bridge.analyze_image(
                    str(snapshot),
                    use_gpu=request.use_gpu,
                    artifact_root=workspace,
                    progress_callback=report_progress,
                )
            finally:
                if snapshot is not None:
                    snapshot.unlink(missing_ok=True)
            legacy_result_holder["result"] = legacy_result
            return legacy_bridge.normalize_image_result(
                legacy_result,
                request_id,
                str(source),
                exam_id,
            )

        def finalize(normalized: dict[str, object]) -> dict[str, object]:
            if exam_id:
                legacy_result = legacy_result_holder.get("result")
                if not isinstance(legacy_result, dict):
                    raise RuntimeError("本地分析结果在保存前丢失。")
                with app.state.case_write_lock:
                    verified_grant = app.state.media_grants.resolve_grant(request.source_grant_id)
                    normalized["persistence"] = app.state.case_service.persist_image_analysis(
                        exam_id,
                        str(source),
                        legacy_result,
                        expected_source_hash=verified_grant.fingerprint,
                    )
            return normalized

        with app.state.case_write_lock:
            task = app.state.tasks.start(
                "image",
                analyze,
                finalize if exam_id else None,
                trace={"request_id": request_id, "exam_id": exam_id},
                discard=lambda: legacy_bridge.discard_task_artifacts(artifact_root)
                if artifact_root is not None
                else None,
                dedupe_key=analysis_dedupe_key(
                    "image",
                    grant.fingerprint,
                    exam_id or "unbound",
                    "gpu" if request.use_gpu else "cpu",
                ),
            )
        return app.state.tasks.snapshot(task)

    @app.post("/api/v1/analysis/video/jobs", response_model=AnalysisTaskResponse, status_code=202)
    def start_video_analysis(request: VideoAnalysisJobRequest, _token: None = Depends(local_only)) -> dict[str, object]:
        try:
            session = app.state.video_sessions.resolve_session(request.video_session_id)
            grant = app.state.media_grants.resolve_grant(request.source_grant_id)
        except (VideoServiceError, PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": getattr(exc, "code", ApiErrorCode.INVALID_LOCAL_FILE),
                    "message": public_message(getattr(exc, "message", str(exc))),
                    "retryable": bool(getattr(exc, "retryable", True)),
                },
            ) from exc
        if grant.media_kind != "video":
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.UNSUPPORTED_MEDIA,
                    "message": "视频 AI 仅接受已经完成本地检查的视频资料。",
                    "retryable": False,
                },
            )
        if (
            session.source_grant_id != grant.grant_id
            or session.source_fingerprint.lower() != grant.fingerprint.lower()
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "当前视频与已检查的视频会话不一致，已阻止分析。",
                    "retryable": True,
                },
            )
        # A video may be legitimately queued behind another local model task.
        # Keep its existing, fingerprint-checked authorization alive long enough
        # for bounded CPU/GPU processing, without persisting an arbitrary path.
        duration_seconds = max(0, int(session.duration_ms // 1000))
        video_lease_seconds = max(30 * 60, min(6 * 60 * 60 + 30 * 60, duration_seconds * 2 + 30 * 60))
        try:
            grant = app.state.media_grants.lease_for_task(
                request.source_grant_id,
                minimum_lifetime_seconds=video_lease_seconds,
            )
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "本地视频授权已失效或资料已变化，请重新选择后继续分析。",
                    "retryable": True,
                },
            ) from exc
        try:
            with app.state.case_write_lock:
                app.state.case_service.get_case(request.exam_id)
                app.state.case_service.bind_video_source(request.exam_id, grant.fingerprint)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

        source = grant.path
        request_id = uuid4().hex

        def analyze_with_metadata(
            report_progress: Callable[[int, str], None],
            cancelled: Callable[[], bool],
            publish_partial: Callable[[dict[str, object]], None],
        ) -> dict[str, object]:
            return analyze_video_progressively(
                source,
                request_id=request_id,
                exam_id=request.exam_id,
                video_session_id=session.session_id,
                source_fingerprint=grant.fingerprint,
                duration_ms=session.duration_ms,
                fps=session.fps,
                frame_count=session.frame_count,
                use_gpu=request.use_gpu,
                report_progress=report_progress,
                cancelled=cancelled,
                publish_partial=publish_partial,
            )

        def finalize_video(normalized: dict[str, object]) -> dict[str, object]:
            if not isinstance(normalized, dict):
                raise RuntimeError("视频分析结果在保存前丢失。")
            with app.state.case_write_lock:
                verified_grant = app.state.media_grants.resolve_grant(request.source_grant_id)
                normalized["persistence"] = app.state.case_service.persist_video_analysis(
                    request.exam_id,
                    verified_grant.fingerprint,
                    session.session_id,
                    normalized,
                )
            return normalized

        with app.state.case_write_lock:
            task = app.state.tasks.start(
                "video",
                analyze_with_metadata,
                finalize_video,
                trace={"request_id": request_id, "exam_id": request.exam_id},
                dedupe_key=analysis_dedupe_key(
                    "video",
                    grant.fingerprint,
                    request.exam_id,
                    "gpu" if request.use_gpu else "cpu",
                ),
            )
        return app.state.tasks.snapshot(task)

    @app.post("/api/v1/analysis/report-ocr/jobs", response_model=AnalysisTaskResponse, status_code=202)
    def start_ocr_analysis(request: OcrAnalysisJobRequest, _token: None = Depends(local_only)) -> dict[str, object]:
        try:
            grant = app.state.media_grants.resolve_grant(request.source_grant_id)
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "本地文件授权无效、已过期或文件已移动。",
                    "retryable": True,
                },
            ) from exc
        if grant.media_kind == "video":
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.UNSUPPORTED_MEDIA,
                    "message": "报告 OCR 不接受检查视频，请选择报告图片或 PDF。",
                    "retryable": False,
                },
            )
        try:
            grant = app.state.media_grants.lease_for_task(
                request.source_grant_id,
                minimum_lifetime_seconds=30 * 60,
            )
            source = grant.path
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "本地报告授权已失效或资料已变化，请重新选择后继续分析。",
                    "retryable": True,
                },
            ) from exc
        exam_id = request.exam_id
        if exam_id:
            try:
                app.state.case_service.get_case(exam_id)
            except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
                raise storage_error(exc) from exc
        request_id = uuid4().hex
        artifact_root: Path | None = None
        legacy_result_holder: dict[str, object] = {}
        source_fingerprint = grant.fingerprint

        def task_workspace() -> Path:
            nonlocal artifact_root
            if artifact_root is None:
                artifact_root = legacy_bridge.task_artifact_root(request_id)
            return artifact_root

        def analyze(report_progress: Callable[[int, str], None]) -> dict[str, object]:
            workspace = task_workspace()
            if request.mode == "recognize":
                snapshot: Path | None = None
                try:
                    report_progress(15, "正在校验报告文件并准备本地 OCR。")
                    snapshot, _verified_grant = app.state.media_grants.materialize_grant(
                        request.source_grant_id,
                        workspace / "authorized-input",
                        {"image", "report"},
                    )
                    report_progress(34, "正在使用本地 OCR 读取报告文字。")
                    legacy_result = legacy_bridge.recognize_report(
                        str(snapshot),
                        artifact_root=workspace,
                    )
                finally:
                    if snapshot is not None:
                        snapshot.unlink(missing_ok=True)
            else:
                corrected_text = request.corrected_text
                if corrected_text is None:
                    raise RuntimeError("validated reanalysis text is missing")
                report_progress(38, "正在解析人工修订文字并匹配本地规则。")
                legacy_result = legacy_bridge.reanalyze_text(
                    corrected_text,
                    source_path=str(source),
                    artifact_root=workspace,
                )
            legacy_result_holder["result"] = legacy_result
            report_progress(92, "正在整理结构化字段、规则依据和复核建议。")
            return legacy_bridge.normalize_ocr_result(legacy_result, request_id, str(source))

        def finalize(normalized: dict[str, object]) -> dict[str, object]:
            if exam_id:
                legacy_result = legacy_result_holder.get("result")
                if not isinstance(legacy_result, dict):
                    raise RuntimeError("本地 OCR 结果在保存前丢失。")
                with app.state.case_write_lock:
                    expected_source_hash = source_fingerprint
                    if request.mode == "recognize":
                        expected_source_hash = app.state.media_grants.resolve_grant(
                            request.source_grant_id
                        ).fingerprint
                    normalized["persistence"] = app.state.case_service.persist_ocr_analysis(
                        exam_id,
                        str(source),
                        legacy_result,
                        expected_source_hash=expected_source_hash,
                    )
            return normalized

        with app.state.case_write_lock:
            task = app.state.tasks.start(
                "ocr",
                analyze,
                finalize if exam_id else None,
                trace={"request_id": request_id, "exam_id": exam_id},
                discard=lambda: legacy_bridge.discard_task_artifacts(artifact_root)
                if artifact_root is not None
                else None,
                # A text-only reanalysis runs the local rule engine and does
                # not load PaddleOCR, so it can safely remain responsive while
                # the exclusive image/OCR model lane is busy.
                resource_class="cpu_only" if request.mode == "reanalyze" else "exclusive_ai",
                dedupe_key=analysis_dedupe_key(
                    "ocr",
                    request.mode,
                    source_fingerprint,
                    exam_id or "unbound",
                    sha256((request.corrected_text or "").encode("utf-8")).hexdigest()
                    if request.mode == "reanalyze"
                    else "recognize",
                ),
            )
        return app.state.tasks.snapshot(task)

    @app.get("/api/v1/analysis/jobs/{task_id}", response_model=AnalysisTaskResponse)
    def get_analysis_task(
        task_id: str,
        video_frame_cursor: int | None = Query(default=None, ge=0, le=1_000_000),
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        task = app.state.tasks.get(task_id)
        if task is None:
            return task_response(task_id)
        return app.state.tasks.snapshot(task, video_frame_cursor=video_frame_cursor)

    @app.delete("/api/v1/analysis/jobs/{task_id}", response_model=AnalysisTaskResponse)
    def cancel_analysis_task(task_id: str, _token: None = Depends(local_only)) -> dict[str, object]:
        task = app.state.tasks.cancel(task_id)
        if task is None:
            return task_response(task_id)
        return app.state.tasks.snapshot(task)

    def unavailable() -> None:
        raise HTTPException(
            status_code=501,
            detail={
                "code": ApiErrorCode.OPERATION_NOT_AVAILABLE,
                "message": "该兼容接口尚未接入；请使用带任务进度的新本地接口。",
                "retryable": False,
            },
        )

    @app.post("/api/v1/analysis/image", response_model=ImageAnalysisResponse)
    def image_analysis_contract(_request: LocalMediaRequest, _token: None = Depends(local_only)) -> None:
        unavailable()

    @app.post("/api/v1/analysis/report-ocr", response_model=OcrAnalysisResponse)
    def report_ocr_contract(_request: OcrAnalysisRequest, _token: None = Depends(local_only)) -> None:
        unavailable()

    @app.post("/api/v1/cases", response_model=CaseDetail, status_code=201)
    def create_case(request: CaseCreateInput, _token: None = Depends(local_only)) -> dict[str, object]:
        try:
            video_source_hash: str | None = None
            if request.video_session_id:
                session = app.state.video_sessions.resolve_session(request.video_session_id)
                grant = app.state.media_grants.resolve_grant(session.source_grant_id)
                if grant.media_kind != "video" or grant.fingerprint.lower() != session.source_fingerprint:
                    raise VideoServiceError("VIDEO_SOURCE_CHANGED", "检查视频已移动或内容发生变化，请重新导入视频。")
                video_source_hash = session.source_fingerprint
            with app.state.case_write_lock:
                return app.state.case_service.create_case(request, video_source_hash=video_source_hash)
        except VideoServiceError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": public_message(exc.message), "retryable": exc.retryable},
            ) from exc
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "视频授权已过期或源文件发生变化，请重新导入视频。",
                    "retryable": True,
                },
            ) from exc
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.get("/api/v1/cases", response_model=list[CaseSummary])
    def list_cases(_token: None = Depends(local_only)) -> list[dict[str, object]]:
        try:
            return app.state.case_service.list_cases()
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.get("/api/v1/cases/{exam_id}", response_model=CaseDetail)
    def get_case(exam_id: str, _token: None = Depends(local_only)) -> dict[str, object]:
        try:
            return app.state.case_service.get_case(exam_id)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post("/api/v1/cases/{exam_id}/workspace-archive", response_model=CaseDetail)
    def set_case_workspace_archive(
        exam_id: str,
        request: CaseWorkspaceArchiveRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            with app.state.case_write_lock:
                return app.state.case_service.set_workspace_archived(
                    exam_id,
                    request.archived,
                    actor=request.actor,
                )
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post("/api/v1/cases/{exam_id}/media/reauthorize", response_model=HistoricalMediaReauthorizeResponse)
    def reauthorize_case_media(
        exam_id: str,
        request: HistoricalMediaReauthorizeRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            grant = app.state.media_grants.resolve_grant(request.source_grant_id)
            if grant.media_kind != "image":
                raise CaseServiceError("HISTORICAL_MEDIA_TYPE_INVALID", "历史 AI 影像只能重新授权图片文件。")
            return app.state.case_service.verify_historical_image(
                exam_id, grant.fingerprint, grant.path.name
            )
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": ApiErrorCode.INVALID_LOCAL_FILE, "message": "图片授权已失效或文件发生变化，请重新选择。", "retryable": True},
            ) from exc
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post(
        "/api/v1/cases/{exam_id}/video/reauthorize",
        response_model=HistoricalVideoReauthorizeResponse,
    )
    def reauthorize_case_video(
        exam_id: str,
        request: HistoricalVideoReauthorizeRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            grant = app.state.media_grants.resolve_grant(request.source_grant_id)
            if grant.media_kind != "video":
                raise CaseServiceError("HISTORICAL_VIDEO_TYPE_INVALID", "历史视频只能重新授权受支持的视频文件。")
            verified = app.state.case_service.verify_historical_video(exam_id, grant.fingerprint)
            inspection = inspect_video(
                grant.path,
                request.sample_count,
                calibration_store=app.state.calibration_profiles,
                calibration_profile_id=request.calibration_profile_id,
            )
            app.state.video_sessions.register(
                inspection,
                source_grant_id=grant.grant_id,
                source_fingerprint=grant.fingerprint,
            )
            return {
                **inspection,
                "exam_id": exam_id,
                "verified": True,
                "restored_review_count": int(verified["restored_review_count"]),
                "notice": f"已按哈希恢复历史视频阅片会话和 {verified['restored_review_count']} 条医生复核记录；{inspection['notice']}",
            }
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": ApiErrorCode.INVALID_LOCAL_FILE, "message": "视频授权已失效或文件发生变化，请重新选择。", "retryable": True},
            ) from exc
        except (VideoServiceError, CalibrationError) as exc:
            retryable = bool(getattr(exc, "retryable", False))
            raise HTTPException(
                status_code=503 if retryable else 422,
                detail={"code": exc.code, "message": public_message(exc.message), "retryable": retryable},
            ) from exc
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post("/api/v1/cases/{exam_id}/reconstruction-records/restore", response_model=ReconstructionResponse)
    def restore_case_reconstruction(
        exam_id: str,
        request: HistoricalReconstructionRestoreRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            session = app.state.video_sessions.resolve_session(request.video_session_id)
            grant = app.state.media_grants.resolve_grant(session.source_grant_id)
            if grant.media_kind != "video" or grant.fingerprint.lower() != session.source_fingerprint:
                raise VideoServiceError("VIDEO_SOURCE_CHANGED", "检查视频已移动或内容发生变化，请重新导入视频。")
            return app.state.case_service.restore_historical_reconstruction(
                exam_id,
                request.reconstruction_id,
                session.source_fingerprint,
            )
        except VideoServiceError as exc:
            raise HTTPException(status_code=422, detail={"code": exc.code, "message": public_message(exc.message), "retryable": exc.retryable}) from exc
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.put("/api/v1/cases/{exam_id}/review", response_model=DoctorReview)
    def save_case_review(
        exam_id: str,
        review: DoctorReviewSaveRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            with app.state.case_write_lock:
                if app.state.tasks.has_active_case_task(exam_id):
                    raise CaseServiceError(
                        "ANALYSIS_IN_PROGRESS",
                        "当前病例仍有图像或 OCR 任务正在运行，请等待完成或取消后再保存医生复核。",
                        retryable=True,
                    )
                return app.state.case_service.save_doctor_review(exam_id, review)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post(
        "/api/v1/cases/{exam_id}/external-ai/drafts/cache-lookup",
        response_model=ExternalAiDraftCacheLookupResponse,
    )
    def lookup_external_ai_draft_cache(
        exam_id: str,
        request: ExternalAiDraftCacheLookupRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            with app.state.case_write_lock:
                return app.state.case_service.find_cached_external_ai_draft(exam_id, request)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post(
        "/api/v1/cases/{exam_id}/external-ai/drafts",
        response_model=ExternalAiDraftResponse,
        status_code=201,
    )
    def save_external_ai_draft(
        exam_id: str,
        request: ExternalAiDraftSaveRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            with app.state.case_write_lock:
                return app.state.case_service.record_external_ai_draft(exam_id, request)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post(
        "/api/v1/cases/{exam_id}/external-ai-adoptions",
        response_model=ExternalAiAdoptionResponse,
        status_code=201,
    )
    def save_external_ai_adoption(
        exam_id: str,
        request: ExternalAiAdoptionRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            with app.state.case_write_lock:
                return app.state.case_service.record_external_ai_adoption(exam_id, request)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post("/api/v1/cases/{exam_id}/review/sign", response_model=DoctorReview)
    def sign_case_review(
        exam_id: str,
        request: DoctorReviewSignRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            with app.state.case_write_lock:
                if app.state.tasks.has_active_case_task(exam_id):
                    raise CaseServiceError(
                        "ANALYSIS_IN_PROGRESS",
                        "当前病例仍有图像或 OCR 任务正在运行，请等待完成或取消后再签署。",
                        retryable=True,
                    )
                return app.state.case_service.sign_doctor_review(exam_id, request)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post(
        "/api/v1/cases/{exam_id}/video-keyframe-reviews",
        response_model=VideoKeyframeReview,
        status_code=201,
    )
    def save_video_keyframe_review(
        exam_id: str,
        request: VideoKeyframeReviewSaveRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            session, keyframe = app.state.video_sessions.resolve(request.video_session_id, request.keyframe_id)
            grant = app.state.media_grants.resolve_grant(session.source_grant_id)
            if grant.media_kind != "video" or grant.fingerprint.lower() != session.source_fingerprint:
                raise VideoServiceError("VIDEO_SOURCE_CHANGED", "检查视频已移动或内容发生变化，请重新导入视频。")
            with app.state.case_write_lock:
                app.state.case_service.get_case(exam_id)
                return app.state.case_service.save_video_keyframe_review(
                    exam_id,
                    request,
                    evidence={
                        "keyframe_id": keyframe.keyframe_id,
                        "frame_index": keyframe.frame_index,
                        "timestamp_ms": keyframe.timestamp_ms,
                        "thumbnail_sha256": keyframe.thumbnail_sha256,
                    },
                    video_source_hash=session.source_fingerprint,
                )
        except VideoServiceError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": public_message(exc.message), "retryable": exc.retryable},
            ) from exc
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "视频授权已过期或源文件发生变化，请重新导入视频。",
                    "retryable": True,
                },
            ) from exc
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post(
        "/api/v1/cases/{exam_id}/video-segment-reviews",
        response_model=VideoKeyframeReview,
        status_code=201,
    )
    def save_video_segment_review(
        exam_id: str,
        request: VideoSegmentReviewSaveRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            session = app.state.video_sessions.resolve_session(request.video_session_id)
            grant = app.state.media_grants.resolve_grant(session.source_grant_id)
            if grant.media_kind != "video" or grant.fingerprint.lower() != session.source_fingerprint:
                raise VideoServiceError(
                    "VIDEO_SOURCE_CHANGED",
                    "检查视频已移动或内容发生变化，请重新导入视频。",
                )
            with app.state.case_write_lock:
                app.state.case_service.get_case(exam_id)
                return app.state.case_service.save_video_segment_review(
                    exam_id,
                    request,
                    video_source_hash=session.source_fingerprint,
                )
        except VideoServiceError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": public_message(exc.message), "retryable": exc.retryable},
            ) from exc
        except (PermissionError, FileNotFoundError, OSError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": ApiErrorCode.INVALID_LOCAL_FILE,
                    "message": "本地视频授权已失效，请重新打开已导入原视频。",
                    "retryable": True,
                },
            ) from exc
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.get("/api/v1/training-candidates", response_model=list[TrainingCandidate])
    def list_training_candidates(
        exam_id: str | None = None,
        qc_status: str | None = None,
        _token: None = Depends(local_only),
    ) -> list[dict[str, object]]:
        try:
            return app.state.case_service.list_training_candidates(exam_id=exam_id, qc_status=qc_status)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.put(
        "/api/v1/training-candidates/{candidate_id}/qc",
        response_model=TrainingCandidate,
    )
    def review_training_candidate(
        candidate_id: str,
        request: TrainingCandidateQcRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            with app.state.case_write_lock:
                return app.state.case_service.review_training_candidate(candidate_id, request)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post(
        "/api/v1/training-candidates/exports",
        response_model=TrainingCandidateExportResponse,
        status_code=201,
    )
    def export_training_candidates(
        request: TrainingCandidateExportRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            with app.state.case_write_lock:
                return app.state.case_service.export_training_candidates(request)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post("/api/v1/reports", response_model=ReportResponse)
    def generate_report(request: ReportRequest, _token: None = Depends(local_only)) -> dict[str, object]:
        try:
            with app.state.case_write_lock:
                if app.state.tasks.has_active_case_task(request.exam_id):
                    raise CaseServiceError(
                        "ANALYSIS_IN_PROGRESS",
                        "当前病例仍有图像或 OCR 任务正在运行，请等待完成或取消后再生成报告。",
                        retryable=True,
                    )
                return app.state.case_service.generate_report(request)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.get("/api/v1/reports/{report_id}", response_model=ReportResponse)
    def get_historical_report(report_id: str, _token: None = Depends(local_only)) -> dict[str, object]:
        try:
            return app.state.case_service.get_report_artifact(report_id)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    @app.post("/api/v1/cases/{exam_id}/fusion-confirmations", response_model=FusionConfirmationResponse, status_code=201)
    def confirm_case_fusion(
        exam_id: str,
        request: FusionConfirmationRequest,
        _token: None = Depends(local_only),
    ) -> dict[str, object]:
        try:
            with app.state.case_write_lock:
                if app.state.tasks.has_active_case_task(exam_id):
                    raise CaseServiceError(
                        "ANALYSIS_IN_PROGRESS",
                        "当前病例仍有图像或 OCR 任务正在运行，请等待完成或取消后再确认图文关联。",
                        retryable=True,
                    )
                return app.state.case_service.confirm_fusion(exam_id, request)
        except (CaseServiceError, legacy_bridge.LegacyBridgeError) as exc:
            raise storage_error(exc) from exc

    return app


app = create_app()
