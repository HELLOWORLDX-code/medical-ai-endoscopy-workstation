from __future__ import annotations

from enum import Enum
from pathlib import Path, PureWindowsPath
import re
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator


class ApiErrorCode(str, Enum):
    BACKEND_OFFLINE = "BACKEND_OFFLINE"
    INVALID_LOCAL_TOKEN = "INVALID_LOCAL_TOKEN"
    MODEL_NOT_READY = "MODEL_NOT_READY"
    OCR_NOT_READY = "OCR_NOT_READY"
    OPERATION_NOT_AVAILABLE = "OPERATION_NOT_AVAILABLE"
    INVALID_REQUEST = "INVALID_REQUEST"
    INVALID_LOCAL_FILE = "INVALID_LOCAL_FILE"
    UNSUPPORTED_MEDIA = "UNSUPPORTED_MEDIA"
    ANALYSIS_CANCELLED = "ANALYSIS_CANCELLED"
    RECORD_NOT_FOUND = "RECORD_NOT_FOUND"
    STORAGE_UNAVAILABLE = "STORAGE_UNAVAILABLE"


class RiskLevel(str, Enum):
    LOW = "low"
    REVIEW = "review"
    HIGH = "high"


class ReviewDecision(str, Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    EXCLUDED = "excluded"
    QUALITY_INSUFFICIENT = "quality_insufficient"
    NEEDS_MORE_DATA = "needs_more_data"


class ApiError(BaseModel):
    # Preserved SQLite bindings expose additional fail-closed error codes such
    # as EXAM_INFO_MISMATCH.  Keep them visible rather than turning a valid
    # domain error into a response-validation failure.
    code: str
    message: str
    retryable: bool = False


class ModelStatus(BaseModel):
    name: str
    version: str | None = None
    ready: bool = False
    device: Literal["cpu", "cuda", "unknown"] = "unknown"


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    phase: Literal["contract"] = "contract"
    model_loaded: bool = False
    processing_scope: Literal["local_only"] = "local_only"
    models: list[ModelStatus] = Field(default_factory=list)
    instance_nonce: str | None = None
    data_at_rest_protection: Literal["windows_user_dpapi_v1", "development_plaintext"]
    data_protection_verified: bool


class LocalMediaRequest(BaseModel):
    source_path: str = Field(min_length=1, description="Path explicitly selected by the local user.")
    exam_id: str | None = None
    request_id: str | None = None

    @field_validator("source_path")
    @classmethod
    def require_local_absolute_path(cls, value: str) -> str:
        path = value.strip()
        if not path:
            raise ValueError("未提供本地文件路径。")
        # Windows canonicalization may return a local drive path using the
        # verbatim prefix (\\?\C:\...). Tauri uses that form for archived
        # case media, but the backend should store the ordinary drive path.
        # Verbatim UNC paths remain network paths and are deliberately denied.
        if path.startswith("\\\\?\\"):
            path = path[4:]
            if path.upper().startswith("UNC\\"):
                raise ValueError("仅允许本机磁盘中的绝对文件路径。")
        if "://" in path or path.startswith("\\\\"):
            raise ValueError("仅允许本机磁盘中的绝对文件路径。")
        if not (PureWindowsPath(path).is_absolute() or Path(path).is_absolute()):
            raise ValueError("仅允许绝对文件路径。")
        return path


class MediaGrantRequest(BaseModel):
    source_path: str = Field(min_length=1, description="Path returned by the local desktop file picker.")

    @field_validator("source_path")
    @classmethod
    def require_local_absolute_path(cls, value: str) -> str:
        return LocalMediaRequest.require_local_absolute_path(value)


class MediaGrantResponse(BaseModel):
    grant_id: str
    file_name: str
    media_kind: Literal["image", "report", "video", "document"]
    expires_in_seconds: int = Field(gt=0)


class DocumentExtractRequest(BaseModel):
    source_grant_id: str = Field(min_length=12, max_length=160)


class DocumentExtractResponse(BaseModel):
    file_name: str
    document_kind: Literal["text", "word", "spreadsheet"]
    text: str
    truncated: bool
    character_count: int = Field(ge=0, le=40_000)


class HistoricalMediaReauthorizeRequest(BaseModel):
    source_grant_id: str = Field(min_length=12, max_length=160)


class HistoricalMediaReauthorizeResponse(BaseModel):
    exam_id: str
    media_kind: Literal["image"]
    file_name: str
    verified: Literal[True]
    notice: str = "已核对原始影像完整性；AI结果仅供医生复核参考，不作为独立诊断结论。"


class VideoInspectRequest(BaseModel):
    source_grant_id: str = Field(min_length=12)
    sample_count: int = Field(default=8, ge=3, le=12)
    calibration_profile_id: str | None = Field(default=None, pattern=r"^calibration_[a-z0-9]{8,64}$")


class VideoKeyframeQuality(BaseModel):
    state: Literal["usable", "limited", "not_usable"]
    score: float = Field(ge=0, le=100)
    sharpness: float = Field(ge=0)
    specular_ratio: float = Field(ge=0, le=1)
    reasons: list[str] = Field(default_factory=list, max_length=4)


class VideoKeyframe(BaseModel):
    keyframe_id: str
    frame_index: int = Field(ge=0)
    timestamp_ms: int = Field(ge=0)
    thumbnail_jpeg_base64: str = Field(min_length=1)
    quality: VideoKeyframeQuality


class ReconstructionQuality(BaseModel):
    state: Literal["relative_map_candidate", "relative_map_only", "not_reconstructable"]
    score: float = Field(ge=0, le=100)
    checked_frames: int = Field(ge=1, le=48)
    valid_frames: int = Field(ge=0, le=48)
    sharpness_mean: float = Field(ge=0)
    specular_ratio: float = Field(ge=0, le=1)
    valid_view_ratio: float = Field(ge=0, le=1)
    stable_pair_ratio: float = Field(ge=0, le=1)
    geometric_inlier_ratio: float = Field(ge=0, le=1)
    nonrigid_or_occluded_pair_ratio: float = Field(ge=0, le=1)
    median_motion_px: float = Field(ge=0)
    calibrated_camera: bool = False
    assessment_window: dict[str, Any] | None = None
    reasons: list[str] = Field(default_factory=list, max_length=12)
    message: str = Field(min_length=1, max_length=1000)
    notice: str = Field(min_length=1, max_length=1000)


class CalibrationProfileSummary(BaseModel):
    profile_id: str
    device_label: str
    width: int = Field(gt=0, le=4096)
    height: int = Field(gt=0, le=4096)
    source: Literal["checkerboard", "device_file", "manual"]
    status: Literal["draft", "validated"]
    checkerboard_images: int = Field(ge=0, le=500)
    reprojection_error_px: float | None = Field(default=None, ge=0)
    field_of_view_degrees: float | None = Field(default=None, ge=20, le=220)
    illumination_profile: str = Field(default="unknown", min_length=1, max_length=80)
    optical_metadata_source: Literal["unknown", "manufacturer", "measured", "manual"] = "unknown"
    metric_candidate: bool
    created_at: str
    updated_at: str
    notice: str


class CalibrationMatch(BaseModel):
    state: Literal["uncalibrated", "resolution_mismatch", "profile_not_validated", "matched_validated"]
    profile: CalibrationProfileSummary | None = None
    message: str = Field(min_length=1, max_length=1000)
    notice: str = Field(min_length=1, max_length=1000)


class CalibrationProfileSaveRequest(BaseModel):
    profile_id: str | None = Field(default=None, pattern=r"^calibration_[a-z0-9]{8,64}$")
    device_label: str = Field(min_length=1, max_length=120)
    width: int = Field(ge=160, le=4096)
    height: int = Field(ge=160, le=4096)
    camera_matrix: list[float] = Field(min_length=9, max_length=9)
    distortion_coefficients: list[float] = Field(min_length=4, max_length=14)
    source: Literal["checkerboard", "device_file", "manual"]
    status: Literal["draft", "validated"]
    checkerboard_images: int = Field(default=0, ge=0, le=500)
    reprojection_error_px: float | None = Field(default=None, ge=0)
    field_of_view_degrees: float | None = Field(default=None, ge=20, le=220)
    illumination_profile: str = Field(default="unknown", min_length=1, max_length=80)
    optical_metadata_source: Literal["unknown", "manufacturer", "measured", "manual"] = "unknown"


class CalibrationProfileListResponse(BaseModel):
    profiles: list[CalibrationProfileSummary] = Field(default_factory=list, max_length=100)
    notice: str


class CheckerboardCalibrationJobRequest(BaseModel):
    source_grant_ids: list[str] = Field(min_length=10, max_length=40)
    device_label: str = Field(min_length=1, max_length=120)
    board_columns: int = Field(ge=3, le=20)
    board_rows: int = Field(ge=3, le=20)
    square_size_mm: float = Field(gt=0, le=100)
    field_of_view_degrees: float | None = Field(default=None, ge=20, le=220)
    illumination_profile: str = Field(default="unknown", min_length=1, max_length=80)
    optical_metadata_source: Literal["unknown", "manufacturer", "measured", "manual"] = "unknown"

    @field_validator("source_grant_ids")
    @classmethod
    def require_distinct_grants(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("棋盘格标定图片不能重复选择。")
        return value


class CheckerboardCalibrationResult(BaseModel):
    profile: CalibrationProfileSummary
    input_count: int = Field(ge=10, le=40)
    accepted_count: int = Field(ge=0, le=40)
    rejected: list[dict[str, Any]] = Field(default_factory=list, max_length=40)
    rms_reprojection_error_px: float = Field(ge=0)
    per_view_reprojection_error_px: list[float] = Field(default_factory=list, max_length=40)
    validation_state: Literal["draft", "validated"]
    message: str
    notice: str


class VideoInspectResponse(BaseModel):
    video_session_id: str
    file_name: str
    duration_ms: int = Field(gt=0)
    fps: float = Field(gt=0, le=240)
    frame_count: int = Field(gt=0)
    width: int = Field(gt=0, le=4096)
    height: int = Field(gt=0, le=4096)
    codec: str | None = None
    keyframes: list[VideoKeyframe] = Field(min_length=1, max_length=12)
    reconstruction_quality: ReconstructionQuality
    calibration: CalibrationMatch
    analysis_state: Literal["not_analyzed"] = "not_analyzed"
    notice: str


class RelativeFrameEvidenceRequest(BaseModel):
    video_session_id: str = Field(min_length=12, max_length=120)
    frame_count: int = Field(default=24, ge=24, le=72)


class RelativeFrameEvidenceResponse(BaseModel):
    evidence_id: str = Field(min_length=24, max_length=120)
    source_video_sha256: str = Field(min_length=64, max_length=64)
    frame_count: int = Field(ge=24, le=72)
    metric_scale_available: Literal[False] = False
    clinical_scope: Literal["relative_geometry_research_only_no_mesh_or_measurement"]
    notice: str


class HistoricalVideoReauthorizeRequest(BaseModel):
    source_grant_id: str = Field(min_length=12)
    sample_count: int = Field(default=8, ge=3, le=12)
    calibration_profile_id: str | None = Field(default=None, pattern=r"^calibration_[a-z0-9]{8,64}$")


class HistoricalVideoReauthorizeResponse(VideoInspectResponse):
    exam_id: str
    verified: Literal[True] = True
    restored_review_count: int = Field(ge=0)


class HistoricalReconstructionRestoreRequest(BaseModel):
    video_session_id: str = Field(min_length=12, max_length=120)
    reconstruction_id: str = Field(min_length=12, max_length=120)


class VideoKeyframeReviewSaveRequest(BaseModel):
    video_session_id: str = Field(min_length=12, max_length=120)
    video_ai_run_id: str = Field(min_length=12, max_length=120)
    keyframe_id: str = Field(min_length=12, max_length=120)
    label: Literal["normal", "suspected_polyp", "residue_or_occlusion", "quality_insufficient", "other"]
    decision: Literal["pending", "confirmed", "excluded"]
    note: str = Field(min_length=1, max_length=5000)
    reviewed_by: str = Field(min_length=1, max_length=120)
    training_candidate: bool = False


class VideoSegmentReviewSaveRequest(BaseModel):
    video_session_id: str = Field(min_length=12, max_length=120)
    video_ai_run_id: str = Field(min_length=12, max_length=120)
    segment_id: str = Field(min_length=12, max_length=120)
    label: Literal["normal", "suspected_polyp", "residue_or_occlusion", "quality_insufficient", "other"]
    decision: Literal["pending", "confirmed", "excluded"]
    note: str = Field(min_length=1, max_length=5000)
    reviewed_by: str = Field(min_length=1, max_length=120)
    training_candidate: bool = False


class VideoKeyframeReview(BaseModel):
    keyframe_review_id: str
    exam_id: str
    video_ai_run_id: str
    frame_index: int = Field(ge=0)
    timestamp_ms: int = Field(ge=0)
    label: Literal["normal", "suspected_polyp", "residue_or_occlusion", "quality_insufficient", "other"]
    decision: Literal["pending", "confirmed", "excluded"]
    note: str
    reviewed_by: str
    training_candidate: bool
    reviewed_at: str
    notice: str = "AI结果仅供医生复核参考，不作为独立诊断结论。"


class TrainingCandidate(BaseModel):
    candidate_id: str
    exam_id: str
    source_type: Literal["video_keyframe", "image_review"]
    source_review_id: str
    label: str
    doctor_decision: str
    qc_status: Literal["pending", "approved", "rejected"]
    qc_note: str = ""
    qc_by: str = ""
    qc_at: str = ""
    dataset_version: str = ""
    created_at: str
    notice: str = "训练候选不会自动训练或替换模型，必须经过质控、脱敏和独立验证。"


class TrainingCandidateQcRequest(BaseModel):
    qc_status: Literal["approved", "rejected"]
    qc_note: str = Field(min_length=1, max_length=5000)
    qc_by: str = Field(min_length=1, max_length=120)
    dataset_version: str = Field(default="", max_length=64)


class TrainingCandidateExportRequest(BaseModel):
    dataset_version: str = Field(min_length=1, max_length=64)
    exported_by: str = Field(min_length=1, max_length=120)


class TrainingCandidateExportResponse(BaseModel):
    export_id: str
    dataset_version: str
    candidate_count: int = Field(gt=0)
    file_name: str
    mime_type: Literal["application/json"] = "application/json"
    content_base64: str
    content_sha256: str = Field(min_length=64, max_length=64)
    created_at: str
    notice: str = "该文件仅是已质控训练候选清单，不含患者影像，不会自动训练或替换模型。"


class ReconstructionCapabilityResponse(BaseModel):
    available: Literal[True] = True
    state: Literal["available"] = "available"
    message: str = "可对已授权的连续内镜视频尝试生成非计量相对空间地图；单张图片不会生成三维结果。已标定设备仍需通过后续网格验证。"
    dense_research_state: Literal["unavailable", "research_candidate_local_evidence"] = "unavailable"
    dense_research_message: str = "未安装经几何真值验证的内镜深度/位姿模型；不会生成稠密网格。"
    mesh_enabled: Literal[False] = False


class ReconstructionJobRequest(BaseModel):
    video_session_id: str = Field(min_length=12, max_length=120)
    max_frames: int = Field(default=36, ge=24, le=48)
    exam_id: str | None = Field(default=None, min_length=1, max_length=120)


class ReconstructionPersistence(BaseModel):
    reconstruction_id: str
    exam_id: str
    video_source_hash: str = Field(min_length=64, max_length=64)
    stored: Literal[True] = True
    message: str = "相对空间点云与质量记录已独立写入本地病例库。"


class ReconstructionPoint(BaseModel):
    x: float
    y: float
    z: float
    r: int = Field(ge=0, le=255)
    g: int = Field(ge=0, le=255)
    b: int = Field(ge=0, le=255)
    source_frame_index: int = Field(ge=0)
    source_timestamp_ms: int = Field(ge=0)
    source_pixel_x: float = Field(ge=0)
    source_pixel_y: float = Field(ge=0)


class ReconstructionTrajectoryPoint(BaseModel):
    source_frame_index: int = Field(ge=0)
    source_timestamp_ms: int = Field(ge=0)
    x: float
    y: float
    z: float


class ReconstructionResponse(BaseModel):
    state: Literal["completed"] = "completed"
    point_count: int = Field(ge=180, le=3500)
    accepted_pairs: int = Field(ge=3)
    frame_count_used: int = Field(ge=8, le=48)
    source_window_start_ms: int = Field(ge=0)
    source_window_end_ms: int = Field(gt=0)
    source_frame_indices: list[int] = Field(min_length=4, max_length=48)
    points: list[ReconstructionPoint] = Field(min_length=180, max_length=3500)
    camera_trajectory: list[ReconstructionTrajectoryPoint] = Field(min_length=2, max_length=48)
    calibration_used: bool = False
    metric_scale_available: Literal[False] = False
    mesh_generated: Literal[False] = False
    clinical_scope: Literal["relative_sparse_map_only_no_mesh_or_measurement"] = "relative_sparse_map_only_no_mesh_or_measurement"
    reconstruction_quality: ReconstructionQuality | None = None
    feature_preprocessing: dict[str, Any] | None = None
    semantic_geometry_screen: dict[str, Any] | None = None
    reconstruction_provenance: dict[str, Any] | None = None
    persistence: ReconstructionPersistence | None = None
    notice: str
    quality_message: str


class ImageAnalysisJobRequest(BaseModel):
    source_grant_id: str = Field(min_length=12)
    exam_id: str | None = None
    use_gpu: bool = True


class VideoAnalysisJobRequest(BaseModel):
    source_grant_id: str = Field(min_length=12)
    video_session_id: str = Field(min_length=12, max_length=120)
    exam_id: str = Field(min_length=1, max_length=120)
    use_gpu: bool = True


class OcrAnalysisJobRequest(BaseModel):
    source_grant_id: str = Field(min_length=12)
    exam_id: str | None = None
    mode: Literal["recognize", "reanalyze"] = "recognize"
    corrected_text: str | None = Field(default=None, max_length=20000)

    @model_validator(mode="after")
    def require_text_for_explicit_reanalysis(self) -> "OcrAnalysisJobRequest":
        if self.mode == "reanalyze":
            corrected = (self.corrected_text or "").strip()
            if not corrected:
                raise ValueError("corrected_text is required when mode is reanalyze")
            self.corrected_text = corrected
        elif self.corrected_text is not None:
            raise ValueError("corrected_text is not accepted when mode is recognize")
        return self


class AnalysisPersistence(BaseModel):
    """Local SQLite references created only for a user-selected, bound exam."""

    exam_id: str
    media_id: str | None = None
    ai_run_id: str | None = None
    video_ai_run_id: str | None = None
    ocr_document_id: str | None = None
    source_hash: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")
    stored: bool = True
    message: str = "已写入本地病例库。"


class BoundingBox(BaseModel):
    x: float = Field(ge=0)
    y: float = Field(ge=0)
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class Finding(BaseModel):
    finding_id: str
    label: Literal["疑似息肉区域", "残渣、泡沫或遮挡区域"]
    confidence: float = Field(ge=0, le=1)
    risk_level: RiskLevel
    box: BoundingBox | None = None
    source_models: list[str] = Field(default_factory=list)
    evidence: str | None = None


class ImageAnalysisResponse(BaseModel):
    request_id: str
    exam_id: str | None = None
    status: Literal["completed", "no_clear_finding", "quality_insufficient"]
    findings: list[Finding] = Field(default_factory=list)
    model_versions: list[ModelStatus] = Field(default_factory=list)
    persistence: AnalysisPersistence | None = None
    notice: str = "AI结果仅供医生复核参考，不作为独立诊断结论。"


class VideoFrameAnalysis(BaseModel):
    frame_index: int = Field(ge=0)
    timestamp_ms: int = Field(ge=0)
    status: str
    quality: VideoKeyframeQuality
    findings: list[Finding] = Field(default_factory=list)
    label: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    box: BoundingBox | None = None
    risk_level: RiskLevel | None = None
    evidence_models: list[str] = Field(default_factory=list)
    notice: str = "AI结果仅供医生复核参考，不作为独立诊断结论。"


class VideoFindingSegment(BaseModel):
    segment_id: str
    label: Literal["疑似息肉区域", "残渣、泡沫或遮挡区域"]
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    representative_timestamp_ms: int = Field(ge=0)
    confidence: float = Field(ge=0, le=1)
    risk_level: RiskLevel
    box: BoundingBox | None = None
    source_models: list[str] = Field(default_factory=list)
    frame_count: int = Field(ge=1)


class VideoAnalysisResponse(BaseModel):
    request_id: str
    exam_id: str
    video_session_id: str
    source_fingerprint: str = Field(min_length=64, max_length=64)
    analysis_state: Literal["partial", "completed"]
    duration_ms: int = Field(gt=0)
    target_sample_fps: float = Field(gt=0, le=5)
    total_sample_frames: int = Field(gt=0)
    sampled_frame_count: int = Field(ge=0)
    analyzed_until_ms: int = Field(ge=0)
    frames: list[VideoFrameAnalysis] = Field(default_factory=list)
    segments: list[VideoFindingSegment] = Field(default_factory=list)
    model_versions: list[ModelStatus] = Field(default_factory=list)
    persistence: AnalysisPersistence | None = None
    notice: str = "AI结果仅供医生复核参考，不作为独立诊断结论。"


class VideoAnalysisProgressDelta(VideoAnalysisResponse):
    """Only the frames added after a desktop polling cursor."""

    frame_cursor: int = Field(ge=0)


class OcrAnalysisRequest(LocalMediaRequest):
    corrected_text: str | None = None


class StructuredReport(BaseModel):
    patient_name: str | None = None
    age: str | None = None
    exam_type: str | None = None
    findings_text: str | None = None
    diagnosis_text: str | None = None
    pathology_result: str | None = None
    hp_result: str | None = None
    original_recommendation: str | None = None


class ClinicalFact(BaseModel):
    """Traceable rule-engine fact; extra fields remain forward compatible."""

    model_config = ConfigDict(extra="allow")

    scene: str
    entity: str
    polarity: Literal["positive", "negative", "uncertain"]
    location: str | None = None
    max_size_mm: float | None = Field(default=None, ge=0)
    count: dict[str, Any] = Field(default_factory=dict)
    count_type: str | None = None
    count_value: int | None = Field(default=None, ge=0)
    count_text: str = ""
    count_descriptor: str | None = None
    disposition: str = "未提及"
    pathology_status: Literal[
        "benign", "low_grade", "high_grade", "malignant", "pending", "indeterminate", "none"
    ] = "none"
    pathology_status_label: str = "无病理结果"
    entity_span: list[int] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)


class OcrLineEvidence(BaseModel):
    text: str
    confidence: float | None = Field(default=None, ge=0, le=1)
    box: list[float] = Field(default_factory=list)


class OcrPageEvidence(BaseModel):
    page_number: int = Field(ge=1, le=20)
    source: Literal["paddleocr", "text_layer"]
    text: str
    lines: list[OcrLineEvidence] = Field(default_factory=list)
    preprocessing: dict[str, Any] = Field(default_factory=dict)


class OcrAnalysisResponse(BaseModel):
    request_id: str
    raw_text: str
    source_mode: Literal["recognize", "reanalyze"] = "recognize"
    manual_corrected: bool = False
    text_confidence: float | None = Field(default=None, ge=0, le=1)
    field_confidence: dict[str, float | None] = Field(default_factory=dict)
    ocr_pages: list[OcrPageEvidence] = Field(default_factory=list)
    confidence_gate: dict[str, Any] = Field(default_factory=dict)
    structured: StructuredReport
    matched_rules: list[str] = Field(default_factory=list)
    matched_rule_ids: list[str] = Field(default_factory=list)
    clinical_facts_schema_version: str | None = None
    clinical_facts: list[ClinicalFact] = Field(default_factory=list)
    negated_terms: dict[str, list[str]] = Field(default_factory=dict)
    uncertain_terms: dict[str, list[str]] = Field(default_factory=dict)
    scene_id: str | None = None
    risk_profile: dict[str, Any] = Field(default_factory=dict)
    case_evidence: dict[str, Any] = Field(default_factory=dict)
    advice_sections: dict[str, Any] = Field(default_factory=dict)
    rules_version: str | None = None
    pathology_status: Literal[
        "benign", "low_grade", "high_grade", "malignant", "pending", "indeterminate", "none"
    ] | None = None
    hp_status: Literal["positive", "negative", "uncertain", "not_reported"] = "not_reported"
    risk_level: RiskLevel | None = None
    suggestions: list[str] = Field(default_factory=list)
    persistence: AnalysisPersistence | None = None
    notice: str = "AI结果仅供医生复核参考，不作为独立诊断结论。"


class AnalysisTaskResponse(BaseModel):
    task_id: str
    kind: Literal["image", "video", "ocr", "reconstruction", "calibration"]
    state: Literal["queued", "running", "completed", "failed", "cancelled"]
    progress: int = Field(ge=0, le=100)
    message: str
    result: ImageAnalysisResponse | VideoAnalysisResponse | OcrAnalysisResponse | ReconstructionResponse | CheckerboardCalibrationResult | None = None
    result_delta: VideoAnalysisProgressDelta | None = None
    error: ApiError | None = None


class CaseCreateInput(BaseModel):
    exam_id: str = Field(min_length=1, max_length=120)
    patient_id: str = Field(min_length=1, max_length=120)
    accession_number: str = Field(default="", max_length=120)
    exam_type: str = Field(default="内镜检查", max_length=120)
    exam_time: str = Field(default="", max_length=120)
    actor: str = Field(default="local-user", min_length=1, max_length=120)
    video_session_id: str | None = Field(default=None, min_length=12, max_length=120)

    @field_validator("exam_id")
    @classmethod
    def validate_exam_id(cls, value: str) -> str:
        normalized = value.strip()
        if ".." in normalized or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}", normalized):
            raise ValueError("检查编号只能包含字母、数字、点、下划线和短横线，且不能包含连续两个点。")
        return normalized


class DoctorReviewInput(BaseModel):
    decision: ReviewDecision
    note: str = Field(default="", max_length=5000)
    reviewed_by: str | None = Field(default=None, max_length=120)


class DoctorStructuredLesion(BaseModel):
    location: str = Field(default="", max_length=200)
    count: int | None = Field(default=None, ge=1, le=100)
    max_diameter: str = Field(default="", max_length=100)
    morphology_description: str = Field(
        default="",
        max_length=2000,
        validation_alias=AliasChoices("morphology_description", "morphology", "description"),
    )
    doctor_assessment: str = Field(default="", max_length=2000)
    handling: str = Field(
        default="",
        max_length=2000,
        validation_alias=AliasChoices("handling", "disposition", "action"),
    )


class DoctorReviewSaveRequest(DoctorReviewInput):
    ai_run_id: str | None = Field(default=None, min_length=1, max_length=120)
    ocr_document_id: str | None = Field(default=None, min_length=1, max_length=120)
    lesion_id: str | None = Field(default=None, max_length=120)
    previous_review_id: str | None = Field(default=None, max_length=120)
    conclusion: str = Field(min_length=1, max_length=5000)
    evidence: str = Field(min_length=1, max_length=10000)
    doctor_result: Literal["not_documented", "true_polyp", "false_positive", "no_abnormality", "uncertain"] = (
        "not_documented"
    )
    recommendations: list[str] = Field(
        default_factory=list,
        max_length=20,
        validation_alias=AliasChoices(
            "recommendations", "follow_up_advice", "follow_up_recommendations"
        ),
    )
    disposition_advice: str = Field(
        default="",
        max_length=5000,
        validation_alias=AliasChoices(
            "disposition_advice", "disposition_record", "management_advice"
        ),
    )
    structured_lesions: list[DoctorStructuredLesion] = Field(
        default_factory=list,
        max_length=100,
        validation_alias=AliasChoices("structured_lesions", "lesions"),
    )
    external_ai_draft_ids: list[str] = Field(default_factory=list, max_length=20)
    training_candidate: bool = False

    @field_validator("recommendations")
    @classmethod
    def normalize_recommendations(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for item in value:
            text = str(item or "").strip()
            if len(text) > 2000:
                raise ValueError("每条医生随访建议不能超过 2000 个字符。")
            if text and text not in normalized:
                normalized.append(text)
        return normalized


class ExternalAiSourceBinding(BaseModel):
    source_type: Literal["image_ai", "ocr_document", "video_review_bundle"]
    source_id: str = Field(min_length=1, max_length=160)
    source_hash: str = Field(pattern=r"^[0-9a-fA-F]{64}$")

    @field_validator("source_hash")
    @classmethod
    def normalize_source_hash(cls, value: str) -> str:
        return value.lower()


class _ExternalAiSourceRequest(BaseModel):
    ai_run_id: str | None = Field(default=None, min_length=1, max_length=120)
    source: ExternalAiSourceBinding | None = None

    @model_validator(mode="after")
    def require_exactly_one_source_binding(self) -> "_ExternalAiSourceRequest":
        if (self.ai_run_id is None) == (self.source is None):
            raise ValueError("必须且只能提供 ai_run_id 或 source 证据来源绑定之一。")
        return self


class ExternalAiDraftSaveRequest(_ExternalAiSourceRequest):
    request_id: str = Field(min_length=12, max_length=160)
    provider: Literal["DeepSeek", "通义千问", "智谱 GLM", "OpenAI 兼容服务"]
    model: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9._-]+$")
    purpose: Literal["doctor_report_wording"] = "doctor_report_wording"
    prompt_version: str = Field(default="legacy-v1", min_length=1, max_length=160, pattern=r"^[A-Za-z0-9._-]+$")
    service_identity: str = Field(default="legacy-service", min_length=1, max_length=2048)
    input_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    input_text: str = Field(min_length=1, max_length=12000, exclude=True)
    output_text: str = Field(min_length=1, max_length=24000)
    output_sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")
    actor: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def require_provider_model_pair(self) -> "ExternalAiDraftSaveRequest":
        reviewed_models = {
            "DeepSeek": {"deepseek-v4-flash", "deepseek-v4-pro"},
            "通义千问": {"qwen-flash", "qwen-plus", "qwen-max"},
            "智谱 GLM": {"glm-4.7-flash", "glm-4.5-air", "glm-5.2"},
        }
        allowed = reviewed_models.get(self.provider)
        if allowed is not None and self.model not in allowed:
            raise ValueError("模型与所选云端 AI 服务商不匹配。")
        return self


class ExternalAiDraftResponse(BaseModel):
    draft_id: str
    request_id: str
    exam_id: str
    ai_run_id: str | None = None
    source_type: Literal["image_ai", "ocr_document", "video_review_bundle"] | None = None
    source_id: str | None = None
    source_hash: str | None = None
    provider: str
    model: str
    purpose: str
    prompt_version: str
    service_identity: str
    input_sha256: str
    output_sha256: str
    generated_at: str
    audit_state: Literal["generated"] = "generated"
    notice: str = "云端建议稿已独立保存，尚未成为医生复核结论。"


class ExternalAiDraftCacheLookupRequest(_ExternalAiSourceRequest):
    provider: Literal["DeepSeek", "通义千问", "智谱 GLM", "OpenAI 兼容服务"]
    model: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9._-]+$")
    purpose: Literal["doctor_report_wording"] = "doctor_report_wording"
    prompt_version: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9._-]+$")
    service_identity: str = Field(default="legacy-service", min_length=1, max_length=2048)
    input_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    input_text: str = Field(min_length=1, max_length=12000, exclude=True)


class ExternalAiDraftCacheLookupResponse(BaseModel):
    cache_hit: bool
    draft_id: str | None = None
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    service_identity: str | None = None
    content: str | None = None
    output_sha256: str | None = None
    generated_at: str | None = None
    notice: str


class ExternalAiAdoptionRequest(_ExternalAiSourceRequest):
    draft_id: str = Field(min_length=12, max_length=160)
    decision: Literal["quoted", "rejected"]
    adopted_text_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    actor: str = Field(min_length=1, max_length=120)


class ExternalAiAdoptionResponse(BaseModel):
    adoption_id: str
    draft_id: str
    exam_id: str
    ai_run_id: str | None = None
    source_type: Literal["image_ai", "ocr_document", "video_review_bundle"] | None = None
    source_id: str | None = None
    source_hash: str | None = None
    decision: Literal["quoted", "rejected"]
    adopted_text_sha256: str
    adopted_at: str
    adopted_by: str
    notice: str = "AI 来源与医生引用决定已分别记录；AI结果仅供医生复核参考，不作为独立诊断结论。"


class DoctorReviewSignRequest(BaseModel):
    ai_run_id: str | None = Field(default=None, min_length=1, max_length=120)
    review_id: str = Field(min_length=1, max_length=120)
    signer: str = Field(min_length=1, max_length=120)


class DoctorReview(DoctorReviewInput):
    review_id: str
    ai_run_id: str | None = None
    ocr_document_id: str | None = None
    lesion_id: str | None = None
    revision: int = Field(ge=1)
    sign_status: Literal["draft", "signed"]
    exam_id: str
    reviewed_at: str
    conclusion: str = ""
    evidence: str = ""
    doctor_result: Literal["not_documented", "true_polyp", "false_positive", "no_abnormality", "uncertain"] = (
        "not_documented"
    )
    recommendations: list[str] = Field(default_factory=list)
    disposition_advice: str = ""
    structured_lesions: list[DoctorStructuredLesion] = Field(default_factory=list)


class FusionConfirmationRequest(BaseModel):
    ai_run_id: str = Field(min_length=1, max_length=120)
    ocr_document_id: str = Field(min_length=1, max_length=120)
    confirmed_by: str = Field(min_length=1, max_length=120)


class EvidenceFusionSummary(BaseModel):
    state: Literal["aligned", "mixed", "conflict", "insufficient"]
    risk_level: RiskLevel
    agreements: list[str] = Field(default_factory=list, max_length=8)
    conflicts: list[str] = Field(default_factory=list, max_length=8)
    review_focus: list[str] = Field(default_factory=list, max_length=8)
    missing_information: list[str] = Field(default_factory=list, max_length=8)
    image_concepts: list[Literal["polyp", "obstruction"]] = Field(default_factory=list)
    ocr_concepts: list[
        Literal["polyp", "obstruction", "bleeding_or_ulcer", "inflammation", "tumor_or_pathology"]
    ] = Field(default_factory=list)
    notice: str = "AI结果仅供医生复核参考，不作为独立诊断结论。"


class FusionConfirmationResponse(BaseModel):
    confirmation_id: str
    exam_id: str
    media_id: str
    ai_run_id: str
    ocr_document_id: str
    confirmed_at: str
    confirmed_by: str
    fusion_summary: EvidenceFusionSummary


class CaseSummary(BaseModel):
    exam_id: str
    patient_display_name: str
    exam_type: str | None = None
    exam_date: str | None = None
    status: Literal["pending_analysis", "pending_review", "review_draft", "completed"]
    risk_level: RiskLevel | None = None
    workspace_archived: bool = False


class CaseWorkspaceArchiveRequest(BaseModel):
    archived: bool
    actor: str = Field(default="local-user", min_length=1, max_length=120)


class HistoricalReportSummary(BaseModel):
    report_id: str
    revision: int = Field(ge=1)
    status: Literal["draft", "signed", "corrected", "archived"]
    format: Literal["html", "json", "txt", "pdf", "docx"] | None = None
    review_id: str | None = None
    ai_run_id: str | None = None
    includes_ocr: bool = False
    created_at: str
    integrity_status: Literal["verified", "warning"] = "verified"
    integrity_message: str = ""


class ReconstructionRecordSummary(BaseModel):
    """A case-visible summary of an integrity-checked relative space record."""

    reconstruction_id: str
    video_source_hash: str = Field(min_length=64, max_length=64)
    source_window_start_ms: int = Field(ge=0)
    source_window_end_ms: int = Field(gt=0)
    frame_count_used: int = Field(ge=1)
    accepted_pairs: int = Field(ge=0)
    calibration_used: bool = False
    quality_state: Literal["relative_map_candidate", "relative_map_only"]
    quality_score: float = Field(ge=0, le=100)
    valid_frames: int = Field(ge=0)
    checked_frames: int = Field(ge=0)
    created_at: str
    notice: str = "仅为非计量相对空间记录，不提供毫米测量、器官网格或病灶体积。"


class CaseImageAnalysis(BaseModel):
    """One integrity-checked image AI run retained inside a local case."""

    media_id: str
    ai_run_id: str
    source_hash: str | None = None
    file_name: str
    created_at: str
    analysis: ImageAnalysisResponse
    review: DoctorReview | None = None


class CaseDetail(CaseSummary):
    imported_media_count: int = Field(default=0, ge=0)
    ai_analysis: ImageAnalysisResponse | None = None
    image_analyses: list[CaseImageAnalysis] = Field(default_factory=list)
    video_analysis: VideoAnalysisResponse | None = None
    ocr_analysis: OcrAnalysisResponse | None = None
    review: DoctorReview | None = None
    video_keyframe_reviews: list[VideoKeyframeReview] = Field(default_factory=list)
    reconstruction_records: list[ReconstructionRecordSummary] = Field(default_factory=list)
    training_candidates: list[TrainingCandidate] = Field(default_factory=list)
    reports: list[HistoricalReportSummary] = Field(default_factory=list)
    integrity_notices: list[str] = Field(default_factory=list)


class ReportRequest(BaseModel):
    exam_id: str
    ai_run_id: str | None = Field(default=None, min_length=1, max_length=120)
    review_id: str = Field(min_length=1, max_length=120)
    ocr_document_id: str | None = Field(default=None, max_length=120)
    fusion_confirmation_id: str | None = Field(default=None, max_length=120)
    reconstruction_id: str | None = Field(default=None, max_length=120)
    reconstruction_confirmed: bool = False
    external_ai_draft_id: str | None = Field(default=None, min_length=12, max_length=160)
    format: Literal["html", "json", "txt", "pdf", "docx"] = "pdf"


class ReportResponse(BaseModel):
    exam_id: str
    export_id: str
    report_id: str
    format: Literal["html", "json", "txt", "pdf", "docx"]
    ai_run_id: str | None = None
    review_id: str
    ocr_document_id: str | None = None
    fusion_confirmation_id: str | None = None
    reconstruction_id: str | None = None
    external_ai_draft_id: str | None = None
    file_name: str
    mime_type: str
    content_base64: str
    content_sha256: str = Field(min_length=64, max_length=64)
    preview_html: str
    report_status: str
    generated_at: str
    notice: str = "AI结果仅供医生复核参考，不作为独立诊断结论。"
