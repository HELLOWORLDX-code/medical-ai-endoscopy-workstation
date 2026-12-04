export type LocalApiError = {
  code: string;
  message: string;
  retryable: boolean;
};

export type RiskLevel = "low" | "review" | "high";
export type OcrAnalysisMode = "recognize" | "reanalyze";
export type CaseStatus = "pending_analysis" | "pending_review" | "review_draft" | "completed";
export type ReviewDecision = "pending" | "confirmed" | "excluded" | "quality_insufficient" | "needs_more_data";
export type TaskState = "queued" | "running" | "completed" | "failed" | "cancelled";
export type ModelStatus = { name: string; version?: string; ready: boolean; device: "cpu" | "cuda" | "unknown" };

export type LocalHealth = {
  status: "ok";
  phase: "contract";
  model_loaded: boolean;
  processing_scope: "local_only";
  models: ModelStatus[];
  data_at_rest_protection: "windows_user_dpapi_v1" | "development_plaintext";
  data_protection_verified: boolean;
};

export type LocalBackendStatus = {
  state: "ready" | "starting" | "offline";
  message: string;
  localOnly: boolean;
};

export type LocalFinding = {
  finding_id: string;
  label: "疑似息肉区域" | "残渣、泡沫或遮挡区域";
  confidence: number;
  risk_level: RiskLevel;
  box: { x: number; y: number; width: number; height: number } | null;
  source_models: string[];
  evidence?: string | null;
};

export type AnalysisPersistence = {
  exam_id: string;
  media_id?: string | null;
  ai_run_id?: string | null;
  video_ai_run_id?: string | null;
  ocr_document_id?: string | null;
  source_hash?: string | null;
  stored: boolean;
  message: string;
};

export type ExternalAiEvidenceSource = {
  source_type: "image_ai" | "ocr_document" | "video_review_bundle";
  source_id: string;
  source_hash: string;
};

export type ImageAnalysis = {
  request_id: string;
  exam_id?: string | null;
  status: "completed" | "no_clear_finding" | "quality_insufficient";
  findings: LocalFinding[];
  model_versions: ModelStatus[];
  persistence?: AnalysisPersistence | null;
  notice: string;
};

export type ClinicalFactPolarity = "positive" | "negative" | "uncertain";
export type PathologyStatus = "benign" | "low_grade" | "high_grade" | "malignant" | "pending" | "indeterminate" | "none";
export type HpStatus = "positive" | "negative" | "uncertain" | "not_reported";

export type ClinicalFact = {
  scene: string;
  entity: string;
  polarity: ClinicalFactPolarity;
  location?: string | null;
  max_size_mm?: number | null;
  count?: Record<string, unknown>;
  count_type?: string | null;
  count_value?: number | null;
  count_text?: string;
  count_descriptor?: string | null;
  disposition?: string;
  pathology_status?: PathologyStatus;
  pathology_status_label?: string;
  entity_span?: number[];
  evidence?: { text?: string; span?: number[]; [key: string]: unknown };
  [key: string]: unknown;
};

export type OcrAnalysis = {
  request_id: string;
  raw_text: string;
  source_mode?: OcrAnalysisMode;
  manual_corrected?: boolean;
  text_confidence?: number | null;
  field_confidence?: Record<string, number | null>;
  ocr_pages?: Array<{
    page_number: number;
    source: "paddleocr" | "text_layer";
    text: string;
    lines: Array<{ text: string; confidence?: number | null; box?: number[] }>;
    preprocessing?: Record<string, unknown>;
  }>;
  confidence_gate?: {
    applied?: boolean;
    threshold?: number;
    low_confidence_fields?: string[];
    reason?: string;
    [key: string]: unknown;
  };
  structured: {
    patient_name?: string | null;
    age?: string | null;
    exam_type?: string | null;
    findings_text?: string | null;
    diagnosis_text?: string | null;
    pathology_result?: string | null;
    hp_result?: string | null;
    original_recommendation?: string | null;
  };
  matched_rules: string[];
  matched_rule_ids: string[];
  clinical_facts_schema_version?: string | null;
  clinical_facts?: ClinicalFact[];
  negated_terms?: Record<string, string[]>;
  uncertain_terms?: Record<string, string[]>;
  scene_id?: string | null;
  risk_profile?: { code?: string; level?: string; status?: string; pathology_status?: PathologyStatus; factors?: string[]; structure?: Record<string, unknown>; policy?: { id?: string; version?: string; validation_status?: string; scope_code?: string; scope?: string; source_basis?: string; [key: string]: unknown }; [key: string]: unknown };
  case_evidence?: Record<string, unknown>;
  advice_sections?: { attention?: string[]; medication?: string[]; procedure?: string[]; followup?: string[]; evidence?: string[]; suggestions?: string[]; [key: string]: unknown };
  rules_version?: string | null;
  pathology_status?: PathologyStatus | null;
  hp_status?: HpStatus;
  risk_level?: RiskLevel | null;
  suggestions: string[];
  persistence?: AnalysisPersistence | null;
  notice: string;
};

export type StartOcrAnalysisOptions =
  | { mode: "recognize"; examId?: string }
  | { mode: "reanalyze"; examId?: string; correctedText: string };

export type AnalysisTask = {
  task_id: string;
  kind: "image" | "video" | "ocr" | "reconstruction" | "calibration";
  state: TaskState;
  progress: number;
  message: string;
  result: ImageAnalysis | VideoAnalysis | OcrAnalysis | ReconstructionResult | CheckerboardCalibrationResult | null;
  result_delta?: VideoAnalysisProgressDelta | null;
  error: LocalApiError | null;
};

export type LocalCaseSummary = {
  exam_id: string;
  patient_display_name: string;
  exam_type?: string | null;
  exam_date?: string | null;
  status: CaseStatus;
  risk_level?: RiskLevel | null;
  workspace_archived: boolean;
};

export type HistoricalReportSummary = {
  report_id: string;
  revision: number;
  status: "draft" | "signed" | "corrected" | "archived";
  format?: ReportFormat | null;
  review_id?: string | null;
  ai_run_id?: string | null;
  includes_ocr: boolean;
  created_at: string;
  integrity_status: "verified" | "warning";
  integrity_message: string;
};

export type ReconstructionRecordSummary = {
  reconstruction_id: string;
  video_source_hash: string;
  source_window_start_ms: number;
  source_window_end_ms: number;
  frame_count_used: number;
  accepted_pairs: number;
  calibration_used: boolean;
  quality_state: "relative_map_candidate" | "relative_map_only";
  quality_score: number;
  valid_frames: number;
  checked_frames: number;
  created_at: string;
  notice: string;
};

export type DoctorResult = "not_documented" | "true_polyp" | "false_positive" | "no_abnormality" | "uncertain";

export type DoctorStructuredLesion = {
  location: string;
  count: number | null;
  max_diameter: string;
  morphology_description: string;
  doctor_assessment: string;
  handling: string;
};

export type DoctorReview = {
  review_id: string;
  ai_run_id?: string | null;
  ocr_document_id?: string | null;
  lesion_id?: string | null;
  revision: number;
  sign_status: "draft" | "signed";
  exam_id: string;
  decision: ReviewDecision;
  note: string;
  conclusion: string;
  evidence: string;
  reviewed_by?: string | null;
  reviewed_at: string;
  doctor_result: DoctorResult;
  recommendations: string[];
  disposition_advice: string;
  structured_lesions: DoctorStructuredLesion[];
  external_ai_draft_ids: string[];
};

export type LocalCaseDetail = LocalCaseSummary & {
  imported_media_count: number;
  ai_analysis?: ImageAnalysis | null;
  image_analyses: Array<{
    media_id: string;
    ai_run_id: string;
    source_hash?: string | null;
    file_name: string;
    created_at: string;
    analysis: ImageAnalysis;
    review?: DoctorReview | null;
  }>;
  video_analysis?: VideoAnalysis | null;
  ocr_analysis?: OcrAnalysis | null;
  review?: DoctorReview | null;
  video_keyframe_reviews: VideoKeyframeReview[];
  reconstruction_records: ReconstructionRecordSummary[];
  training_candidates: TrainingCandidate[];
  reports: HistoricalReportSummary[];
  integrity_notices: string[];
};

function normalizeDoctorReview(review?: DoctorReview | null): DoctorReview | null {
  if (!review) return null;
  return {
    ...review,
    recommendations: Array.isArray(review.recommendations) ? review.recommendations : [],
    structured_lesions: Array.isArray(review.structured_lesions) ? review.structured_lesions : [],
    external_ai_draft_ids: Array.isArray(review.external_ai_draft_ids) ? review.external_ai_draft_ids : [],
  };
}

function normalizeLocalCaseDetail(detail: LocalCaseDetail): LocalCaseDetail {
  return {
    ...detail,
    workspace_archived: Boolean(detail.workspace_archived),
    image_analyses: Array.isArray(detail.image_analyses)
      ? detail.image_analyses.map((record) => ({ ...record, review: normalizeDoctorReview(record.review) }))
      : [],
    video_analysis: detail.video_analysis && isVideoAnalysisPayload(detail.video_analysis)
      ? detail.video_analysis
      : null,
    review: normalizeDoctorReview(detail.review),
    video_keyframe_reviews: Array.isArray(detail.video_keyframe_reviews) ? detail.video_keyframe_reviews : [],
    reconstruction_records: Array.isArray(detail.reconstruction_records) ? detail.reconstruction_records : [],
    training_candidates: Array.isArray(detail.training_candidates) ? detail.training_candidates : [],
    reports: Array.isArray(detail.reports) ? detail.reports : [],
    integrity_notices: Array.isArray(detail.integrity_notices) ? detail.integrity_notices : [],
  };
}

function isVideoAnalysisPayload(value: unknown): value is VideoAnalysis {
  return typeof value === "object" && value !== null
    && typeof (value as VideoAnalysis).exam_id === "string"
    && typeof (value as VideoAnalysis).video_session_id === "string"
    && Array.isArray((value as VideoAnalysis).frames)
    && Array.isArray((value as VideoAnalysis).segments);
}

export type CreateCaseInput = {
  exam_id: string;
  patient_id: string;
  accession_number?: string;
  exam_type?: string;
  exam_time?: string;
  actor?: string;
  video_session_id?: string;
};

export type SaveDoctorReviewInput = {
  decision: ReviewDecision;
  note: string;
  reviewed_by: string;
  ai_run_id?: string | null;
  ocr_document_id?: string | null;
  lesion_id?: string | null;
  previous_review_id?: string | null;
  conclusion: string;
  evidence: string;
  doctor_result: DoctorResult;
  recommendations: string[];
  disposition_advice: string;
  structured_lesions: DoctorStructuredLesion[];
  external_ai_draft_ids?: string[];
  training_candidate?: boolean;
};

export type ReportFormat = "html" | "json" | "txt" | "pdf" | "docx";

export type FusionConfirmation = {
  confirmation_id: string;
  exam_id: string;
  media_id: string;
  ai_run_id: string;
  ocr_document_id: string;
  confirmed_at: string;
  confirmed_by: string;
  fusion_summary: EvidenceFusionSummary;
};

export type EvidenceFusionSummary = {
  state: "aligned" | "mixed" | "conflict" | "insufficient";
  risk_level: RiskLevel;
  agreements: string[];
  conflicts: string[];
  review_focus: string[];
  missing_information: string[];
  image_concepts: Array<"polyp" | "obstruction">;
  ocr_concepts: Array<"polyp" | "obstruction" | "bleeding_or_ulcer" | "inflammation" | "tumor_or_pathology">;
  notice: string;
};

export type GeneratedReport = {
  exam_id: string;
  export_id: string;
  report_id: string;
  format: ReportFormat;
  ai_run_id: string | null;
  review_id: string;
  ocr_document_id?: string | null;
  fusion_confirmation_id?: string | null;
  reconstruction_id?: string | null;
  external_ai_draft_id?: string | null;
  file_name: string;
  mime_type: string;
  content_base64: string;
  content_sha256: string;
  preview_html: string;
  report_status: string;
  generated_at: string;
  notice: string;
};

export type ExternalAiAdoption = {
  adoption_id: string;
  draft_id: string;
  exam_id: string;
  ai_run_id: string;
  decision: "quoted" | "rejected";
  adopted_text_sha256: string;
  adopted_at: string;
  adopted_by: string;
};

export type MediaGrant = { grant_id: string; file_name: string; media_kind: "image" | "report" | "video" | "document"; expires_in_seconds: number };
export type ExtractedLocalDocument = {
  file_name: string;
  document_kind: "text" | "word" | "spreadsheet";
  text: string;
  truncated: boolean;
  character_count: number;
};
export type HistoricalMediaAuthorization = { exam_id: string; media_kind: "image"; file_name: string; verified: true; notice: string };

export type VideoKeyframe = {
  keyframe_id: string;
  frame_index: number;
  timestamp_ms: number;
  thumbnail_jpeg_base64: string;
  quality: {
    state: "usable" | "limited" | "not_usable";
    score: number;
    sharpness: number;
    specular_ratio: number;
    reasons: string[];
  };
};

export type ReconstructionQuality = {
  state: "relative_map_candidate" | "relative_map_only" | "not_reconstructable";
  score: number;
  checked_frames: number;
  valid_frames: number;
  sharpness_mean: number;
  specular_ratio: number;
  valid_view_ratio: number;
  stable_pair_ratio: number;
  geometric_inlier_ratio: number;
  nonrigid_or_occluded_pair_ratio: number;
  median_motion_px: number;
  calibrated_camera: boolean;
  assessment_window?: {
    version: string;
    window_start_frame: number;
    window_end_frame: number;
    window_frame_count: number;
    quality_frame_indices: number[];
    quality_frame_count: number;
    notice: string;
  } | null;
  reasons: string[];
  message: string;
  notice: string;
};

export type CalibrationProfileSummary = {
  profile_id: string;
  device_label: string;
  width: number;
  height: number;
  source: "checkerboard" | "device_file" | "manual";
  status: "draft" | "validated";
  checkerboard_images: number;
  reprojection_error_px: number | null;
  field_of_view_degrees: number | null;
  illumination_profile: string;
  optical_metadata_source: "unknown" | "manufacturer" | "measured" | "manual";
  metric_candidate: boolean;
  created_at: string;
  updated_at: string;
  notice: string;
};

export type CalibrationMatch = {
  state: "uncalibrated" | "resolution_mismatch" | "profile_not_validated" | "matched_validated";
  profile: CalibrationProfileSummary | null;
  message: string;
  notice: string;
};

export type CalibrationProfileInput = {
  profile_id?: string;
  device_label: string;
  width: number;
  height: number;
  camera_matrix: number[];
  distortion_coefficients: number[];
  source: "checkerboard" | "device_file" | "manual";
  status: "draft" | "validated";
  checkerboard_images?: number;
  reprojection_error_px?: number | null;
  field_of_view_degrees?: number | null;
  illumination_profile?: string;
  optical_metadata_source?: "unknown" | "manufacturer" | "measured" | "manual";
};

export type CheckerboardCalibrationRequest = {
  source_grant_ids: string[];
  device_label: string;
  board_columns: number;
  board_rows: number;
  square_size_mm: number;
  field_of_view_degrees?: number | null;
  illumination_profile?: string;
  optical_metadata_source?: "unknown" | "manufacturer" | "measured" | "manual";
};

export type CheckerboardCalibrationResult = {
  profile: CalibrationProfileSummary;
  input_count: number;
  accepted_count: number;
  rejected: { index: number; reason: string }[];
  rms_reprojection_error_px: number;
  per_view_reprojection_error_px: number[];
  validation_state: "draft" | "validated";
  message: string;
  notice: string;
};

export type VideoInspection = {
  video_session_id: string;
  file_name: string;
  duration_ms: number;
  fps: number;
  frame_count: number;
  width: number;
  height: number;
  codec: string | null;
  keyframes: VideoKeyframe[];
  reconstruction_quality: ReconstructionQuality;
  calibration: CalibrationMatch;
  analysis_state: "not_analyzed";
  notice: string;
};

export type VideoAnalysisFrame = {
  frame_index: number;
  timestamp_ms: number;
  status: string;
  quality: VideoKeyframe["quality"];
  findings: LocalFinding[];
  label: string | null;
  confidence: number | null;
  box: LocalFinding["box"];
  risk_level: RiskLevel | null;
  evidence_models: string[];
  notice: string;
};

export type VideoFindingSegment = {
  segment_id: string;
  label: "疑似息肉区域" | "残渣、泡沫或遮挡区域";
  start_ms: number;
  end_ms: number;
  representative_timestamp_ms: number;
  confidence: number;
  risk_level: RiskLevel;
  box: LocalFinding["box"];
  source_models: string[];
  frame_count: number;
};

export type VideoAnalysis = {
  request_id: string;
  exam_id: string;
  video_session_id: string;
  source_fingerprint: string;
  analysis_state: "partial" | "completed";
  duration_ms: number;
  target_sample_fps: number;
  total_sample_frames: number;
  sampled_frame_count: number;
  analyzed_until_ms: number;
  frames: VideoAnalysisFrame[];
  segments: VideoFindingSegment[];
  model_versions: ModelStatus[];
  persistence?: AnalysisPersistence | null;
  notice: string;
};

/**
 * A bounded update returned while a video task is still running. `frames`
 * starts at `frame_cursor` in the client-side timeline rather than repeating
 * every already analyzed frame on every poll.
 */
export type VideoAnalysisProgressDelta = Omit<VideoAnalysis, "frames" | "segments"> & {
  frame_cursor: number;
  frames: VideoAnalysisFrame[];
  segments: VideoFindingSegment[];
};

export function isVideoAnalysisProgressDelta(value: unknown): value is VideoAnalysisProgressDelta {
  return isVideoAnalysisPayload(value)
    && Number.isInteger((value as VideoAnalysisProgressDelta).frame_cursor)
    && (value as VideoAnalysisProgressDelta).frame_cursor >= 0;
}

export function mergeVideoAnalysisProgress(
  previous: VideoAnalysis | null,
  delta: VideoAnalysisProgressDelta,
): VideoAnalysis {
  const sameStream = previous
    && previous.request_id === delta.request_id
    && previous.exam_id === delta.exam_id
    && previous.video_session_id === delta.video_session_id
    && previous.source_fingerprint === delta.source_fingerprint;
  const retained = sameStream
    ? previous.frames.slice(0, Math.min(delta.frame_cursor, previous.frames.length))
    : [];
  const frames = [...retained, ...delta.frames];
  const distinctFrames = Array.from(
    new Map(frames.map((frame) => [`${frame.frame_index}:${frame.timestamp_ms}`, frame])).values(),
  ).sort((first, second) => first.timestamp_ms - second.timestamp_ms);
  return {
    ...delta,
    frames: distinctFrames,
    persistence: sameStream ? previous.persistence : delta.persistence,
  };
}

export type HistoricalVideoAuthorization = VideoInspection & {
  exam_id: string;
  verified: true;
  restored_review_count: number;
};

export type VideoKeyframeLabel = "normal" | "suspected_polyp" | "residue_or_occlusion" | "quality_insufficient" | "other";
export type VideoKeyframeDecision = "pending" | "confirmed" | "excluded";

export type VideoKeyframeReview = {
  keyframe_review_id: string;
  exam_id: string;
  video_ai_run_id: string;
  frame_index: number;
  timestamp_ms: number;
  label: VideoKeyframeLabel;
  decision: VideoKeyframeDecision;
  note: string;
  reviewed_by: string;
  training_candidate: boolean;
  reviewed_at: string;
  notice: string;
};

export type SaveVideoKeyframeReviewInput = {
  video_session_id: string;
  video_ai_run_id: string;
  keyframe_id: string;
  label: VideoKeyframeLabel;
  decision: VideoKeyframeDecision;
  note: string;
  reviewed_by: string;
  training_candidate: boolean;
};

export type SaveVideoSegmentReviewInput = Omit<SaveVideoKeyframeReviewInput, "keyframe_id"> & {
  segment_id: string;
};

export type TrainingCandidateQcStatus = "pending" | "approved" | "rejected";

export type TrainingCandidate = {
  candidate_id: string;
  exam_id: string;
  source_type: "video_keyframe" | "image_review";
  source_review_id: string;
  label: string;
  doctor_decision: string;
  qc_status: TrainingCandidateQcStatus;
  qc_note: string;
  qc_by: string;
  qc_at: string;
  dataset_version: string;
  created_at: string;
  notice: string;
};

export type TrainingCandidateExport = {
  export_id: string;
  dataset_version: string;
  candidate_count: number;
  file_name: string;
  mime_type: "application/json";
  content_base64: string;
  content_sha256: string;
  created_at: string;
  notice: string;
};

export type ReconstructionCapability = {
  available: true;
  state: "available";
  message: string;
  dense_research_state: "unavailable" | "research_candidate_local_evidence";
  dense_research_message: string;
  mesh_enabled: false;
};

export type ReconstructionPoint = {
  x: number;
  y: number;
  z: number;
  r: number;
  g: number;
  b: number;
  source_frame_index: number;
  source_timestamp_ms: number;
  source_pixel_x: number;
  source_pixel_y: number;
};

export type ReconstructionTrajectoryPoint = {
  source_frame_index: number;
  source_timestamp_ms: number;
  x: number;
  y: number;
  z: number;
};

export type SemanticGeometryScreen = {
  state: "completed" | "not_requested";
  screened_frame_count: number;
  retained_frame_count: number;
  notice: string;
};

export type GeometryFeaturePreprocessing = {
  state: "view_and_specular_feature_mask_applied" | "not_available";
  input_frame_count: number;
  mean_specular_pixel_ratio?: number;
  mean_masked_feature_pixel_ratio?: number;
  view_mask_states?: string[];
  notice: string;
  limitations?: string[];
};

export type ReconstructionResult = {
  state: "completed";
  point_count: number;
  accepted_pairs: number;
  frame_count_used: number;
  source_window_start_ms: number;
  source_window_end_ms: number;
  source_frame_indices: number[];
  points: ReconstructionPoint[];
  camera_trajectory: ReconstructionTrajectoryPoint[];
  calibration_used?: boolean;
  metric_scale_available?: false;
  mesh_generated?: false;
  clinical_scope?: "relative_sparse_map_only_no_mesh_or_measurement";
  reconstruction_quality?: ReconstructionQuality | null;
  feature_preprocessing?: GeometryFeaturePreprocessing | null;
  semantic_geometry_screen?: SemanticGeometryScreen | null;
  reconstruction_provenance?: Record<string, unknown> | null;
  persistence?: {
    reconstruction_id: string;
    exam_id: string;
    video_source_hash: string;
    stored: true;
    message: string;
  } | null;
  notice: string;
  quality_message: string;
};

type ClientOptions = { token?: string };
type TaskWaitOptions = {
  signal?: AbortSignal;
  pollIntervalMs?: number;
  onProgress?: (task: AnalysisTask) => void;
  videoFrameCursor?: () => number | undefined;
};
type TauriBridgeResponse = { status: number; body: unknown };
type TauriWindow = Window & { __TAURI_INTERNALS__?: unknown };

const LOCAL_API_BASE = "/api/v1";

export class LocalApiClient {
  private readonly token?: string;

  constructor({ token }: ClientOptions = {}) {
    this.token = token;
  }

  health(signal?: AbortSignal): Promise<LocalHealth> {
    return this.request<LocalHealth>("/health", { method: "GET", signal }, false);
  }

  async backendStatus(): Promise<LocalBackendStatus> {
    if (isBrowserAuditRuntime()) {
      try {
        await this.health();
        return {
          state: "ready",
          message: "隔离验收后端已连接。",
          localOnly: true,
        };
      } catch (error) {
        throw toLocalApiError(error, "BACKEND_OFFLINE", "隔离验收后端不可用。");
      }
    }
    if (!isTauriDesktop()) {
      return {
        state: "offline",
        message: "当前浏览器预览未启动桌面本地服务。",
        localOnly: true,
      };
    }
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      return await invoke<LocalBackendStatus>("local_backend_status");
    } catch (error) {
      throw toLocalApiError(error, "BACKEND_OFFLINE", "无法读取本地分析服务状态。");
    }
  }

  async restartBackend(): Promise<LocalBackendStatus> {
    if (!isTauriDesktop()) throw apiError("BACKEND_OFFLINE", "仅 Windows 桌面版可以重新启动本地分析服务。", false);
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      return await invoke<LocalBackendStatus>("restart_local_backend");
    } catch (error) {
      throw toLocalApiError(error, "BACKEND_OFFLINE", "本地分析服务重新启动失败。");
    }
  }

  async openLogDirectory(): Promise<void> {
    if (!isTauriDesktop()) throw apiError("DESKTOP_IO_ERROR", "日志目录仅可在 Windows 桌面版中打开。", false);
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke<void>("open_local_log_directory");
    } catch (error) {
      throw toLocalApiError(error, "DESKTOP_IO_ERROR", "无法打开本地日志目录。请从工作站设置中重试。");
    }
  }

  async createCase(input: CreateCaseInput, signal?: AbortSignal): Promise<LocalCaseDetail> {
    return normalizeLocalCaseDetail(await this.json("/cases", "POST", input, signal));
  }

  async listCases(signal?: AbortSignal): Promise<LocalCaseSummary[]> {
    const cases = await this.request<LocalCaseSummary[]>("/cases", { method: "GET", signal });
    return cases.map((item) => ({ ...item, workspace_archived: Boolean(item.workspace_archived) }));
  }

  async getCase(examId: string, signal?: AbortSignal): Promise<LocalCaseDetail> {
    const detail = await this.request<LocalCaseDetail>(`/cases/${encodeURIComponent(examId)}`, { method: "GET", signal });
    return normalizeLocalCaseDetail(detail);
  }

  async setCaseWorkspaceArchived(examId: string, archived: boolean, signal?: AbortSignal): Promise<LocalCaseDetail> {
    const detail = await this.json<LocalCaseDetail>(
      `/cases/${encodeURIComponent(examId)}/workspace-archive`,
      "POST",
      { archived, actor: "local-user" },
      signal,
    );
    return normalizeLocalCaseDetail(detail);
  }

  reauthorizeHistoricalImage(examId: string, sourceGrantId: string, signal?: AbortSignal): Promise<HistoricalMediaAuthorization> {
    return this.json(`/cases/${encodeURIComponent(examId)}/media/reauthorize`, "POST", { source_grant_id: sourceGrantId }, signal);
  }

  listCalibrationProfiles(signal?: AbortSignal): Promise<{ profiles: CalibrationProfileSummary[]; notice: string }> {
    return this.request("/calibration/profiles", { method: "GET", signal });
  }

  saveCalibrationProfile(payload: CalibrationProfileInput, signal?: AbortSignal): Promise<CalibrationProfileSummary> {
    return this.json("/calibration/profiles", "POST", payload, signal);
  }

  deleteCalibrationProfile(profileId: string, signal?: AbortSignal): Promise<void> {
    return this.request(`/calibration/profiles/${encodeURIComponent(profileId)}`, { method: "DELETE", signal });
  }

  startCheckerboardCalibration(payload: CheckerboardCalibrationRequest, signal?: AbortSignal): Promise<AnalysisTask> {
    return this.json("/calibration/checkerboard/jobs", "POST", payload, signal);
  }

  inspectVideo(sourceGrantId: string, sampleCount = 8, options: { calibrationProfileId?: string } = {}, signal?: AbortSignal): Promise<VideoInspection> {
    return this.json("/video/inspect", "POST", {
      source_grant_id: sourceGrantId,
      sample_count: sampleCount,
      calibration_profile_id: options.calibrationProfileId,
    }, signal);
  }

  reauthorizeHistoricalVideo(examId: string, sourceGrantId: string, sampleCount = 8, signal?: AbortSignal): Promise<HistoricalVideoAuthorization> {
    return this.json(`/cases/${encodeURIComponent(examId)}/video/reauthorize`, "POST", {
      source_grant_id: sourceGrantId,
      sample_count: sampleCount,
    }, signal);
  }

  restoreHistoricalReconstruction(examId: string, videoSessionId: string, reconstructionId: string, signal?: AbortSignal): Promise<ReconstructionResult> {
    return this.json(`/cases/${encodeURIComponent(examId)}/reconstruction-records/restore`, "POST", {
      video_session_id: videoSessionId,
      reconstruction_id: reconstructionId,
    }, signal);
  }

  getReconstructionCapability(signal?: AbortSignal): Promise<ReconstructionCapability> {
    return this.request<ReconstructionCapability>("/capabilities/reconstruction", { method: "GET", signal });
  }

  startReconstruction(videoSessionId: string, options: { maxFrames?: number; examId?: string } = {}, signal?: AbortSignal): Promise<AnalysisTask> {
    return this.json("/reconstruction/jobs", "POST", {
      video_session_id: videoSessionId,
      max_frames: options.maxFrames ?? 36,
      exam_id: options.examId,
    }, signal);
  }

  startImageAnalysis(sourceGrantId: string, options: { examId?: string; useGpu?: boolean } = {}, signal?: AbortSignal): Promise<AnalysisTask> {
    return this.json("/analysis/image/jobs", "POST", {
      source_grant_id: sourceGrantId,
      exam_id: options.examId,
      use_gpu: options.useGpu ?? true,
    }, signal);
  }

  startVideoAnalysis(sourceGrantId: string, videoSessionId: string, examId: string, options: { useGpu?: boolean } = {}, signal?: AbortSignal): Promise<AnalysisTask> {
    return this.json("/analysis/video/jobs", "POST", {
      source_grant_id: sourceGrantId,
      video_session_id: videoSessionId,
      exam_id: examId,
      use_gpu: options.useGpu ?? true,
    }, signal);
  }

  startOcrAnalysis(sourceGrantId: string, options: StartOcrAnalysisOptions, signal?: AbortSignal): Promise<AnalysisTask> {
    if (options.mode === "recognize") {
      return this.json("/analysis/report-ocr/jobs", "POST", {
        source_grant_id: sourceGrantId,
        exam_id: options.examId,
        mode: "recognize",
      }, signal);
    }
    const correctedText = options.correctedText.trim();
    if (!correctedText) {
      return Promise.reject(apiError("INVALID_REQUEST", "根据修订文字分析时，报告文字不能为空。", false));
    }
    return this.json("/analysis/report-ocr/jobs", "POST", {
      source_grant_id: sourceGrantId,
      exam_id: options.examId,
      mode: "reanalyze",
      corrected_text: correctedText,
    }, signal);
  }

  extractLocalDocument(sourceGrantId: string, signal?: AbortSignal): Promise<ExtractedLocalDocument> {
    return this.json("/documents/extract", "POST", { source_grant_id: sourceGrantId }, signal);
  }

  getAnalysisTask(taskId: string, signal?: AbortSignal, videoFrameCursor?: number): Promise<AnalysisTask> {
    const cursor = Number.isInteger(videoFrameCursor) && (videoFrameCursor as number) >= 0
      ? `?video_frame_cursor=${encodeURIComponent(String(videoFrameCursor))}`
      : "";
    return this.request<AnalysisTask>(`/analysis/jobs/${encodeURIComponent(taskId)}${cursor}`, { method: "GET", signal });
  }

  cancelAnalysisTask(taskId: string, signal?: AbortSignal): Promise<AnalysisTask> {
    return this.request<AnalysisTask>(`/analysis/jobs/${encodeURIComponent(taskId)}`, { method: "DELETE", signal });
  }

  async saveDoctorReview(examId: string, input: SaveDoctorReviewInput, signal?: AbortSignal): Promise<DoctorReview> {
    return normalizeDoctorReview(await this.json(`/cases/${encodeURIComponent(examId)}/review`, "PUT", input, signal))!;
  }

  async signDoctorReview(examId: string, aiRunId: string | null, reviewId: string, signer: string, signal?: AbortSignal): Promise<DoctorReview> {
    return normalizeDoctorReview(await this.json(`/cases/${encodeURIComponent(examId)}/review/sign`, "POST", {
      ai_run_id: aiRunId,
      review_id: reviewId,
      signer,
    }, signal))!;
  }

  recordExternalAiAdoption(examId: string, input: { source: ExternalAiEvidenceSource; draftId: string; decision: "quoted" | "rejected"; adoptedTextSha256: string; actor: string }, signal?: AbortSignal): Promise<ExternalAiAdoption> {
    return this.json(`/cases/${encodeURIComponent(examId)}/external-ai-adoptions`, "POST", {
      source: input.source,
      draft_id: input.draftId,
      decision: input.decision,
      adopted_text_sha256: input.adoptedTextSha256,
      actor: input.actor,
    }, signal);
  }

  saveVideoKeyframeReview(examId: string, input: SaveVideoKeyframeReviewInput, signal?: AbortSignal): Promise<VideoKeyframeReview> {
    return this.json(`/cases/${encodeURIComponent(examId)}/video-keyframe-reviews`, "POST", input, signal);
  }

  saveVideoSegmentReview(examId: string, input: SaveVideoSegmentReviewInput, signal?: AbortSignal): Promise<VideoKeyframeReview> {
    return this.json(`/cases/${encodeURIComponent(examId)}/video-segment-reviews`, "POST", input, signal);
  }

  async listTrainingCandidates(options: { examId?: string; qcStatus?: TrainingCandidateQcStatus } = {}, signal?: AbortSignal): Promise<TrainingCandidate[]> {
    const candidates = await this.request<TrainingCandidate[]>("/training-candidates", { method: "GET", signal });
    return candidates.filter((candidate) => (!options.examId || candidate.exam_id === options.examId) && (!options.qcStatus || candidate.qc_status === options.qcStatus));
  }

  reviewTrainingCandidate(candidateId: string, input: { qcStatus: "approved" | "rejected"; qcNote: string; qcBy: string; datasetVersion?: string }, signal?: AbortSignal): Promise<TrainingCandidate> {
    return this.json(`/training-candidates/${encodeURIComponent(candidateId)}/qc`, "PUT", {
      qc_status: input.qcStatus,
      qc_note: input.qcNote,
      qc_by: input.qcBy,
      dataset_version: input.datasetVersion || "",
    }, signal);
  }

  exportTrainingCandidates(datasetVersion: string, exportedBy: string, signal?: AbortSignal): Promise<TrainingCandidateExport> {
    return this.json("/training-candidates/exports", "POST", {
      dataset_version: datasetVersion,
      exported_by: exportedBy,
    }, signal);
  }

  confirmFusion(examId: string, aiRunId: string, ocrDocumentId: string, confirmedBy: string, signal?: AbortSignal): Promise<FusionConfirmation> {
    return this.json(`/cases/${encodeURIComponent(examId)}/fusion-confirmations`, "POST", {
      ai_run_id: aiRunId,
      ocr_document_id: ocrDocumentId,
      confirmed_by: confirmedBy,
    }, signal);
  }

  generateReport(
    examId: string,
    aiRunId: string | null,
    reviewId: string,
    format: ReportFormat,
    ocr?: { ocrDocumentId: string; confirmationId?: string },
    reconstruction?: { id: string; confirmed: boolean },
    externalAiDraftId?: string,
    signal?: AbortSignal,
  ): Promise<GeneratedReport> {
    return this.json("/reports", "POST", {
      exam_id: examId,
      ai_run_id: aiRunId,
      review_id: reviewId,
      format,
      ocr_document_id: ocr?.ocrDocumentId,
      fusion_confirmation_id: ocr?.confirmationId,
      reconstruction_id: reconstruction?.id,
      reconstruction_confirmed: reconstruction?.confirmed ?? false,
      external_ai_draft_id: externalAiDraftId,
    }, signal);
  }

  getReport(reportId: string, signal?: AbortSignal): Promise<GeneratedReport> {
    return this.request<GeneratedReport>(`/reports/${encodeURIComponent(reportId)}`, { method: "GET", signal });
  }

  async waitForTask(taskId: string, { signal, pollIntervalMs = 500, onProgress, videoFrameCursor }: TaskWaitOptions = {}): Promise<AnalysisTask> {
    while (true) {
      const task = await this.getAnalysisTask(taskId, signal, videoFrameCursor?.());
      onProgress?.(task);
      if (["completed", "failed", "cancelled"].includes(task.state)) return task;
      await wait(pollIntervalMs, signal);
    }
  }

  private json<T>(path: string, method: "POST" | "PUT", body: object, signal?: AbortSignal): Promise<T> {
    return this.request<T>(path, { method, body: JSON.stringify(body), signal });
  }

  private async request<T>(path: string, init: RequestInit, needsToken = true): Promise<T> {
    if (isTauriDesktop()) {
      return this.tauriRequest<T>(path, init);
    }
    const headers = new Headers(init.headers);
    if (needsToken && this.token) headers.set("X-Workstation-Token", this.token);
    if (init.body) headers.set("Content-Type", "application/json");
    const response = await fetch(`${LOCAL_API_BASE}${path}`, { ...init, headers });
    if (!response.ok) {
      const payload = await response.json().catch(() => null) as Partial<LocalApiError> | null;
      throw apiError(payload?.code || "BACKEND_OFFLINE", payload?.message || "本地服务请求失败。", Boolean(payload?.retryable));
    }
    return response.json() as Promise<T>;
  }

  private async tauriRequest<T>(path: string, init: RequestInit): Promise<T> {
    if (init.signal?.aborted) throw abortError();
    const method = (init.method || "GET").toUpperCase();
    const body = parseJsonBody(init.body);
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const response = await invoke<TauriBridgeResponse>("local_backend_request", {
        request: { method, path: `${LOCAL_API_BASE}${path}`, body },
      });
      if (init.signal?.aborted) throw abortError();
      if (response.status < 200 || response.status >= 300) {
        const payload = isRecord(response.body) ? response.body as Partial<LocalApiError> : null;
        throw apiError(
          payload?.code || "BACKEND_OFFLINE",
          payload?.message || "本地服务请求失败。",
          Boolean(payload?.retryable),
        );
      }
      return response.body as T;
    } catch (error) {
      if (isLocalApiError(error)) throw error;
      throw toLocalApiError(error, "BACKEND_OFFLINE", "本地分析服务暂时不可用。");
    }
  }
}

export function isTauriDesktop(): boolean {
  return Boolean((window as TauriWindow).__TAURI_INTERNALS__);
}

export function isBrowserAuditRuntime(): boolean {
  return window.location.hostname === "127.0.0.1"
    && new URLSearchParams(window.location.search).get("__workstation_audit") === "1";
}

export function isWorkstationRuntime(): boolean {
  return isTauriDesktop() || isBrowserAuditRuntime();
}

function parseJsonBody(body: BodyInit | null | undefined): object | undefined {
  if (!body) return undefined;
  if (typeof body !== "string") throw apiError("INVALID_REQUEST", "桌面本地服务只接受 JSON 请求。", false);
  try {
    const parsed: unknown = JSON.parse(body);
    if (!isRecord(parsed)) throw new Error("not an object");
    return parsed;
  } catch {
    throw apiError("INVALID_REQUEST", "本地服务请求格式无效。", false);
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function apiError(code: string, message: string, retryable: boolean): Error & LocalApiError {
  return Object.assign(new Error(message), { code, retryable }) as Error & LocalApiError;
}

function isLocalApiError(value: unknown): value is Error & Partial<LocalApiError> {
  return value instanceof Error && "code" in value && typeof (value as { code?: unknown }).code === "string";
}

function toLocalApiError(error: unknown, fallbackCode: string, fallbackMessage: string): Error & LocalApiError {
  if (isRecord(error)) {
    const message = typeof error.message === "string" ? error.message : fallbackMessage;
    return apiError(
      typeof error.code === "string" ? error.code : fallbackCode,
      publicLocalApiMessage(message, fallbackMessage),
      Boolean(error.retryable),
    );
  }
  const message = error instanceof Error ? error.message : fallbackMessage;
  return apiError(fallbackCode, publicLocalApiMessage(message, fallbackMessage), true);
}

function publicLocalApiMessage(message: string, fallbackMessage: string): string {
  if (/(?:UNIQUE|FOREIGN KEY|CHECK|NOT NULL)\s+constraint failed|sqlite|database is locked/i.test(message)) {
    return "本地病例数据写入失败，请刷新病例后重试；若问题持续出现，请查看本机日志。";
  }
  return message.trim() || fallbackMessage;
}

function abortError(): DOMException {
  return new DOMException("操作已取消。", "AbortError");
}

function wait(milliseconds: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError());
      return;
    }
    const timer = window.setTimeout(resolve, milliseconds);
    signal?.addEventListener("abort", () => {
      window.clearTimeout(timer);
      reject(abortError());
    }, { once: true });
  });
}
