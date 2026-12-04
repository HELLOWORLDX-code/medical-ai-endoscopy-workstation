"""Case, review, and local-persistence adapter for the preserved SQLite store.

This module intentionally has no import-time dependency on YOLO, PaddleOCR, or
the legacy SQLite schema.  It reaches the preserved ``ExamStore`` lazily through
``legacy_bridge`` only when an authenticated local API request needs storage.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any, Mapping
from uuid import uuid4

from . import document_export, legacy_bridge
from .evidence_fusion import fuse_verified_evidence
from .public_errors import redact_local_paths
from .schemas import (
    CaseCreateInput,
    DoctorReviewSaveRequest,
    DoctorReviewSignRequest,
    ExternalAiAdoptionRequest,
    ExternalAiDraftCacheLookupRequest,
    ExternalAiDraftSaveRequest,
    FusionConfirmationRequest,
    ReportRequest,
    TrainingCandidateExportRequest,
    TrainingCandidateQcRequest,
    VideoKeyframeReviewSaveRequest,
    VideoSegmentReviewSaveRequest,
)


_REPORT_FORMATS = {"html", "json", "txt", "pdf", "docx"}
_EXPORT_ID = re.compile(r"^export_[0-9a-f]{32}$")
_REPORT_IMAGE_SUFFIXES = {".bmp", ".jpeg", ".jpg", ".png", ".webp"}


class CaseServiceError(RuntimeError):
    """A normalized local-storage error suitable for an HTTP response."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def _json_object(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return dict(decoded) if isinstance(decoded, Mapping) else {}


def _payload_hash(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _external_ai_source_marker(draft_id: object) -> str:
    """Return the visible provenance marker required beside quoted cloud text."""

    return f"【外部AI建议稿：{str(draft_id or '').strip()}】"


_AI_DRAFT_HEADING = re.compile(
    r"^\s*【(?:云端 AI 复核草稿，待医生确认|云端 AI 复核依据，待医生核对|AI 自动预填草稿，待医生确认|AI 自动预填依据，待医生核对)】\s*",
)
_EXTERNAL_AI_AUDIT_BLOCK = re.compile(
    r"(?:\r?\n)*【外部AI建议稿：[^】\r\n]+】[\s\S]*$",
)


def _report_visible_doctor_text(value: object) -> str:
    """Remove AI audit payloads from doctor-facing report prose.

    The complete quote remains immutable in the review evidence and audit
    tables. Formal reports render the cloud summary in its own section, so the
    same machine text must not also appear as doctor-authored evidence.
    """

    text = str(value or "").strip()
    if not text:
        return ""
    text = _EXTERNAL_AI_AUDIT_BLOCK.sub("", text).strip()
    return _AI_DRAFT_HEADING.sub("", text).strip()


def _masked_patient_display(patient_id: object) -> str:
    text = str(patient_id or "").strip()
    if not text:
        return "患者（未提供标识）"
    if len(text) <= 2:
        return "患者 **"
    return f"患者 {text[:1]}{'*' * min(4, len(text) - 1)}{text[-1:]}"


def _risk_level(value: object) -> str | None:
    text = str(value or "").strip().lower()
    if not text:
        return None
    if text in {"high", "高", "高优先", "high_priority_polyp"} or "高" in text:
        return "high"
    if text in {"review", "medium", "中", "中优先", "polyp_review", "medium_priority_polyp"} or "中" in text or "复核" in text:
        return "review"
    if text in {"low", "低", "低优先"} or "低" in text or "no_clear" in text:
        return "low"
    return None


def _latest(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    return items[-1] if items else None


def _review_lineage(
    store: Any,
    exam_id: str,
    review: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Return one review lineage across current and legacy store adapters."""

    root_review_id = str(review.get("root_review_id") or "")
    if root_review_id:
        try:
            return store.list_reviews(exam_id, root_review_id=root_review_id)
        except TypeError as exc:
            if "root_review_id" not in str(exc):
                raise

    reviews = store.list_reviews(exam_id)
    if root_review_id:
        matching = [
            item
            for item in reviews
            if str(item.get("root_review_id") or item.get("review_id") or "") == root_review_id
        ]
        if matching:
            return matching
    elif reviews:
        return reviews

    ai_run_id = str(review.get("ai_run_id") or "")
    if ai_run_id:
        try:
            return store.list_reviews(exam_id, ai_run_id=ai_run_id)
        except TypeError as exc:
            if "ai_run_id" not in str(exc):
                raise
    return [dict(review)]


def _completed_runs(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only immutable successful runs may be presented as an AI result."""

    return [item for item in items if str(item.get("status") or "") == "completed"]


def _completed_video_runs(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only completed video runs may own current doctor-review state."""

    return [item for item in items if str(item.get("analysis_state") or "") == "completed"]


def _verified_ai_result(run: Mapping[str, Any]) -> dict[str, Any]:
    result = _json_object(run.get("result_json"))
    if not result or _payload_hash(result) != str(run.get("result_hash") or "").lower():
        raise CaseServiceError("AI_RESULT_INTEGRITY_FAILED", "AI 原始结果完整性校验失败，已阻止使用。")
    return result


def _verified_video_ai_result(run: Mapping[str, Any]) -> dict[str, Any]:
    result = _json_object(run.get("result_json"))
    if not result or _payload_hash(result) != str(run.get("result_hash") or "").lower():
        raise CaseServiceError(
            "VIDEO_AI_RESULT_INTEGRITY_FAILED",
            "视频 AI 原始结果完整性校验失败，已阻止展示和使用。",
        )
    if str(result.get("exam_id") or "") != str(run.get("exam_id") or ""):
        raise CaseServiceError(
            "VIDEO_AI_RESULT_INTEGRITY_FAILED",
            "视频 AI 原始结果与病例标识不一致，已阻止展示和使用。",
        )
    if str(result.get("source_fingerprint") or "").lower() != str(run.get("video_source_hash") or "").lower():
        raise CaseServiceError(
            "VIDEO_AI_RESULT_INTEGRITY_FAILED",
            "视频 AI 原始结果与视频来源不一致，已阻止展示和使用。",
        )
    return result


def _verified_ocr_result(document: Mapping[str, Any]) -> dict[str, Any]:
    metadata = _json_object(document.get("metadata_json"))
    expected_hash = str(document.get("result_hash") or "").lower()
    if not metadata or not expected_hash or _payload_hash(metadata) != expected_hash:
        raise CaseServiceError("OCR_RESULT_INTEGRITY_FAILED", "OCR 结构化结果完整性校验失败，已阻止展示或生成报告。")
    result = _json_object(metadata.get("analysis_result"))
    if not result:
        raise CaseServiceError("OCR_RESULT_INTEGRITY_FAILED", "OCR 结构化结果缺失，已阻止展示或生成报告。")
    return result


def _verified_review_content(
    review: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    evidence = _json_object(review.get("evidence_json"))
    stored_doctor_clinical = _json_object(review.get("doctor_clinical_json"))
    payload = {
        "exam_id": str(review.get("exam_id") or ""),
        "lesion_id": str(review.get("lesion_id") or ""),
        "ai_run_id": str(review.get("ai_run_id") or ""),
        "reviewer": str(review.get("reviewer") or ""),
        "conclusion": str(review.get("conclusion") or ""),
        "evidence": evidence,
        "sign_status": str(review.get("sign_status") or "draft"),
    }
    if stored_doctor_clinical:
        payload["doctor_clinical"] = stored_doctor_clinical
    if _payload_hash(payload) != str(review.get("content_hash") or "").lower():
        raise CaseServiceError("REVIEW_INTEGRITY_FAILED", "医生复核记录完整性校验失败，已阻止使用。")
    doctor_clinical = stored_doctor_clinical
    if not doctor_clinical:
        # Transitional builds stored these doctor-authored fields inside the
        # already hash-protected evidence JSON. Keep those records readable.
        legacy_keys = (
            "doctor_result",
            "recommendations",
            "follow_up_advice",
            "disposition_advice",
            "disposition_record",
            "structured_lesions",
            "lesions",
        )
        legacy = {key: evidence[key] for key in legacy_keys if key in evidence}
        if legacy:
            doctor_clinical = {
                "doctor_result": str(legacy.get("doctor_result") or "not_documented"),
                "recommendations": list(
                    legacy.get("recommendations") or legacy.get("follow_up_advice") or []
                ),
                "disposition_advice": str(
                    legacy.get("disposition_advice")
                    or legacy.get("disposition_record")
                    or ""
                ),
                "structured_lesions": list(
                    legacy.get("structured_lesions") or legacy.get("lesions") or []
                ),
            }
    return evidence, _normalize_doctor_clinical(doctor_clinical)


def _verified_review_evidence(review: Mapping[str, Any]) -> dict[str, Any]:
    return _verified_review_content(review)[0]


def _verified_doctor_clinical(review: Mapping[str, Any]) -> dict[str, Any]:
    return _verified_review_content(review)[1]


def _normalize_doctor_clinical(value: Mapping[str, Any] | None) -> dict[str, Any]:
    clinical = dict(value or {})
    raw_lesions = clinical.get("structured_lesions")
    if not isinstance(raw_lesions, list):
        raw_lesions = clinical.get("lesions")
    normalized_lesions: list[Any] = []
    for raw_lesion in raw_lesions if isinstance(raw_lesions, list) else []:
        if not isinstance(raw_lesion, Mapping):
            normalized_lesions.append(raw_lesion)
            continue
        lesion = dict(raw_lesion)
        morphology = str(lesion.get("morphology_description") or "").strip()
        if not morphology:
            morphology = str(lesion.get("morphology") or lesion.get("description") or "").strip()
        handling = str(lesion.get("handling") or "").strip()
        if not handling:
            handling = str(lesion.get("disposition") or lesion.get("action") or "").strip()
        doctor_assessment = str(lesion.get("doctor_assessment") or "").strip()
        if not doctor_assessment:
            doctor_assessment = str(
                lesion.get("assessment") or lesion.get("review_result") or lesion.get("医生判断") or ""
            ).strip()
        lesion["morphology_description"] = morphology
        lesion["handling"] = handling
        lesion["doctor_assessment"] = doctor_assessment
        for legacy_key in ("morphology", "description", "disposition", "action", "assessment", "review_result", "医生判断"):
            lesion.pop(legacy_key, None)
        normalized_lesions.append(lesion)

    recommendations = clinical.get("recommendations")
    if not isinstance(recommendations, list):
        recommendations = clinical.get("follow_up_advice")
    clinical["recommendations"] = [
        str(item or "").strip()
        for item in recommendations if str(item or "").strip()
    ] if isinstance(recommendations, list) else []
    clinical["disposition_advice"] = str(
        clinical.get("disposition_advice")
        or clinical.get("disposition_record")
        or clinical.get("management_advice")
        or ""
    ).strip()
    clinical["structured_lesions"] = normalized_lesions
    for legacy_key in (
        "follow_up_advice",
        "disposition_record",
        "management_advice",
        "lesions",
    ):
        clinical.pop(legacy_key, None)
    return clinical


def _doctor_clinical_from_request(request: DoctorReviewSaveRequest) -> dict[str, Any]:
    return _normalize_doctor_clinical({
        "doctor_result": request.doctor_result,
        "recommendations": list(request.recommendations),
        "disposition_advice": request.disposition_advice.strip(),
        "structured_lesions": [
            lesion.model_dump(mode="json") for lesion in request.structured_lesions
        ],
    })


def _require_formal_review_completeness(doctor_clinical: Mapping[str, Any]) -> None:
    doctor_clinical = _normalize_doctor_clinical(doctor_clinical)
    doctor_result = str(doctor_clinical.get("doctor_result") or "").strip()
    if doctor_result not in {"true_polyp", "false_positive", "no_abnormality", "uncertain"}:
        raise CaseServiceError(
            "DOCTOR_RESULT_REQUIRED",
            "签署或生成正式报告前必须明确医生结果：确认息肉、未见明确异常、排除 AI 提示或不确定。",
        )
    recommendations = doctor_clinical.get("recommendations")
    has_recommendation = isinstance(recommendations, list) and any(
        str(item or "").strip() for item in recommendations
    )
    if not has_recommendation and not str(
        doctor_clinical.get("disposition_advice") or ""
    ).strip():
        raise CaseServiceError(
            "RECOMMENDATIONS_REQUIRED",
            "签署或生成正式报告前必须填写至少一条建议或处置意见；如无建议，可明确填写“无”或“不适用”。",
        )
    lesions = doctor_clinical.get("structured_lesions")
    if doctor_result in {"true_polyp", "uncertain"} and (not isinstance(lesions, list) or not lesions):
        raise CaseServiceError(
            "POLYP_REVIEW_INCOMPLETE",
            "确认或不确定息肉时必须填写结构化病灶记录，已阻止签署或正式报告生成。",
        )
    if not isinstance(lesions, list) or not lesions:
        return
    missing: list[str] = []
    for index, lesion in enumerate(lesions, 1):
        if not isinstance(lesion, Mapping):
            missing.append(f"病灶{index}结构")
            continue
        assessment = lesion.get("doctor_assessment")
        if not assessment or (isinstance(assessment, str) and not assessment.strip()):
            missing.append(f"病灶{index}医生判断")
    if missing:
        raise CaseServiceError(
            "POLYP_REVIEW_INCOMPLETE",
            "签署或生成正式报告前必须填写：" + "、".join(missing),
        )


def _require_review_decision_consistency(
    review_evidence: Mapping[str, Any],
    doctor_clinical: Mapping[str, Any],
) -> None:
    """Prevent a signed report from carrying contradictory doctor conclusions."""

    expected_result = {
        "confirmed": "true_polyp",
        "excluded": "false_positive",
    }.get(str(review_evidence.get("decision") or "").strip())
    actual_result = str(doctor_clinical.get("doctor_result") or "").strip()
    if expected_result and actual_result != expected_result and not (
        expected_result == "false_positive" and actual_result == "no_abnormality"
    ):
        raise CaseServiceError(
            "REVIEW_DECISION_CONFLICT",
            "医生复核决定与结构化医生结果不一致，已阻止签署或正式报告生成。",
        )


def _verified_video_keyframe_review(review: Mapping[str, Any]) -> None:
    try:
        payload = {
            "exam_id": str(review.get("exam_id") or ""),
            "video_ai_run_id": str(review.get("video_ai_run_id") or ""),
            "video_source_hash": str(review.get("video_source_hash") or "").lower(),
            "keyframe_id": str(review.get("keyframe_id") or ""),
            "frame_index": int(review.get("frame_index") or 0),
            "timestamp_ms": int(review.get("timestamp_ms") or 0),
            "thumbnail_hash": str(review.get("thumbnail_hash") or "").lower(),
            "label": str(review.get("label") or ""),
            "decision": str(review.get("decision") or ""),
            "note": str(review.get("note") or ""),
            "reviewer": str(review.get("reviewer") or ""),
            "training_candidate": bool(review.get("training_candidate")),
        }
    except (TypeError, ValueError) as exc:
        raise CaseServiceError("VIDEO_REVIEW_INTEGRITY_FAILED", "视频关键帧复核记录格式无效，已阻止展示或使用。") from exc
    if not payload["video_ai_run_id"]:
        legacy_payload = dict(payload)
        legacy_payload.pop("video_ai_run_id")
        if _payload_hash(legacy_payload) == str(review.get("content_hash") or "").lower():
            return
    if _payload_hash(payload) != str(review.get("content_hash") or "").lower():
        raise CaseServiceError("VIDEO_REVIEW_INTEGRITY_FAILED", "视频关键帧复核记录完整性校验失败，已阻止展示或使用。")


def _verified_training_candidate(candidate: Mapping[str, Any]) -> None:
    payload = {
        "exam_id": str(candidate.get("exam_id") or ""),
        "source_type": str(candidate.get("source_type") or ""),
        "source_review_id": str(candidate.get("source_review_id") or ""),
        "source_hash": str(candidate.get("source_hash") or ""),
        "evidence_hash": str(candidate.get("evidence_hash") or ""),
        "label": str(candidate.get("label") or ""),
        "doctor_decision": str(candidate.get("doctor_decision") or ""),
    }
    if not all(payload.values()) or _payload_hash(payload) != str(candidate.get("content_hash") or ""):
        raise CaseServiceError(
            "TRAINING_CANDIDATE_INTEGRITY_FAILED",
            "训练候选记录完整性校验失败，已阻止质控或导出。",
        )


def _verified_report_content(report: Mapping[str, Any]) -> dict[str, Any]:
    content = _json_object(report.get("content_json"))
    if not content or _payload_hash(content) != str(report.get("content_hash") or "").lower():
        raise CaseServiceError("REPORT_INTEGRITY_FAILED", "历史报告数据库记录完整性校验失败，已阻止使用。")
    return content


def _verified_reconstruction_provenance(record: Mapping[str, Any]) -> dict[str, Any]:
    """Return only an intact non-metric relative-map summary for a report."""
    result = _json_object(record.get("result_json"))
    if not result or _payload_hash(result) != str(record.get("result_hash") or "").lower():
        raise CaseServiceError("RECONSTRUCTION_INTEGRITY_FAILED", "空间重建记录完整性校验失败，已阻止用于报告。")
    provenance = result.get("reconstruction_provenance")
    if not isinstance(provenance, Mapping):
        raise CaseServiceError("RECONSTRUCTION_PROVENANCE_MISSING", "空间重建记录缺少可追溯范围说明，已阻止用于报告。")
    source_hash = str(record.get("video_source_hash") or "").lower()
    if (
        str(provenance.get("source_video_sha256") or "").lower() != source_hash
        or bool(provenance.get("metric_scale_available"))
        or bool(provenance.get("mesh_generated"))
        or str(provenance.get("state") or "") != "completed"
    ):
        raise CaseServiceError("RECONSTRUCTION_PROVENANCE_INVALID", "空间重建记录的来源或适用范围无效，已阻止用于报告。")
    return dict(provenance)


def _latest_verified(items: list[dict[str, Any]], verifier: Any) -> dict[str, Any] | None:
    latest = _latest(items)
    if latest is None:
        return None
    try:
        verifier(latest)
    except CaseServiceError:
        return None
    return latest


def _latest_review_for_sources(
    store: Any,
    exam_id: str,
    latest_run: Mapping[str, Any] | None,
    latest_document: Mapping[str, Any] | None,
    latest_video_run: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if latest_run is not None:
        return _latest_verified(
            store.list_reviews(exam_id, ai_run_id=str(latest_run["ai_run_id"])),
            _verified_review_evidence,
        )
    document_id = str(latest_document.get("ocr_document_id") or "") if latest_document else ""
    candidates: list[dict[str, Any]] = []
    for review in store.list_reviews(exam_id):
        if str(review.get("ai_run_id") or ""):
            continue
        try:
            evidence = _verified_review_evidence(review)
        except CaseServiceError:
            continue
        if document_id and str(evidence.get("ocr_document_id") or "") == document_id:
            candidates.append(review)
        elif not document_id and evidence.get("source_type") == "video_keyframe_reviews":
            current_video_run_id = str(
                (latest_video_run or {}).get("video_ai_run_id") or ""
            )
            if (
                current_video_run_id
                and str(evidence.get("video_ai_run_id") or "") == current_video_run_id
            ):
                candidates.append(review)
    return _latest(candidates)


def _verified_video_review_snapshot(
    store: Any,
    exam_id: str,
    expected: object | None = None,
    *,
    video_ai_run_id: str | None = None,
    require_resolved: bool = False,
    require_exact: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    rows: list[dict[str, Any]] = []
    for row in store.list_video_keyframe_reviews(exam_id):
        _verified_video_keyframe_review(row)
        if str(row.get("exam_id") or "") != exam_id:
            raise CaseServiceError("VIDEO_REVIEW_EXAM_MISMATCH", "视频关键帧复核不属于当前病例，已阻止使用。")
        row_run_id = str(row.get("video_ai_run_id") or "")
        if video_ai_run_id and row_run_id != video_ai_run_id:
            continue
        if not video_ai_run_id and not row_run_id:
            continue
        rows.append(dict(row))
    if not rows:
        raise CaseServiceError("VIDEO_REVIEW_NOT_FOUND", "当前病例尚无已保存的视频关键帧复核，不能继续医生确认。")
    source_hashes = {str(row.get("video_source_hash") or "").lower() for row in rows}
    if len(source_hashes) != 1 or not next(iter(source_hashes), ""):
        raise CaseServiceError("VIDEO_SOURCE_MISMATCH", "病例中的视频关键帧复核来源不一致，已阻止合并。")
    if require_resolved and any(str(row.get("decision") or "") == "pending" for row in rows):
        raise CaseServiceError("VIDEO_REVIEW_DECISION_REQUIRED", "仍有视频关键帧处于待确认状态，请完成逐帧复核后再签署或生成报告。")
    binding = [
        {
            "keyframe_review_id": str(row.get("keyframe_review_id") or ""),
            "video_ai_run_id": str(row.get("video_ai_run_id") or ""),
            "content_hash": str(row.get("content_hash") or "").lower(),
            "video_source_hash": str(row.get("video_source_hash") or "").lower(),
        }
        for row in rows
    ]
    binding.sort(key=lambda item: item["keyframe_review_id"])
    if expected is not None:
        expected_rows = [
            {
                "keyframe_review_id": str(item.get("keyframe_review_id") or ""),
                "video_ai_run_id": str(item.get("video_ai_run_id") or ""),
                "content_hash": str(item.get("content_hash") or "").lower(),
                "video_source_hash": str(item.get("video_source_hash") or "").lower(),
            }
            for item in expected
            if isinstance(item, Mapping)
        ] if isinstance(expected, list) else []
        expected_rows.sort(key=lambda item: item["keyframe_review_id"])
        current_by_id = {item["keyframe_review_id"]: item for item in binding}
        expected_matches = bool(expected_rows) and all(
            current_by_id.get(item["keyframe_review_id"]) == item for item in expected_rows
        )
        if not expected_matches or (require_exact and expected_rows != binding):
            raise CaseServiceError(
                "VIDEO_REVIEW_CHANGED",
                "视频关键帧复核事实已发生变化，请重新载入病例并保存新的医生复核草稿。",
            )
    return rows, binding


def _verified_review_source(
    store: Any,
    exam_id: str,
    review: Mapping[str, Any],
    *,
    require_resolved_video: bool = False,
    require_current_video_snapshot: bool = True,
) -> dict[str, Any]:
    if str(review.get("exam_id") or "") != exam_id:
        raise CaseServiceError("EXAM_MISMATCH", "医生复核不属于当前病例，已阻止跨病例使用。")
    evidence = _verified_review_evidence(review)
    ai_run_id = str(review.get("ai_run_id") or "")
    if ai_run_id:
        run = store.get_ai_run(ai_run_id)
        if str(run.get("exam_id") or "") != exam_id:
            raise CaseServiceError("EXAM_MISMATCH", "图像 AI 运行不属于当前病例，已阻止跨病例使用。")
        if require_current_video_snapshot:
            latest_run = _latest(_completed_runs(store.list_ai_runs(exam_id)))
            if latest_run is None or str(latest_run.get("ai_run_id") or "") != ai_run_id:
                raise CaseServiceError("AI_RUN_MISMATCH", "病例已有更新的 AI 运行记录，请刷新病例并重新复核。")
            run = latest_run
        return {
            "source_type": "image_ai",
            "ai_run": run,
            "ai_result": _verified_ai_result(run),
        }
    ocr_document_id = str(evidence.get("ocr_document_id") or "")
    if ocr_document_id:
        document = store.get_ocr_document(ocr_document_id)
        if str(document.get("exam_id") or "") != exam_id:
            raise CaseServiceError("EXAM_MISMATCH", "OCR 原始记录不属于当前病例，已阻止跨病例使用。")
        if require_current_video_snapshot:
            latest_document = _latest(_analyzed_documents(store.list_ocr_documents(exam_id)))
            if (
                latest_document is None
                or str(latest_document.get("ocr_document_id") or "") != ocr_document_id
            ):
                raise CaseServiceError("OCR_DOCUMENT_OUTDATED", "病例已有更新的 OCR 记录，请刷新病例并重新复核。")
        return {
            "source_type": "ocr_document",
            "ocr_document": document,
            "ocr_result": _verified_ocr_result(document),
        }
    if evidence.get("source_type") == "video_keyframe_reviews":
        evidence_video_run_id = str(evidence.get("video_ai_run_id") or "")
        if not evidence_video_run_id:
            raise CaseServiceError("VIDEO_AI_RUN_MISSING", "视频医生复核缺少对应的 AI 运行标识，请重新复核当前视频。")
        if require_current_video_snapshot:
            latest_video_run = _latest(
                _completed_video_runs(store.list_video_ai_runs(exam_id))
            )
            if (
                latest_video_run is None
                or str(latest_video_run.get("video_ai_run_id") or "")
                != evidence_video_run_id
            ):
                raise CaseServiceError(
                    "VIDEO_AI_RUN_MISMATCH",
                    "病例已有更新的视频 AI 运行记录，请刷新病例并重新复核当前视频。",
                )
        rows, binding = _verified_video_review_snapshot(
            store,
            exam_id,
            evidence.get("video_keyframe_reviews"),
            video_ai_run_id=evidence_video_run_id,
            require_resolved=require_resolved_video,
            require_exact=require_current_video_snapshot,
        )
        return {
            "source_type": "video_keyframe_reviews",
            "video_reviews": rows,
            "video_binding": binding,
            "video_source_hash": binding[0]["video_source_hash"],
            "video_ai_run_id": evidence_video_run_id,
        }
    raise CaseServiceError("REVIEW_SOURCE_MISSING", "医生复核缺少可追溯的图像 AI、OCR 或视频关键帧事实。")


def _current_external_ai_source(
    store: Any,
    exam_id: str,
    source_type: str,
) -> dict[str, str]:
    """Return the latest intact evidence snapshot allowed to bind a cloud draft."""

    if source_type == "image_ai":
        run = _latest(_completed_runs(store.list_ai_runs(exam_id)))
        if run is None:
            raise CaseServiceError("AI_RUN_NOT_FOUND", "当前病例没有已完成的图像 AI 运行。")
        _verified_ai_result(run)
        source_id = str(run.get("ai_run_id") or "")
        source_hash = str(run.get("result_hash") or "").lower()
    elif source_type == "ocr_document":
        document = _latest(_analyzed_documents(store.list_ocr_documents(exam_id)))
        if document is None:
            raise CaseServiceError("OCR_DOCUMENT_NOT_ANALYZED", "当前病例没有已完成且可校验的 OCR 报告资料。")
        document = store.get_ocr_document(str(document.get("ocr_document_id") or ""))
        _verified_ocr_result(document)
        source_id = str(document.get("ocr_document_id") or "")
        source_hash = str(document.get("result_hash") or "").lower()
    elif source_type == "video_review_bundle":
        completed_runs = [
            row for row in store.list_video_ai_runs(exam_id)
            if str(row.get("analysis_state") or "") == "completed"
        ]
        run = _latest(completed_runs)
        if run is None:
            raise CaseServiceError("VIDEO_AI_RUN_NOT_FOUND", "当前病例没有已完成的视频 AI 运行。")
        _verified_video_ai_result(run)
        source_id = str(run.get("video_ai_run_id") or "")
        _, binding = _verified_video_review_snapshot(
            store,
            exam_id,
            video_ai_run_id=source_id,
        )
        source_hash = _payload_hash({
            "video_ai_run_id": source_id,
            "video_result_hash": str(run.get("result_hash") or "").lower(),
            "video_keyframe_reviews": binding,
        })
    else:
        raise CaseServiceError("EXTERNAL_AI_SOURCE_TYPE_INVALID", "云端辅助证据来源类型无效。")
    if not source_id or len(source_hash) != 64:
        raise CaseServiceError("EXTERNAL_AI_SOURCE_INTEGRITY_FAILED", "当前病例证据来源缺少完整审计标识。")
    return {
        "source_type": source_type,
        "source_id": source_id,
        "source_hash": source_hash,
    }


def _image_external_ai_source(
    store: Any,
    exam_id: str,
    ai_run_id: str,
) -> dict[str, str]:
    """Resolve one intact image run inside the selected exam, not merely the newest run."""

    run = next(
        (
            item for item in _completed_runs(store.list_ai_runs(exam_id))
            if str(item.get("ai_run_id") or "") == ai_run_id
        ),
        None,
    )
    if run is None:
        raise CaseServiceError("AI_RUN_MISMATCH", "所选图像 AI 运行不属于当前病例，或尚未完成。")
    _verified_ai_result(run)
    source_hash = str(run.get("result_hash") or "").lower()
    if len(source_hash) != 64:
        raise CaseServiceError("EXTERNAL_AI_SOURCE_INTEGRITY_FAILED", "所选图像 AI 结果缺少完整审计标识。")
    return {
        "source_type": "image_ai",
        "source_id": ai_run_id,
        "source_hash": source_hash,
    }


def _resolve_external_ai_request_source(
    store: Any,
    exam_id: str,
    request: Any,
) -> tuple[dict[str, str], bool]:
    """Resolve a legacy image run or a new strict source binding."""

    ai_run_id = str(getattr(request, "ai_run_id", "") or "")
    source_model = getattr(request, "source", None)
    if ai_run_id:
        return _image_external_ai_source(store, exam_id, ai_run_id), True
    if source_model is None:
        raise CaseServiceError("EXTERNAL_AI_SOURCE_MISSING", "云端辅助请求缺少证据来源绑定。")
    requested = {
        "source_type": str(source_model.source_type),
        "source_id": str(source_model.source_id),
        "source_hash": str(source_model.source_hash).lower(),
    }
    current = (
        _image_external_ai_source(store, exam_id, requested["source_id"])
        if requested["source_type"] == "image_ai"
        else _current_external_ai_source(store, exam_id, requested["source_type"])
    )
    if requested != current:
        raise CaseServiceError(
            "EXTERNAL_AI_SOURCE_OUTDATED",
            "云端辅助请求引用的证据已不是当前病例最新完整快照，请刷新病例后重试。",
        )
    return current, False


def _external_ai_source_for_review(
    store: Any,
    exam_id: str,
    review_source: Mapping[str, Any],
) -> dict[str, str]:
    source_type = str(review_source.get("source_type") or "")
    if source_type == "video_keyframe_reviews":
        source_type = "video_review_bundle"
    if source_type == "image_ai":
        expected_id = str(review_source.get("ai_run", {}).get("ai_run_id") or "")
        return _image_external_ai_source(store, exam_id, expected_id)
    current = _current_external_ai_source(store, exam_id, source_type)
    if source_type == "ocr_document":
        expected_id = str(review_source.get("ocr_document", {}).get("ocr_document_id") or "")
    else:
        expected_id = current["source_id"]
    if expected_id and current["source_id"] != expected_id:
        raise CaseServiceError("EXTERNAL_AI_SOURCE_OUTDATED", "医生复核来源已不是当前病例最新证据快照。")
    return current


def _historical_external_ai_source(
    store: Any,
    exam_id: str,
    review_source: Mapping[str, Any],
) -> dict[str, str]:
    source_type = str(review_source.get("source_type") or "")
    if source_type == "image_ai":
        run = review_source.get("ai_run") or {}
        return {
            "source_type": "image_ai",
            "source_id": str(run.get("ai_run_id") or ""),
            "source_hash": str(run.get("result_hash") or "").lower(),
        }
    if source_type == "ocr_document":
        document = review_source.get("ocr_document") or {}
        return {
            "source_type": "ocr_document",
            "source_id": str(document.get("ocr_document_id") or ""),
            "source_hash": str(document.get("result_hash") or "").lower(),
        }
    if source_type == "video_keyframe_reviews":
        video_ai_run_id = str(review_source.get("video_ai_run_id") or "")
        run = store.get_video_ai_run(video_ai_run_id)
        if str(run.get("exam_id") or "") != exam_id:
            raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史视频 AI 运行不属于当前病例。")
        _verified_video_ai_result(run)
        return {
            "source_type": "video_review_bundle",
            "source_id": video_ai_run_id,
            "source_hash": _payload_hash({
                "video_ai_run_id": video_ai_run_id,
                "video_result_hash": str(run.get("result_hash") or "").lower(),
                "video_keyframe_reviews": review_source.get("video_binding") or [],
            }),
        }
    raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史报告引用了无法识别的证据来源。")


def _verified_report_binding(store: Any, report: Mapping[str, Any], expected_report_id: str | None = None) -> dict[str, Any]:
    content = _verified_report_content(report)
    export_id = str(content.get("export_id") or "")
    if export_id and not _EXPORT_ID.fullmatch(export_id):
        raise CaseServiceError("REPORT_ARTIFACT_UNAVAILABLE", "该历史报告缺少可验证的本地导出记录。")
    report_id = str(report.get("report_id") or "")
    exam_id = str(report.get("exam_id") or "")
    ai_run_id = str(content.get("ai_run_id") or "")
    review_id = str(report.get("review_id") or content.get("review_id") or "")
    if (
        (expected_report_id is not None and report_id != expected_report_id)
        or not report_id
        or not exam_id
        or not review_id
        or (not content.get("source_type") and not ai_run_id)
        or str(content.get("review_id") or "") != review_id
        or str(report.get("review_id") or "") != review_id
    ):
        raise CaseServiceError("REPORT_ARTIFACT_UNAVAILABLE", "该历史报告缺少完整的来源与医生复核审计记录。")
    review = store.get_review(review_id)
    if str(review.get("exam_id") or "") != exam_id:
        raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史报告引用的医生复核不属于当前病例。")
    _verified_review_evidence(review)
    source = _verified_review_source(
        store,
        exam_id,
        review,
        require_resolved_video=True,
        require_current_video_snapshot=False,
    )
    source_type = str(content.get("source_type") or ("image_ai" if ai_run_id else ""))
    if source_type != source["source_type"]:
        raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史报告引用的病例来源与医生复核不一致。")
    if source_type == "image_ai":
        run = source["ai_run"]
        media = store.get_media(str(run.get("media_id") or ""))
        if (
            not ai_run_id
            or str(review.get("ai_run_id") or "") != ai_run_id
            or str(content.get("media_id") or "") != str(media.get("media_id") or "")
            or str(content.get("source_hash") or "").lower()
            != str(media.get("source_hash") or "").lower()
        ):
            raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史报告引用的图像 AI 分析或原始媒体与医生复核不一致。")
    if source_type == "ocr_document":
        document = source["ocr_document"]
        if (
            str(content.get("ocr_document_id") or "") != str(document.get("ocr_document_id") or "")
            or str(content.get("ocr_source_hash") or "").lower()
            != str(document.get("source_hash") or "").lower()
            or str(content.get("ocr_extracted_text_hash") or "").lower()
            != str(document.get("extracted_text_hash") or "").lower()
            or str(content.get("ocr_result_hash") or "").lower()
            != str(document.get("result_hash") or "").lower()
        ):
            raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史报告引用的 OCR 事实与医生复核不一致。")
    if source_type == "video_keyframe_reviews":
        stored_video_binding = content.get("video_keyframe_reviews")
        current_by_id = {
            item["keyframe_review_id"]: item for item in source["video_binding"]
        }
        stored_binding_valid = isinstance(stored_video_binding, list) and bool(stored_video_binding) and all(
            isinstance(item, Mapping)
            and current_by_id.get(str(item.get("keyframe_review_id") or "")) == dict(item)
            for item in stored_video_binding
        )
        if (
            str(content.get("video_ai_run_id") or "") != str(source.get("video_ai_run_id") or "")
            or
            str(content.get("video_source_hash") or "").lower() != source["video_source_hash"]
            or not stored_binding_valid
        ):
            raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史报告引用的视频关键帧事实与医生复核不一致。")
    external_draft_id = str(content.get("external_ai_draft_id") or "")
    if external_draft_id:
        review_evidence = _verified_review_evidence(review)
        external_refs = review_evidence.get("external_ai_drafts")
        linked_ids = {
            str(item.get("draft_id") or "")
            for item in external_refs
            if isinstance(item, Mapping) and str(item.get("draft_id") or "")
        } if isinstance(external_refs, list) else set()
        if external_draft_id not in linked_ids:
            raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史报告引用的 AI 建议稿未由对应医生复核明确采纳。")
        draft = store.get_external_ai_draft(external_draft_id)
        external_source = _historical_external_ai_source(store, exam_id, source)
        is_legacy_draft = bool(str(draft.get("ai_run_id") or ""))
        if is_legacy_draft:
            if (
                external_source["source_type"] != "image_ai"
                or str(draft.get("ai_run_id") or "") != external_source["source_id"]
            ):
                raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史报告引用的旧版图像 AI 建议稿与病例来源不一致。")
        elif any(
            str(draft.get(key) or "").lower() != external_source[key].lower()
            for key in ("source_type", "source_id", "source_hash")
        ):
            raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史报告引用的云端建议稿与病例证据快照不一致。")
        source_audit_matches = is_legacy_draft and not content.get("external_ai_source_type")
        source_audit_matches = source_audit_matches or (
            str(content.get("external_ai_source_type") or "") == external_source["source_type"]
            and str(content.get("external_ai_source_id") or "") == external_source["source_id"]
            and str(content.get("external_ai_source_hash") or "").lower() == external_source["source_hash"]
        )
        if (
            not source_audit_matches
            or str(content.get("external_ai_output_sha256") or "").lower()
            != str(draft.get("output_hash") or "").lower()
        ):
            raise CaseServiceError("REPORT_BINDING_MISMATCH", "历史报告中的云端建议稿审计字段不完整或已不一致。")
        if is_legacy_draft:
            store.validate_external_ai_review_links(
                exam_id,
                external_source["source_id"],
                [external_draft_id],
            )
        else:
            store.validate_external_ai_source_review_links(
                exam_id,
                **external_source,
                draft_ids=[external_draft_id],
            )
    reconstruction_id = str(content.get("reconstruction_id") or "")
    if reconstruction_id:
        reconstruction = store.get_reconstruction_record(reconstruction_id)
        provenance = _verified_reconstruction_provenance(reconstruction)
        if (
            str(reconstruction.get("exam_id") or "") != exam_id
            or str(content.get("reconstruction_result_hash") or "").lower()
            != str(reconstruction.get("result_hash") or "").lower()
            or str(content.get("reconstruction_source_hash") or "").lower()
            != str(provenance.get("source_video_sha256") or "").lower()
        ):
            raise CaseServiceError("REPORT_RECONSTRUCTION_BINDING_MISMATCH", "历史报告引用的空间重建记录与病例或来源视频不一致。")
    return content


def _verified_bound_reports(store: Any, reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    verified: list[dict[str, Any]] = []
    for report in reports:
        try:
            _verified_report_binding(store, report)
        except Exception as exc:
            annotated = dict(report)
            annotated["_integrity_status"] = "warning"
            annotated["_integrity_message"] = (
                exc.message if isinstance(exc, CaseServiceError)
                else "该历史报告未通过完整性校验，已保留记录但禁止打开或下载。"
            )
            verified.append(annotated)
            continue
        annotated = dict(report)
        annotated["_integrity_status"] = "verified"
        annotated["_integrity_message"] = ""
        verified.append(annotated)
    return verified


def _analyzed_documents(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Do not surface selected or failed OCR records as successful analysis."""

    return [item for item in items if str(item.get("status") or "") == "analyzed"]


def _report_safe_value(value: Any) -> Any:
    """Keep technical evidence while excluding file-system locations from exports."""

    if isinstance(value, Path):
        return None
    if isinstance(value, Mapping):
        return {
            str(key): _report_safe_value(item)
            for key, item in value.items()
            if str(key).casefold() not in {"image", "input_copy", "annotated_image", "json_path", "report_path", "run_dir", "path", "source_path"}
        }
    if isinstance(value, list):
        return [_report_safe_value(item) for item in value]
    if isinstance(value, str):
        return redact_local_paths(value)
    return value


def _sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_verified_report_source_image(media: Mapping[str, Any]) -> tuple[Path, bytes]:
    """Read the exact original image once and bind the returned bytes to its hash."""
    source_text = str(media.get("source_path") or "").strip()
    expected_hash = str(media.get("source_hash") or "").strip().lower()
    if not source_text or len(expected_hash) != 64 or any(char not in "0123456789abcdef" for char in expected_hash):
        raise CaseServiceError(
            "REPORT_SOURCE_MEDIA_UNAVAILABLE",
            "正式复核报告缺少可验证的原始内镜图像记录，已阻止生成。",
        )
    try:
        source = Path(source_text).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise CaseServiceError(
            "REPORT_SOURCE_MEDIA_UNAVAILABLE",
            "正式复核报告的原始内镜图像路径无效，已阻止生成。",
        ) from exc
    if not source.is_file() or source.suffix.casefold() not in _REPORT_IMAGE_SUFFIXES:
        raise CaseServiceError(
            "REPORT_SOURCE_MEDIA_UNAVAILABLE",
            "正式复核报告的原始内镜图像不可用或格式不受支持，已阻止生成。",
        )
    try:
        source_bytes = source.read_bytes()
    except OSError as exc:
        raise CaseServiceError(
            "REPORT_SOURCE_MEDIA_UNAVAILABLE",
            "正式复核报告的原始内镜图像无法读取，已阻止生成。",
            retryable=True,
        ) from exc
    if sha256(source_bytes).hexdigest() != expected_hash:
        raise CaseServiceError(
            "REPORT_SOURCE_MEDIA_CHANGED",
            "原始内镜图像在医生复核后发生变化，已阻止生成正式报告。",
        )
    return source, source_bytes


def _require_verified_report_source_image(media: Mapping[str, Any]) -> Path:
    """Resolve the exact original image that a signed report must preserve."""

    return _read_verified_report_source_image(media)[0]


def _report_visual_boxes(ai_result: Mapping[str, Any], source_path: str, exam_id: str) -> list[dict[str, float]]:
    """Use the same normalized overlay geometry as the desktop viewer."""

    try:
        normalized = legacy_bridge.normalize_image_result(
            dict(ai_result),
            "report-visual-evidence",
            source_path,
            exam_id,
        )
    except Exception:
        return []
    boxes: list[dict[str, float]] = []
    for finding in normalized.get("findings") or []:
        box = finding.get("box") if isinstance(finding, Mapping) else None
        if not isinstance(box, Mapping):
            continue
        try:
            x, y = float(box["x"]), float(box["y"])
            width, height = float(box["width"]), float(box["height"])
        except (KeyError, TypeError, ValueError):
            continue
        if width > 0 and height > 0:
            boxes.append({
                "x": max(0.0, min(1.0, x)),
                "y": max(0.0, min(1.0, y)),
                "width": max(0.0, min(1.0, width)),
                "height": max(0.0, min(1.0, height)),
                "label": str(finding.get("label") or "AI候选区域"),
                "confidence": float(finding.get("confidence") or 0.0),
            })
    return boxes


def _prepare_report_visual_assets(
    output_dir: Path,
    media: Mapping[str, Any],
    ai_result: Mapping[str, Any],
    exam_id: str,
    *,
    verified_source: tuple[Path, bytes] | None = None,
) -> list[dict[str, Any]]:
    """Create portable, hash-bound original and overlay images for one report."""

    try:
        source, source_bytes = verified_source or _read_verified_report_source_image(media)
    except CaseServiceError:
        return []
    try:
        from PIL import Image, ImageDraw, ImageOps

        assets_dir = output_dir / "visual_evidence"
        assets_dir.mkdir(parents=True, exist_ok=True)
        with Image.open(BytesIO(source_bytes)) as opened:
            original = ImageOps.exif_transpose(opened).convert("RGB")
        original.thumbnail((1280, 1280))
        overlay = original.copy()
        draw = ImageDraw.Draw(overlay)
        width, height = overlay.size
        for box in _report_visual_boxes(ai_result, str(source), exam_id):
            left = int(box["x"] * width)
            top = int(box["y"] * height)
            right = int(min(1.0, box["x"] + box["width"]) * width)
            bottom = int(min(1.0, box["y"] + box["height"]) * height)
            draw.rectangle((left, top, max(left + 1, right), max(top + 1, bottom)), outline=(215, 54, 54), width=max(2, width // 420))
            # Use an ASCII overlay label so report generation does not depend
            # on a host-specific CJK raster font.
            caption = f"AI {box['confidence'] * 100:.0f}%"
            draw.rectangle((left, top, min(width, left + max(84, len(caption) * 8)), min(height, top + 22)), fill=(135, 27, 27))
            draw.text((left + 4, top + 4), caption, fill=(255, 255, 255))
        original_path = assets_dir / "原始内镜图.jpg"
        overlay_path = assets_dir / "AI标注内镜图.jpg"
        original.save(original_path, format="JPEG", quality=88, optimize=True)
        overlay.save(overlay_path, format="JPEG", quality=88, optimize=True)
        assets: list[dict[str, Any]] = []
        for label, path in (("原始内镜图", original_path), ("AI标注内镜图", overlay_path)):
            content = path.read_bytes()
            mime_type = mimetypes.guess_type(path.name)[0] or "image/jpeg"
            assets.append({
                "label": label,
                "file_name": path.name,
                "sha256": sha256(content).hexdigest(),
                "data_uri": f"data:{mime_type};base64,{base64.b64encode(content).decode('ascii')}",
                "path": path,
            })
        return assets
    except Exception:
        return []


def _cleanup_uncommitted_report(path: Path | None) -> None:
    """Remove a failed export directory or surface a recoverable cleanup error."""

    if path is None or not path.exists():
        return
    last_error: OSError | None = None
    for attempt in range(3):
        try:
            shutil.rmtree(path)
            return
        except OSError as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(0.05 * (attempt + 1))
    raise CaseServiceError(
        "REPORT_CLEANUP_FAILED",
        "未完成的报告目录暂时无法清理，请关闭占用该文件的程序后重试。",
        retryable=True,
    ) from last_error


class CaseService:
    """Maps stable HTTP objects to the unchanged, audit-first ``ExamStore``."""

    def _store(self) -> Any:
        try:
            return legacy_bridge.exam_store()
        except legacy_bridge.LegacyBridgeError:
            raise
        except Exception as exc:
            raise CaseServiceError("STORAGE_UNAVAILABLE", f"无法打开本地病例库：{exc}", retryable=True) from exc

    @staticmethod
    def _raise_storage(exc: Exception) -> None:
        if isinstance(exc, CaseServiceError):
            raise exc
        public_code = getattr(exc, "code", None)
        public_text = getattr(exc, "user_message", None)
        if public_code and public_text:
            code = str(public_code)
            message = str(public_text)
        else:
            code = "STORAGE_UNAVAILABLE"
            message = "本地病例库处理失败，请重试；若问题持续出现，请查看本机日志。"
        retryable = code in {"SOURCE_UNAVAILABLE", "DATABASE_LOCKED", "STORAGE_UNAVAILABLE"}
        raise CaseServiceError(code, message, retryable=retryable) from exc

    def create_case(self, request: CaseCreateInput, *, video_source_hash: str | None = None) -> dict[str, Any]:
        try:
            if request.video_session_id:
                if not video_source_hash:
                    raise CaseServiceError("VIDEO_SESSION_INVALID", "视频病例缺少可信视频来源，请重新导入视频。")
                exam = self._store().create_video_exam(
                    request.exam_id.strip(),
                    request.patient_id.strip(),
                    video_source_hash,
                    accession_number=request.accession_number.strip(),
                    exam_type=request.exam_type.strip(),
                    exam_time=request.exam_time.strip(),
                    actor=request.actor.strip(),
                )
            else:
                exam = self._store().create_exam(
                    request.exam_id.strip(),
                    request.patient_id.strip(),
                    accession_number=request.accession_number.strip(),
                    exam_type=request.exam_type.strip(),
                    exam_time=request.exam_time.strip(),
                    actor=request.actor.strip(),
                )
            return self._case_detail(exam)
        except CaseServiceError as exc:
            if exc.code == "VIDEO_EXAM_MISMATCH":
                raise CaseServiceError("HISTORICAL_VIDEO_MISMATCH", "所选视频不是该病例原先绑定的检查视频，已阻止恢复。") from exc
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def list_cases(self) -> list[dict[str, Any]]:
        try:
            exams = self._store().list_exams()
            return [self._case_summary(exam) for exam in exams]
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def get_case(self, exam_id: str) -> dict[str, Any]:
        try:
            return self._case_detail(self._store().get_exam(exam_id))
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def set_workspace_archived(
        self,
        exam_id: str,
        archived: bool,
        *,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        try:
            exam = self._store().set_workspace_archived(
                exam_id,
                archived,
                actor=actor.strip(),
            )
            return self._case_detail(exam)
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def assert_image_analysis_allowed(self, exam_id: str) -> None:
        """Keep every doctor-reviewed exam bound to its existing source lineage."""

        try:
            store = self._store()
            store.get_exam(exam_id)
            if store.list_reviews(exam_id):
                raise CaseServiceError(
                    "CASE_REVIEW_EXISTS",
                    "该病例已有医生复核版本。为保留版本链，请新建检查编号后再分析新图片。",
                )
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def persist_image_analysis(
        self,
        exam_id: str,
        source_path: str,
        legacy_result: Mapping[str, Any],
        expected_source_hash: str | None = None,
    ) -> dict[str, Any]:
        """Bind an unchanged legacy image result to an existing local exam."""

        try:
            self.assert_image_analysis_allowed(exam_id)
            media, ai_run = self._store().register_media_and_record_ai_run(
                exam_id,
                _report_safe_value(dict(legacy_result)),
                source_path=source_path,
                source_hash=expected_source_hash,
                metadata={"origin": "tauri-local-api", "kind": "image"},
            )
            return {
                "exam_id": exam_id,
                "media_id": str(media["media_id"]),
                "ai_run_id": str(ai_run["ai_run_id"]),
                "source_hash": str(ai_run.get("result_hash") or "").lower() or None,
                "stored": True,
                "message": "图像与 AI 原始结果已绑定并写入本地病例库。",
            }
        except Exception as exc:
            self._raise_storage(exc)

    def assert_video_reconstruction_allowed(self, exam_id: str, video_source_hash: str) -> None:
        """Require that an archived spatial result belongs to the selected exam."""
        try:
            self._store().assert_video_source_bound(exam_id, video_source_hash)
        except Exception as exc:
            self._raise_storage(exc)

    def bind_video_source(self, exam_id: str, video_source_hash: str) -> None:
        """Attach one authorized video to the selected existing exam."""

        try:
            self._store().bind_video_source(exam_id, video_source_hash, actor="local-user")
        except Exception as exc:
            self._raise_storage(exc)

    def persist_video_analysis(
        self,
        exam_id: str,
        video_source_hash: str,
        video_session_id: str,
        result: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Store a video AI run separately from single-image AI evidence."""

        try:
            record = self._store().record_video_ai_run(
                exam_id,
                video_source_hash,
                video_session_id,
                _report_safe_value(dict(result)),
                actor="tauri-local-api",
            )
            return {
                "exam_id": exam_id,
                "video_ai_run_id": str(record.get("video_ai_run_id") or ""),
                "stored": True,
                "message": "视频 AI 结果已写入本地病例库。",
            }
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def persist_reconstruction(
        self,
        exam_id: str,
        video_source_hash: str,
        result: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Store a completed relative map separately from image-AI results."""
        try:
            normalized = dict(result)
            quality = normalized.get("reconstruction_quality")
            if not isinstance(quality, Mapping):
                raise CaseServiceError("RECONSTRUCTION_QUALITY_MISSING", "空间重建结果缺少质量门记录，已拒绝保存。")
            provenance = {
                "state": str(normalized.get("state") or ""),
                "source_video_sha256": video_source_hash,
                "source_window_start_ms": normalized.get("source_window_start_ms"),
                "source_window_end_ms": normalized.get("source_window_end_ms"),
                "frame_count_used": normalized.get("frame_count_used"),
                "accepted_pairs": normalized.get("accepted_pairs"),
                "calibration_used": bool(normalized.get("calibration_used")),
                "metric_scale_available": bool(normalized.get("metric_scale_available")),
                "mesh_generated": False,
                "reconstruction_quality": dict(quality),
            }
            normalized["reconstruction_provenance"] = provenance
            record = self._store().record_reconstruction(
                exam_id,
                video_source_hash=video_source_hash,
                result=normalized,
                actor="tauri-local-api",
            )
            return {
                "reconstruction_id": str(record["reconstruction_id"]),
                "exam_id": str(record["exam_id"]),
                "video_source_hash": str(record["video_source_hash"]),
                "stored": True,
                "message": "相对空间点云与质量记录已独立写入本地病例库。",
                "reconstruction_provenance": provenance,
            }
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def persist_ocr_analysis(
        self,
        exam_id: str,
        source_path: str,
        legacy_result: Mapping[str, Any],
        expected_source_hash: str | None = None,
    ) -> dict[str, Any]:
        """Bind OCR source and immutable local OCR result metadata to one exam."""

        try:
            updated = self._store().register_ocr_document_and_record_result(
                exam_id,
                str(legacy_result.get("raw_text") or ""),
                source_path=source_path,
                source_hash=expected_source_hash,
                status="analyzed" if not legacy_result.get("error") else "failed",
                metadata={
                    "origin": "tauri-local-api",
                    "kind": "report-ocr",
                    "analysis_result": _report_safe_value(dict(legacy_result)),
                },
            )
            return {
                "exam_id": exam_id,
                "ocr_document_id": str(updated["ocr_document_id"]),
                "source_hash": str(updated.get("result_hash") or "").lower() or None,
                "stored": True,
                "message": "OCR 来源资料和解析结果已写入本地病例库。",
            }
        except Exception as exc:
            self._raise_storage(exc)

    def verify_historical_image(self, exam_id: str, source_hash: str, file_name: str) -> dict[str, Any]:
        """Verify a newly authorized local image against the latest stored AI run."""

        try:
            store = self._store()
            store.get_exam(exam_id)
            latest_run = _latest(_completed_runs(store.list_ai_runs(exam_id)))
            if latest_run is None:
                raise CaseServiceError("AI_RUN_NOT_FOUND", "当前病例没有可恢复影像的已完成 AI 运行记录。")
            media = store.get_media(str(latest_run.get("media_id") or ""))
            expected = str(media.get("source_hash") or "").strip().lower()
            if not expected or expected != str(source_hash or "").strip().lower():
                raise CaseServiceError("HISTORICAL_MEDIA_MISMATCH", "所选图片不是该病例当前 AI 运行绑定的原始影像，已阻止显示。")
            return {
                "exam_id": exam_id,
                "media_kind": "image",
                "file_name": Path(file_name).name,
                "verified": True,
                "notice": "已核对原始影像完整性；AI结果仅供医生复核参考，不作为独立诊断结论。",
            }
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def verify_historical_video(self, exam_id: str, source_hash: str) -> dict[str, Any]:
        """Verify a reauthorized video against the immutable case binding."""

        try:
            store = self._store()
            store.get_exam(exam_id)
            store.assert_video_source_bound(exam_id, str(source_hash or "").strip().lower())
            reviews = store.list_video_keyframe_reviews(exam_id)
            verified_reviews = []
            for review in reviews:
                _verified_video_keyframe_review(review)
                verified_reviews.append(review)
            return {"exam_id": exam_id, "restored_review_count": len(verified_reviews)}
        except CaseServiceError:
            raise
        except Exception as exc:
            if str(getattr(exc, "code", "")) == "VIDEO_EXAM_MISMATCH":
                raise CaseServiceError(
                    "HISTORICAL_VIDEO_MISMATCH",
                    "所选视频不是该病例原先绑定的检查视频，已阻止恢复。",
                ) from exc
            self._raise_storage(exc)

    def restore_historical_reconstruction(self, exam_id: str, reconstruction_id: str, source_hash: str) -> dict[str, Any]:
        """Return an archived relative map only after exact video reauthorization."""
        try:
            store = self._store()
            store.get_exam(exam_id)
            verified_hash = str(source_hash or "").strip().lower()
            store.assert_video_source_bound(exam_id, verified_hash)
            record = store.get_reconstruction_record(reconstruction_id)
            if str(record.get("exam_id") or "") != exam_id:
                raise CaseServiceError("RECONSTRUCTION_EXAM_MISMATCH", "空间记录不属于当前病例，已阻止恢复。")
            if str(record.get("video_source_hash") or "").lower() != verified_hash:
                raise CaseServiceError("RECONSTRUCTION_VIDEO_MISMATCH", "已授权视频与空间记录的原始来源不一致，已阻止恢复。")
            result = _json_object(record.get("result_json"))
            if not result or _payload_hash(result) != str(record.get("result_hash") or "").lower():
                raise CaseServiceError("RECONSTRUCTION_INTEGRITY_FAILED", "空间记录完整性校验失败，已阻止恢复。")
            _verified_reconstruction_provenance(record)
            restored = dict(result)
            restored["persistence"] = {
                "reconstruction_id": str(record.get("reconstruction_id") or reconstruction_id),
                "exam_id": str(record.get("exam_id") or exam_id),
                "video_source_hash": verified_hash,
                "stored": True,
                "message": "已从本地病例库恢复归档相对空间记录。",
            }
            return restored
        except CaseServiceError as exc:
            if exc.code == "VIDEO_EXAM_MISMATCH":
                raise CaseServiceError("HISTORICAL_VIDEO_MISMATCH", "所选视频不是该病例原先绑定的检查视频，已阻止恢复。") from exc
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def record_external_ai_draft(self, exam_id: str, request: ExternalAiDraftSaveRequest) -> dict[str, Any]:
        actual_input_hash = sha256(request.input_text.encode("utf-8")).hexdigest()
        if actual_input_hash.lower() != request.input_sha256.lower():
            raise CaseServiceError("EXTERNAL_AI_INPUT_HASH_MISMATCH", "云端辅助输入哈希不匹配，已阻止保存。")
        actual_output_hash = sha256(request.output_text.encode("utf-8")).hexdigest()
        if request.output_sha256 and actual_output_hash.lower() != request.output_sha256.lower():
            raise CaseServiceError("EXTERNAL_AI_OUTPUT_HASH_MISMATCH", "云端辅助输出哈希不匹配，已阻止保存。")
        try:
            store = self._store()
            source, legacy = _resolve_external_ai_request_source(store, exam_id, request)
            common = {
                "request_id": request.request_id,
                "provider": request.provider,
                "model": request.model,
                "purpose": request.purpose,
                "prompt_version": request.prompt_version,
                "service_identity": request.service_identity,
                "input_hash": request.input_sha256.lower(),
                "output_text": request.output_text,
                "output_hash": actual_output_hash,
                "actor": request.actor,
            }
            row = (
                store.record_external_ai_draft(exam_id, source["source_id"], **common)
                if legacy
                else store.record_external_ai_source_draft(exam_id, **source, **common)
            )
            return {
                "draft_id": str(row["draft_id"]),
                "request_id": str(row["request_id"]),
                "exam_id": str(row["exam_id"]),
                "ai_run_id": str(row.get("ai_run_id") or "") or None,
                "source_type": source["source_type"],
                "source_id": source["source_id"],
                "source_hash": source["source_hash"],
                "provider": str(row["provider"]),
                "model": str(row["model"]),
                "purpose": str(row["purpose"]),
                "prompt_version": str(row["prompt_version"]),
                "service_identity": str(row["service_identity"]),
                "input_sha256": str(row["input_hash"]),
                "output_sha256": str(row["output_hash"]),
                "generated_at": str(row["created_at"]),
                "audit_state": "generated",
            }
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def find_cached_external_ai_draft(
        self, exam_id: str, request: ExternalAiDraftCacheLookupRequest
    ) -> dict[str, Any]:
        actual_input_hash = sha256(request.input_text.encode("utf-8")).hexdigest()
        if actual_input_hash.lower() != request.input_sha256.lower():
            raise CaseServiceError("EXTERNAL_AI_INPUT_HASH_MISMATCH", "云端辅助输入哈希不匹配，已阻止缓存查询。")
        try:
            store = self._store()
            source, legacy = _resolve_external_ai_request_source(store, exam_id, request)
            common = {
                "provider": request.provider,
                "model": request.model,
                "purpose": request.purpose,
                "prompt_version": request.prompt_version,
                "service_identity": request.service_identity,
                "input_hash": request.input_sha256.lower(),
            }
            row = (
                store.find_cached_external_ai_draft(exam_id, source["source_id"], **common)
                if legacy
                else store.find_cached_external_ai_source_draft(exam_id, **source, **common)
            )
            if row is None:
                return {
                    "cache_hit": False,
                    "notice": "未找到完全一致的已审计建议稿，将在确认后请求云端服务。",
                }
            return {
                "cache_hit": True,
                "draft_id": str(row["draft_id"]),
                "provider": str(row["provider"]),
                "model": str(row["model"]),
                "prompt_version": str(row["prompt_version"]),
                "service_identity": str(row["service_identity"]),
                "content": str(row["output_text"]),
                "output_sha256": str(row["output_hash"]),
                "generated_at": str(row["created_at"]),
                "notice": "已复用本病例相同证据的已审计云端建议稿，未发起新的外网请求。",
            }
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def record_external_ai_adoption(self, exam_id: str, request: ExternalAiAdoptionRequest) -> dict[str, Any]:
        try:
            store = self._store()
            source, legacy = _resolve_external_ai_request_source(store, exam_id, request)
            common = {
                "decision": request.decision,
                "adopted_text_hash": request.adopted_text_sha256.lower(),
                "actor": request.actor,
            }
            row = (
                store.record_external_ai_adoption(
                    exam_id, source["source_id"], request.draft_id, **common
                )
                if legacy
                else store.record_external_ai_source_adoption(
                    exam_id, **source, draft_id=request.draft_id, **common
                )
            )
            return {
                "adoption_id": str(row["adoption_id"]),
                "draft_id": str(row["draft_id"]),
                "exam_id": str(row["exam_id"]),
                "ai_run_id": str(row.get("ai_run_id") or "") or None,
                "source_type": source["source_type"],
                "source_id": source["source_id"],
                "source_hash": source["source_hash"],
                "decision": str(row["decision"]),
                "adopted_text_sha256": str(row["adopted_text_hash"]),
                "adopted_at": str(row["created_at"]),
                "adopted_by": str(row["created_by"]),
            }
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def save_doctor_review(self, exam_id: str, request: DoctorReviewSaveRequest) -> dict[str, Any]:
        """Save a draft revision only; this endpoint never represents a signature."""

        evidence = {
            "decision": request.decision.value,
            "note": request.note,
            "doctor_evidence": request.evidence,
            "source": "tauri-local-api",
        }
        if request.ocr_document_id:
            evidence["ocr_document_id"] = request.ocr_document_id
        doctor_clinical = _doctor_clinical_from_request(request)
        reviewer = (request.reviewed_by or "").strip()
        if not reviewer:
            raise CaseServiceError("REVIEWER_MISSING", "请填写复核医生后再保存。")
        try:
            store = self._store()
            completed_runs = _completed_runs(store.list_ai_runs(exam_id))
            latest_run = _latest(completed_runs)
            latest_document = _latest(_analyzed_documents(store.list_ocr_documents(exam_id)))
            if request.ai_run_id:
                selected_run = next(
                    (
                        item for item in completed_runs
                        if str(item.get("ai_run_id") or "") == request.ai_run_id
                    ),
                    None,
                )
                if selected_run is None:
                    raise CaseServiceError("AI_RUN_MISMATCH", "所选图像 AI 运行不属于当前病例，或尚未完成。")
                _verified_ai_result(selected_run)
                review_cloud_source_type = "image_ai"
            elif request.ocr_document_id:
                if latest_document is None or str(latest_document.get("ocr_document_id") or "") != request.ocr_document_id:
                    raise CaseServiceError("OCR_DOCUMENT_OUTDATED", "病例已有更新的 OCR 记录，请刷新病例后复核最新结果。")
                _verified_ocr_result(store.get_ocr_document(request.ocr_document_id))
                review_cloud_source_type = "ocr_document"
            else:
                completed_video_runs = [
                    item for item in store.list_video_ai_runs(exam_id)
                    if str(item.get("analysis_state") or "") == "completed"
                ]
                latest_video_run = _latest(completed_video_runs)
                if latest_video_run is None:
                    raise CaseServiceError("VIDEO_AI_RUN_NOT_FOUND", "当前病例没有已完成的视频 AI 运行。")
                video_ai_run_id = str(latest_video_run.get("video_ai_run_id") or "")
                _, video_binding = _verified_video_review_snapshot(
                    store,
                    exam_id,
                    video_ai_run_id=video_ai_run_id,
                )
                evidence["source_type"] = "video_keyframe_reviews"
                evidence["video_ai_run_id"] = video_ai_run_id
                evidence["video_keyframe_reviews"] = video_binding
                review_cloud_source_type = "video_review_bundle"
            effective_external_ids = list(dict.fromkeys(request.external_ai_draft_ids))
            if request.previous_review_id:
                previous_for_links = store.get_review(request.previous_review_id)
                previous_evidence = _verified_review_evidence(previous_for_links)
                previous_refs = previous_evidence.get("external_ai_drafts")
                previous_ids = [
                    str(item.get("draft_id") or "")
                    for item in previous_refs
                    if isinstance(item, Mapping) and str(item.get("draft_id") or "")
                ] if isinstance(previous_refs, list) else []
                for draft_id in previous_ids:
                    if draft_id not in effective_external_ids:
                        effective_external_ids.append(draft_id)
            if effective_external_ids:
                review_cloud_source = (
                    _image_external_ai_source(store, exam_id, str(request.ai_run_id or ""))
                    if review_cloud_source_type == "image_ai"
                    else _current_external_ai_source(store, exam_id, review_cloud_source_type)
                )
                legacy_ids: list[str] = []
                source_ids: list[str] = []
                for draft_id in effective_external_ids:
                    draft = store.get_external_ai_draft(draft_id)
                    if str(draft.get("ai_run_id") or ""):
                        legacy_ids.append(draft_id)
                    else:
                        source_ids.append(draft_id)
                if legacy_ids and review_cloud_source["source_type"] != "image_ai":
                    raise CaseServiceError("EXTERNAL_AI_SOURCE_MISMATCH", "旧版图像 AI 建议稿不能用于 OCR 或视频病例复核。")
                external_drafts = []
                if legacy_ids:
                    external_drafts.extend(store.validate_external_ai_review_links(
                        exam_id, review_cloud_source["source_id"], legacy_ids
                    ))
                if source_ids:
                    external_drafts.extend(store.validate_external_ai_source_review_links(
                        exam_id,
                        **review_cloud_source,
                        draft_ids=source_ids,
                    ))
                evidence["external_ai_drafts"] = [
                    {
                        "draft_id": str(item["draft_id"]),
                        "adoption_id": str(item["adoption_id"]),
                        "provider": str(item["provider"]),
                        "model": str(item["model"]),
                        "input_sha256": str(item["input_hash"]),
                        "output_sha256": str(item["output_hash"]),
                        "adopted_text_sha256": str(item["adopted_text_hash"]),
                        "source_type": str(item.get("source_type") or "image_ai"),
                        "source_id": str(item.get("source_id") or item.get("ai_run_id") or ""),
                        "source_hash": str(item.get("source_hash") or review_cloud_source["source_hash"]),
                        "source_marker": _external_ai_source_marker(item["draft_id"]),
                    }
                    for item in external_drafts
                ]
            if request.training_candidate:
                if not request.ai_run_id:
                    raise CaseServiceError(
                        "IMAGE_REVIEW_REQUIRED",
                        "当前复核没有绑定图像 AI 运行，不能加入图像训练候选库。",
                    )
                if request.decision.value == "pending":
                    raise CaseServiceError(
                        "REVIEW_DECISION_REQUIRED",
                        "请先给出明确医生判断，再加入训练候选库。",
                    )
            if request.previous_review_id:
                previous = store.get_review(request.previous_review_id)
                if str(previous.get("exam_id") or "") != exam_id:
                    raise CaseServiceError(
                        "EXAM_MISMATCH",
                        "上一版医生复核不属于当前检查，已阻止跨病例修订。",
                    )
                if str(previous.get("ai_run_id") or "") != str(request.ai_run_id or ""):
                    raise CaseServiceError(
                        "AI_RUN_MISMATCH",
                        "医生复核修订不能更换绑定的 AI 运行记录。",
                    )
                previous_evidence = _verified_review_evidence(previous)
                if str(previous_evidence.get("ocr_document_id") or "") != str(request.ocr_document_id or ""):
                    raise CaseServiceError(
                        "OCR_DOCUMENT_MISMATCH",
                        "医生复核修订不能更换绑定的 OCR 原始记录。",
                    )
                if previous_evidence.get("video_keyframe_reviews") != evidence.get("video_keyframe_reviews"):
                    raise CaseServiceError(
                        "VIDEO_REVIEW_CHANGED",
                        "视频关键帧复核事实已发生变化，请从更新后的病例事实新建医生复核版本。",
                    )
                previous_lesion_id = str(previous.get("lesion_id") or "")
                requested_lesion_id = str(request.lesion_id or "")
                if previous_lesion_id != requested_lesion_id:
                    raise CaseServiceError(
                        "REVIEW_TARGET_MISMATCH",
                        "医生复核修订不能更换绑定的病灶记录。",
                    )
                review = store.create_review_revision(
                    request.previous_review_id,
                    reviewer,
                    request.conclusion,
                    evidence,
                    doctor_clinical=doctor_clinical,
                    sign_status="draft",
                    training_candidate=request.training_candidate,
                )
            else:
                review = store.create_review(
                    exam_id,
                    reviewer,
                    request.conclusion,
                    evidence,
                    doctor_clinical=doctor_clinical,
                    lesion_id=request.lesion_id,
                    ai_run_id=request.ai_run_id,
                    sign_status="draft",
                    training_candidate=request.training_candidate,
                )
            return self._review_response(review)
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def sign_doctor_review(self, exam_id: str, request: DoctorReviewSignRequest) -> dict[str, Any]:
        """Append an immutable signed revision of the latest doctor-review draft."""

        try:
            store = self._store()
            latest_review = store.get_review(request.review_id)
            if str(latest_review.get("exam_id") or "") != exam_id:
                raise CaseServiceError("EXAM_MISMATCH", "医生复核不属于当前病例，已阻止跨病例签署。")
            reviews = _review_lineage(store, exam_id, latest_review)
            if _latest(reviews) is None or str(_latest(reviews).get("review_id") or "") != request.review_id:
                raise CaseServiceError("REVIEW_NOT_LATEST", "医生复核草稿已更新，请刷新病例后签署最新版本。")
            if str(latest_review.get("sign_status") or "") != "draft":
                raise CaseServiceError("DRAFT_REQUIRED", "当前医生复核已经签署，不能重复签署。")
            source = _verified_review_source(
                store,
                exam_id,
                latest_review,
                require_resolved_video=True,
            )
            requested_ai_run_id = str(getattr(request, "ai_run_id", "") or "")
            if source["source_type"] == "image_ai":
                current_ai_run_id = str(source["ai_run"].get("ai_run_id") or "")
                if requested_ai_run_id != current_ai_run_id:
                    raise CaseServiceError("AI_RUN_MISMATCH", "病例已有更新的 AI 运行记录，请刷新病例并重新复核后签署。")
            elif requested_ai_run_id:
                raise CaseServiceError(
                    "AI_RUN_SOURCE_MISMATCH",
                    "OCR 或视频病例不能以图像 AI 运行编号签署，已阻止错误来源绑定。",
                )
            evidence = _verified_review_evidence(latest_review)
            if str(evidence.get("decision") or "") == "pending":
                raise CaseServiceError(
                    "REVIEW_DECISION_REQUIRED",
                    "医生判断仍为待确认，不能签署。请先保存明确的确认、排除、图像质量不足或需要更多资料结论。",
                )
            doctor_clinical = _verified_doctor_clinical(latest_review)
            _require_review_decision_consistency(evidence, doctor_clinical)
            _require_formal_review_completeness(doctor_clinical)
            signed = store.create_review_revision(
                request.review_id,
                request.signer.strip(),
                str(latest_review.get("conclusion") or ""),
                evidence,
                doctor_clinical=doctor_clinical,
                sign_status="signed",
                actor=request.signer.strip(),
            )
            return self._review_response(signed)
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def save_video_keyframe_review(
        self,
        exam_id: str,
        request: VideoKeyframeReviewSaveRequest,
        *,
        evidence: Mapping[str, Any],
        video_source_hash: str,
    ) -> dict[str, Any]:
        """Persist a server-bound keyframe review; no model training is started here."""

        try:
            stored = self._store().create_video_keyframe_review(
                exam_id,
                video_ai_run_id=request.video_ai_run_id,
                video_session_id=request.video_session_id,
                video_source_hash=video_source_hash,
                keyframe_id=str(evidence.get("keyframe_id") or ""),
                frame_index=int(evidence.get("frame_index") or 0),
                timestamp_ms=int(evidence.get("timestamp_ms") or 0),
                thumbnail_hash=str(evidence.get("thumbnail_sha256") or ""),
                label=request.label,
                decision=request.decision,
                note=request.note.strip(),
                reviewer=request.reviewed_by.strip(),
                training_candidate=request.training_candidate,
                actor="local-user",
            )
            return self._video_keyframe_review_response(stored)
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def save_video_segment_review(
        self,
        exam_id: str,
        request: VideoSegmentReviewSaveRequest,
        *,
        video_source_hash: str,
    ) -> dict[str, Any]:
        """Persist doctor review for an AI-detected video segment."""

        try:
            store = self._store()
            runs = store.list_video_ai_runs(exam_id)
            matching_runs = [
                run for run in runs
                if str(run.get("video_ai_run_id") or "") == request.video_ai_run_id
                and str(run.get("video_session_id") or "") == request.video_session_id
                and str(run.get("video_source_hash") or "").lower() == video_source_hash.lower()
            ]
            run = _latest(matching_runs)
            if run is None:
                raise CaseServiceError(
                    "VIDEO_AI_RUN_NOT_FOUND",
                    "该视频尚无可复核的 AI 片段记录，请先完成视频分析。",
                    retryable=True,
                )
            result = _verified_video_ai_result(run)
            segment = next(
                (
                    item for item in result.get("segments", [])
                    if isinstance(item, Mapping)
                    and str(item.get("segment_id") or "") == request.segment_id
                ),
                None,
            )
            if segment is None:
                raise CaseServiceError(
                    "VIDEO_SEGMENT_NOT_FOUND",
                    "未找到该 AI 视频片段，可能已被更新，请重新选择。",
                    retryable=True,
                )
            representative_ms = int(segment.get("representative_timestamp_ms") or 0)
            frames = [
                item for item in result.get("frames", [])
                if isinstance(item, Mapping)
            ]
            representative_frame = min(
                frames,
                key=lambda item: abs(int(item.get("timestamp_ms") or 0) - representative_ms),
                default={},
            )
            frame_index = int(representative_frame.get("frame_index") or 0)
            timestamp_ms = int(representative_frame.get("timestamp_ms") or representative_ms)
            evidence_hash = _payload_hash(
                {
                    "video_ai_run_id": str(run.get("video_ai_run_id") or ""),
                    "segment": dict(segment),
                    "frame_index": frame_index,
                    "timestamp_ms": timestamp_ms,
                }
            )
            stored = store.create_video_keyframe_review(
                exam_id,
                video_ai_run_id=str(run.get("video_ai_run_id") or ""),
                video_session_id=str(run.get("video_session_id") or ""),
                video_source_hash=video_source_hash,
                keyframe_id=f"ai-{request.segment_id}",
                frame_index=frame_index,
                timestamp_ms=timestamp_ms,
                thumbnail_hash=evidence_hash,
                label=request.label,
                decision=request.decision,
                note=request.note.strip(),
                reviewer=request.reviewed_by.strip(),
                training_candidate=request.training_candidate,
                actor="local-user",
            )
            return self._video_keyframe_review_response(stored)
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def list_training_candidates(
        self,
        *,
        exam_id: str | None = None,
        qc_status: str | None = None,
    ) -> list[dict[str, Any]]:
        try:
            candidates = self._store().list_training_candidates(exam_id=exam_id, qc_status=qc_status)
            return [self._training_candidate_response(candidate) for candidate in candidates]
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def review_training_candidate(
        self,
        candidate_id: str,
        request: TrainingCandidateQcRequest,
    ) -> dict[str, Any]:
        try:
            store = self._store()
            _verified_training_candidate(store.get_training_candidate(candidate_id))
            reviewed = store.review_training_candidate(
                candidate_id,
                qc_status=request.qc_status,
                qc_note=request.qc_note.strip(),
                qc_by=request.qc_by.strip(),
                dataset_version=request.dataset_version.strip(),
                actor=request.qc_by.strip(),
            )
            return self._training_candidate_response(reviewed)
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def export_training_candidates(
        self,
        request: TrainingCandidateExportRequest,
    ) -> dict[str, Any]:
        try:
            store = self._store()
            matching = [
                candidate
                for candidate in store.list_training_candidates(qc_status="approved")
                if str(candidate.get("dataset_version") or "") == request.dataset_version
            ]
            for candidate in matching:
                _verified_training_candidate(candidate)
            exported = store.create_training_candidate_export(
                request.dataset_version,
                actor=request.exported_by.strip(),
            )
            manifest_bytes = json.dumps(
                exported["manifest"],
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            ).encode("utf-8")
            return {
                "export_id": str(exported["export_id"]),
                "dataset_version": str(exported["dataset_version"]),
                "candidate_count": int(exported["candidate_count"]),
                "file_name": f"training_candidates_{request.dataset_version}.json",
                "mime_type": "application/json",
                "content_base64": base64.b64encode(manifest_bytes).decode("ascii"),
                "content_sha256": sha256(manifest_bytes).hexdigest(),
                "created_at": str(exported["created_at"]),
                "notice": "该文件仅是已质控训练候选清单，不含患者影像，不会自动训练或替换模型。",
            }
        except CaseServiceError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def confirm_fusion(self, exam_id: str, request: FusionConfirmationRequest) -> dict[str, Any]:
        """Explicitly bind one analyzed OCR document to the current image AI run."""

        try:
            store = self._store()
            exam = store.get_exam(exam_id)
            latest_run = _latest(_completed_runs(store.list_ai_runs(exam_id)))
            if latest_run is None:
                raise CaseServiceError("AI_RUN_NOT_FOUND", "当前病例尚无已完成的 AI 原始运行记录，不能确认图文关联。")
            if str(latest_run.get("ai_run_id") or "") != request.ai_run_id:
                raise CaseServiceError("AI_RUN_MISMATCH", "病例已有更新的 AI 运行记录，请刷新后重新确认图文关联。")
            latest_document = _latest(_analyzed_documents(store.list_ocr_documents(exam_id)))
            if (
                latest_document is None
                or str(latest_document.get("ocr_document_id") or "") != request.ocr_document_id
            ):
                raise CaseServiceError(
                    "OCR_DOCUMENT_OUTDATED",
                    "病例已有更新的 OCR 分析记录，请核对最新报告后重新确认图文关联。",
                )
            document = store.get_ocr_document(request.ocr_document_id)
            if str(document.get("exam_id") or "") != exam_id:
                raise CaseServiceError("EXAM_MISMATCH", "OCR 报告不属于当前病例，已阻止图文关联。")
            if str(document.get("status") or "") != "analyzed":
                raise CaseServiceError("OCR_DOCUMENT_NOT_ANALYZED", "当前 OCR 报告尚未完成有效分析，不能写入正式报告。")
            media = store.get_media(str(latest_run.get("media_id") or ""))
            verified_ai = _verified_ai_result(latest_run)
            verified_ocr = _verified_ocr_result(document)
            normalized_ai = legacy_bridge.normalize_image_result(
                verified_ai,
                f"fusion-{request.ai_run_id}",
                str(media.get("source_path") or ""),
                exam_id,
            )
            normalized_ocr = legacy_bridge.normalize_ocr_result(
                verified_ocr,
                f"fusion-{request.ocr_document_id}",
                str(document.get("source_path") or ""),
            )
            fusion_summary = fuse_verified_evidence(normalized_ai, normalized_ocr)
            confirmation = store.confirm_fusion(
                exam_id,
                request.ai_run_id,
                request.ocr_document_id,
                media_source_hash=str(media.get("source_hash") or ""),
                document_source_hash=str(document.get("source_hash") or ""),
                exam_info_hash=str(exam.get("info_hash") or ""),
                confirmed_by=request.confirmed_by,
                confirmation={
                    "purpose": "formal_clinical_report",
                    "ocr_extracted_text_hash": str(document.get("extracted_text_hash") or ""),
                    "fusion_summary": fusion_summary,
                    "fusion_summary_hash": _payload_hash(fusion_summary),
                },
                verify_source_files=True,
            )
            return {
                "confirmation_id": str(confirmation.get("confirmation_id") or ""),
                "exam_id": exam_id,
                "media_id": str(media.get("media_id") or ""),
                "ai_run_id": request.ai_run_id,
                "ocr_document_id": request.ocr_document_id,
                "confirmed_at": str(confirmation.get("confirmed_at") or ""),
                "confirmed_by": str(confirmation.get("confirmed_by") or request.confirmed_by),
                "fusion_summary": fusion_summary,
            }
        except CaseServiceError as exc:
            if exc.code == "REPORT_NOT_FOUND":
                raise CaseServiceError("REPORT_ARTIFACT_UNAVAILABLE", "历史报告工件不可用。") from exc
            raise
        except legacy_bridge.LegacyBridgeError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def generate_report(self, request: ReportRequest) -> dict[str, Any]:
        """Generate a local, auditable review package without exposing output paths."""

        output_dir: Path | None = None
        report_committed = False
        try:
            store = self._store()
            exam = store.get_exam(request.exam_id)
            media = store.list_media(request.exam_id)
            review = store.get_review(request.review_id)
            if str(review.get("exam_id") or "") != request.exam_id:
                raise CaseServiceError("REVIEW_TARGET_MISMATCH", "医生复核不属于当前病例，已阻止跨病例生成报告。")
            source = _verified_review_source(
                store,
                request.exam_id,
                review,
                require_resolved_video=True,
            )
            reviews = _review_lineage(store, request.exam_id, review)
            if _latest(reviews) is None or str(_latest(reviews).get("review_id") or "") != request.review_id:
                raise CaseServiceError("REVIEW_TARGET_MISMATCH", "医生复核版本已更新，请使用当前复核版本重新生成报告。")
            requested_ai_run_id = str(getattr(request, "ai_run_id", "") or "")
            if source["source_type"] == "image_ai":
                latest_run = source["ai_run"]
                if str(latest_run.get("ai_run_id") or "") != requested_ai_run_id:
                    raise CaseServiceError("AI_RUN_MISMATCH", "病例已有更新的 AI 运行记录，请刷新病例并重新复核后生成报告。")
                verified_ai_result = source["ai_result"]
            else:
                if requested_ai_run_id:
                    raise CaseServiceError(
                        "AI_RUN_SOURCE_MISMATCH",
                        "OCR 或视频病例不能以图像 AI 运行编号生成报告，已阻止错误来源绑定。",
                    )
                latest_run = None
                verified_ai_result = {
                    "status": "not_applicable",
                    "findings": [],
                    "source_type": source["source_type"],
                    "notice": "本报告未使用图像 AI 运行；病例事实来自已校验的本地 OCR 或视频关键帧医生复核。",
                }
            review_evidence = _verified_review_evidence(review)
            doctor_clinical = _verified_doctor_clinical(review)
            if str(review_evidence.get("decision") or "") == "pending":
                raise CaseServiceError(
                    "REVIEW_DECISION_REQUIRED",
                    "医生判断仍为待确认，不能生成复核报告。请先保存明确的医生判断。",
                )
            review_is_signed = str(review.get("sign_status") or "") == "signed"
            # PDF and Word are portable formal artifacts. Do not let callers
            # bypass the desktop workflow and export an unconfirmed draft as a
            # document that could be mistaken for a completed review.
            if request.format in {"pdf", "docx"} and not review_is_signed:
                raise CaseServiceError(
                    "REVIEW_NOT_SIGNED",
                    "PDF 或 Word 正式复核报告必须先完成本地医生复核确认并锁定当前版本。",
                )
            if review_is_signed:
                _require_review_decision_consistency(review_evidence, doctor_clinical)
                _require_formal_review_completeness(doctor_clinical)
            current_media = (
                store.get_media(str(latest_run.get("media_id") or ""))
                if latest_run is not None
                else None
            )
            verified_source = (
                _read_verified_report_source_image(current_media)
                if review_is_signed and current_media is not None
                else None
            )
            fusion_values = (request.ocr_document_id, request.fusion_confirmation_id)
            if source["source_type"] == "image_ai" and any(fusion_values) and not all(fusion_values):
                raise CaseServiceError(
                    "FUSION_CONFIRMATION_REQUIRED",
                    "本地复核确认报告合并 OCR 字段前，必须同时指定 OCR 文档和图文关联确认。",
                )
            if source["source_type"] == "ocr_document":
                if request.fusion_confirmation_id:
                    raise CaseServiceError("FUSION_SOURCE_MISMATCH", "OCR 独立病例不需要图文融合确认，已阻止错误绑定。")
                bound_id = str(source["ocr_document"].get("ocr_document_id") or "")
                if request.ocr_document_id and request.ocr_document_id != bound_id:
                    raise CaseServiceError("OCR_DOCUMENT_MISMATCH", "报告请求引用的 OCR 文档与医生复核来源不一致。")
            bound_document: dict[str, Any] | None = None
            bound_media: dict[str, Any] | None = None
            fusion_summary: dict[str, Any] = {}
            if source["source_type"] == "ocr_document":
                bound_document = source["ocr_document"]
            elif request.ocr_document_id and request.fusion_confirmation_id:
                latest_document = _latest(_analyzed_documents(store.list_ocr_documents(request.exam_id)))
                if (
                    latest_document is None
                    or str(latest_document.get("ocr_document_id") or "") != request.ocr_document_id
                ):
                    raise CaseServiceError(
                        "OCR_DOCUMENT_OUTDATED",
                        "病例已有更新的 OCR 分析记录，旧图文确认不能生成新的复核报告。",
                    )
                bound_document = store.get_ocr_document(request.ocr_document_id)
                bound_media = current_media
                if str(bound_document.get("status") or "") != "analyzed":
                    raise CaseServiceError("OCR_DOCUMENT_NOT_ANALYZED", "已选择的 OCR 报告尚未完成有效分析，不能合并到本地复核确认报告。")
                validated_confirmation = store.validate_fusion_confirmation(
                    request.exam_id,
                    request.fusion_confirmation_id,
                    media_id=str(bound_media.get("media_id") or ""),
                    ai_run_id=request.ai_run_id,
                    ocr_document_id=request.ocr_document_id,
                    exam_info_hash=str(exam.get("info_hash") or ""),
                    media_source_hash=str(bound_media.get("source_hash") or ""),
                    document_source_hash=str(bound_document.get("source_hash") or ""),
                    verify_source_files=True,
                )
                confirmation_data = _json_object(validated_confirmation.get("confirmation_json"))
                confirmed_text_hash = str(confirmation_data.get("ocr_extracted_text_hash") or "")
                current_text_hash = str(bound_document.get("extracted_text_hash") or "")
                if not confirmed_text_hash or confirmed_text_hash != current_text_hash:
                    raise CaseServiceError(
                        "OCR_RESULT_CHANGED",
                        "OCR 识别文字在图文确认后发生变化，请重新核对并确认关联。",
                    )
                stored_fusion_summary = confirmation_data.get("fusion_summary")
                expected_fusion_hash = str(confirmation_data.get("fusion_summary_hash") or "").lower()
                if stored_fusion_summary is None and not expected_fusion_hash:
                    # Confirmations created by an earlier release remain usable.
                    # Recompute from the same hash-verified, explicitly bound
                    # image/OCR evidence instead of trusting legacy free text.
                    current_ocr_result = _verified_ocr_result(bound_document)
                    fusion_summary = fuse_verified_evidence(
                        legacy_bridge.normalize_image_result(
                            verified_ai_result,
                            f"report-fusion-{request.ai_run_id}",
                            str(current_media.get("source_path") or ""),
                            request.exam_id,
                        ),
                        legacy_bridge.normalize_ocr_result(
                            current_ocr_result,
                            f"report-fusion-{request.ocr_document_id}",
                            str(bound_document.get("source_path") or ""),
                        ),
                    )
                elif (
                    not isinstance(stored_fusion_summary, Mapping)
                    or not expected_fusion_hash
                    or _payload_hash(stored_fusion_summary) != expected_fusion_hash
                ):
                    raise CaseServiceError(
                        "FUSION_SUMMARY_INTEGRITY_FAILED",
                        "图文融合摘要缺失或完整性校验失败，请重新确认图文关联。",
                    )
                else:
                    fusion_summary = dict(stored_fusion_summary)
            raw_ocr = _verified_ocr_result(bound_document) if bound_document else {}
            external_refs = review_evidence.get("external_ai_drafts")
            linked_external_ids = [
                str(item.get("draft_id") or "")
                for item in external_refs
                if isinstance(item, Mapping) and str(item.get("draft_id") or "")
            ] if isinstance(external_refs, list) else []
            external_draft_id = request.external_ai_draft_id or (linked_external_ids[-1] if linked_external_ids else None)
            external_ai_assistance: list[dict[str, Any]] = []
            if external_draft_id:
                if external_draft_id not in linked_external_ids:
                    raise CaseServiceError(
                        "EXTERNAL_AI_DRAFT_NOT_ADOPTED",
                        "所选 AI 建议稿尚未由本次医生复核明确采纳，不能写入正式报告。",
                    )
                external_draft = store.get_external_ai_draft(external_draft_id)
                report_cloud_source = _external_ai_source_for_review(store, request.exam_id, source)
                is_legacy_external = bool(str(external_draft.get("ai_run_id") or ""))
                if str(external_draft.get("exam_id") or "") != request.exam_id:
                    raise CaseServiceError("EXTERNAL_AI_BINDING_MISMATCH", "所选云端 AI 建议稿不属于当前病例。")
                if is_legacy_external:
                    if (
                        report_cloud_source["source_type"] != "image_ai"
                        or str(external_draft.get("ai_run_id") or "") != report_cloud_source["source_id"]
                    ):
                        raise CaseServiceError("EXTERNAL_AI_BINDING_MISMATCH", "所选旧版图像 AI 建议稿与报告来源不一致。")
                elif any(
                    str(external_draft.get(key) or "").lower() != report_cloud_source[key].lower()
                    for key in ("source_type", "source_id", "source_hash")
                ):
                    raise CaseServiceError("EXTERNAL_AI_BINDING_MISMATCH", "所选云端 AI 建议稿与当前报告证据快照不一致。")
                validated = (
                    store.validate_external_ai_review_links(
                        request.exam_id, report_cloud_source["source_id"], [external_draft_id]
                    )[0]
                    if is_legacy_external
                    else store.validate_external_ai_source_review_links(
                        request.exam_id,
                        **report_cloud_source,
                        draft_ids=[external_draft_id],
                    )[0]
                )
                external_draft = dict(validated)
                external_ai_assistance.append(
                    {
                        "draft_id": external_draft_id,
                        "provider": str(external_draft.get("provider") or ""),
                        "model": str(external_draft.get("model") or ""),
                        "prompt_version": str(external_draft.get("prompt_version") or ""),
                        "generated_at": str(external_draft.get("created_at") or ""),
                        "content": str(external_draft.get("output_text") or ""),
                        "output_sha256": str(external_draft.get("output_hash") or ""),
                        "review_state": "doctor_quoted",
                    }
                )
            reconstruction_record: dict[str, Any] | None = None
            reconstruction_provenance: dict[str, Any] = {}
            if request.reconstruction_id:
                if not request.reconstruction_confirmed:
                    raise CaseServiceError(
                        "RECONSTRUCTION_CONFIRMATION_REQUIRED",
                        "空间记录必须由当前报告复核医生明确确认属于同一次检查后，才能写入报告。",
                    )
                reconstruction_record = store.get_reconstruction_record(request.reconstruction_id)
                if str(reconstruction_record.get("exam_id") or "") != request.exam_id:
                    raise CaseServiceError(
                        "RECONSTRUCTION_EXAM_MISMATCH",
                        "空间重建记录不属于当前病例，已阻止写入报告。",
                    )
                reconstruction_provenance = _verified_reconstruction_provenance(reconstruction_record)
            doctor_review = {
                "final_conclusion": _report_visible_doctor_text(review.get("conclusion")),
                "review_basis": _report_visible_doctor_text(review_evidence.get("doctor_evidence")),
                "review_note": _report_visible_doctor_text(review_evidence.get("note")),
                "doctor_result": str(doctor_clinical.get("doctor_result") or "not_documented"),
                "recommendations": list(doctor_clinical.get("recommendations") or []),
                "disposition_record": str(
                    doctor_clinical.get("disposition_advice") or ""
                ),
                "structured_lesions": list(
                    doctor_clinical.get("structured_lesions") or []
                ),
                "external_ai_assistance": external_ai_assistance,
                "reviewer": str(review.get("reviewer") or ""),
                "revision": int(review.get("revision") or 1),
                "signature": {
                    "signed": str(review.get("sign_status") or "") == "signed",
                    "doctor_name": str(review.get("reviewer") or ""),
                    "signed_at": str(review.get("signed_at") or ""),
                },
            }
            export_id = f"export_{uuid4().hex}"
            data_root = Path(os.environ.get("ENDOSCOPY_AI_DATA_DIR") or legacy_bridge.legacy_root()).expanduser().resolve()
            output_dir = data_root / "exports" / export_id
            visual_assets = (
                _prepare_report_visual_assets(
                    output_dir,
                    current_media,
                    verified_ai_result,
                    request.exam_id,
                    verified_source=verified_source,
                )
                if current_media is not None
                else []
            )
            if review_is_signed and source["source_type"] == "image_ai" and len(visual_assets) != 2:
                raise CaseServiceError(
                    "REPORT_VISUAL_EVIDENCE_UNAVAILABLE",
                    "正式复核报告未能生成经校验的原图和 AI 标注图，已阻止生成。",
                    retryable=True,
                )
            safe_media = [
                {
                    "media_id": str(item.get("media_id") or ""),
                    "kind": str(item.get("kind") or "image"),
                    "created_at": str(item.get("created_at") or ""),
                    "source_hash": str(item.get("source_hash") or ""),
                    "report_visual_assets": [
                        {key: value for key, value in asset.items() if key != "path"}
                        for asset in visual_assets
                    ] if current_media is not None and str(item.get("media_id") or "") == str(current_media.get("media_id") or "") else [],
                }
                for item in media
            ]
            if source["source_type"] == "ocr_document" and not safe_media:
                source_document = source["ocr_document"]
                safe_media.append({
                    "media_id": str(source_document.get("ocr_document_id") or ""),
                    "kind": "report",
                    "source_hash": str(source_document.get("source_hash") or ""),
                    "created_at": str(source_document.get("created_at") or ""),
                    "report_visual_assets": [],
                })
            elif source["source_type"] == "video_keyframe_reviews" and not safe_media:
                safe_media.append({
                    "media_id": f"video-{source['video_source_hash'][:16]}",
                    "kind": "video",
                    "source_hash": source["video_source_hash"],
                    "created_at": "",
                    "report_visual_assets": [],
                })
            report_ai_evidence = dict(_report_safe_value(verified_ai_result))
            report_ai_evidence["source_type"] = source["source_type"]
            if source["source_type"] == "video_keyframe_reviews":
                report_ai_evidence["video_keyframe_reviews"] = [
                    {
                        "keyframe_review_id": str(item.get("keyframe_review_id") or ""),
                        "frame_index": int(item.get("frame_index") or 0),
                        "timestamp_ms": int(item.get("timestamp_ms") or 0),
                        "label": str(item.get("label") or ""),
                        "decision": str(item.get("decision") or ""),
                        "note": str(item.get("note") or ""),
                        "reviewer": str(item.get("reviewer") or ""),
                        "reviewed_at": str(item.get("created_at") or ""),
                    }
                    for item in source["video_reviews"]
                ]
            if fusion_summary:
                report_ai_evidence["local_fusion_summary"] = _report_safe_value(fusion_summary)
            if reconstruction_provenance:
                report_ai_evidence["reconstruction_provenance"] = _report_safe_value(reconstruction_provenance)
            generated = legacy_bridge.generate_clinical_report(
                output_dir,
                dict(exam),
                safe_media,
                report_ai_evidence,
                raw_ocr.get("structured") or raw_ocr.get("fields") or {},
                doctor_review,
            )
            if request.format in {"pdf", "docx"}:
                txt_path = Path(str(generated.get("txt_path") or "")).resolve()
                expected_txt_hash = str(generated.get("txt_file_hash") or "").lower()
                if not txt_path.is_file() or not txt_path.is_relative_to(output_dir.resolve()):
                    raise CaseServiceError("REPORT_GENERATION_FAILED", "本地复核确认报告文本来源无效，已阻止 PDF 或 Word 导出。")
                try:
                    verified_text_bytes = txt_path.read_bytes()
                    verified_text = verified_text_bytes.decode("utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    raise CaseServiceError(
                        "REPORT_INTEGRITY_FAILED",
                        "PDF 或 Word 导出前的复核报告文本无法读取，已阻止生成。",
                    ) from exc
                if len(expected_txt_hash) != 64 or sha256(verified_text_bytes).hexdigest() != expected_txt_hash:
                    raise CaseServiceError(
                        "REPORT_INTEGRITY_FAILED",
                        "PDF 或 Word 导出前的复核报告文本完整性校验失败，已阻止生成。",
                    )
                generated.update(document_export.export_report_document(
                    request.format,
                    txt_path,
                    output_dir,
                    visual_assets,
                    verified_text=verified_text,
                ))
            file_key = {
                "html": "html_path",
                "json": "json_path",
                "txt": "txt_path",
                "pdf": "pdf_path",
                "docx": "docx_path",
            }[request.format]
            output_file = Path(str(generated.get(file_key) or "")).resolve()
            if not output_file.is_file() or not output_file.is_relative_to(output_dir.resolve()):
                raise CaseServiceError("REPORT_GENERATION_FAILED", "本地复核确认报告未生成有效文件。", retryable=True)
            output_bytes = output_file.read_bytes()
            output_hash = sha256(output_bytes).hexdigest()
            generated_hash = str(generated.get(f"{request.format}_file_hash") or "")
            if not generated_hash or output_hash != generated_hash:
                raise CaseServiceError("REPORT_INTEGRITY_FAILED", "本地复核确认报告完整性校验失败，已阻止下载。")
            report_status = "signed" if review_is_signed else "draft"
            report_content = {
                "export_id": export_id,
                "format": request.format,
                "report_status": report_status,
                "rendered_report_status": str(generated.get("report_status") or "复核草稿"),
                "content_hash": str(generated.get("content_hash") or ""),
                "artifact_hashes": {
                    "html": str(generated.get("html_file_hash") or ""),
                    "json": str(generated.get("json_file_hash") or ""),
                    "txt": str(generated.get("txt_file_hash") or ""),
                    "pdf": str(generated.get("pdf_file_hash") or ""),
                    "docx": str(generated.get("docx_file_hash") or ""),
                },
                "download_artifact_hash": output_hash,
                "source_type": source["source_type"],
                "ai_run_id": str(latest_run.get("ai_run_id") or "") if latest_run is not None else None,
                "review_id": str(review.get("review_id") or ""),
                "media_id": str(current_media.get("media_id") or "") if current_media is not None else "",
                "exam_info_hash": str(exam.get("info_hash") or ""),
                "source_hash": str(current_media.get("source_hash") or "") if current_media is not None else "",
            }
            if external_draft_id:
                report_content.update(
                    external_ai_draft_id=external_draft_id,
                    external_ai_review_state=external_ai_assistance[0]["review_state"],
                    external_ai_output_sha256=external_ai_assistance[0]["output_sha256"],
                    external_ai_source_type=report_cloud_source["source_type"],
                    external_ai_source_id=report_cloud_source["source_id"],
                    external_ai_source_hash=report_cloud_source["source_hash"],
                )
            if source["source_type"] == "ocr_document" and bound_document is not None:
                report_content.update(
                    ocr_document_id=str(bound_document.get("ocr_document_id") or ""),
                    ocr_source_hash=str(bound_document.get("source_hash") or ""),
                    ocr_extracted_text_hash=str(bound_document.get("extracted_text_hash") or ""),
                    ocr_result_hash=str(bound_document.get("result_hash") or ""),
                )
            elif bound_document is not None and request.fusion_confirmation_id:
                report_content.update(
                    ocr_document_id=request.ocr_document_id,
                    ocr_source_hash=str(bound_document.get("source_hash") or ""),
                    ocr_extracted_text_hash=str(bound_document.get("extracted_text_hash") or ""),
                    fusion_confirmation_id=request.fusion_confirmation_id,
                )
            if source["source_type"] == "video_keyframe_reviews":
                report_content.update(
                    video_ai_run_id=source["video_ai_run_id"],
                    video_source_hash=source["video_source_hash"],
                    video_keyframe_reviews=source["video_binding"],
                )
            if reconstruction_record is not None:
                report_content.update(
                    reconstruction_id=str(reconstruction_record.get("reconstruction_id") or ""),
                    reconstruction_result_hash=str(reconstruction_record.get("result_hash") or ""),
                    reconstruction_source_hash=str(reconstruction_provenance.get("source_video_sha256") or ""),
                    reconstruction_confirmed=True,
                    reconstruction_confirmed_by=str(review.get("reviewer") or ""),
                )
            html_path = Path(str(generated.get("html_path") or "")).resolve()
            expected_html_hash = str(generated.get("html_file_hash") or "").lower()
            if not html_path.is_file() or not html_path.is_relative_to(output_dir.resolve()):
                raise CaseServiceError("REPORT_GENERATION_FAILED", "报告预览文件不属于本次导出，已阻止显示。")
            html_bytes = html_path.read_bytes()
            if sha256(html_bytes).hexdigest() != expected_html_hash:
                raise CaseServiceError("REPORT_INTEGRITY_FAILED", "报告预览完整性校验失败，已阻止显示。")
            preview_html = html_bytes.decode("utf-8")
            mime_type = {
                "html": "text/html",
                "json": "application/json",
                "txt": "text/plain",
                "pdf": "application/pdf",
                "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            }[request.format]
            stored_report = store.create_report(
                request.exam_id,
                report_content,
                status=report_status,
                review_id=str(review.get("review_id") or ""),
                fusion_confirmation_id=request.fusion_confirmation_id,
                signer=str(review.get("reviewer") or "") if report_status == "signed" else "",
                actor="tauri-local-api",
            )
            report_committed = True
            _verified_report_binding(store, stored_report, str(stored_report.get("report_id") or ""))
            return {
                "exam_id": request.exam_id,
                "export_id": export_id,
                "report_id": str(stored_report.get("report_id") or ""),
                "format": request.format,
                "ai_run_id": str(latest_run.get("ai_run_id") or "") if latest_run is not None else None,
                "review_id": str(review.get("review_id") or ""),
                "ocr_document_id": request.ocr_document_id,
                "fusion_confirmation_id": request.fusion_confirmation_id,
                "reconstruction_id": (
                    str(reconstruction_record.get("reconstruction_id") or "") or None
                    if reconstruction_record is not None
                    else None
                ),
                "external_ai_draft_id": external_draft_id,
                "file_name": output_file.name,
                "mime_type": mime_type,
                "content_base64": base64.b64encode(output_bytes).decode("ascii"),
                "content_sha256": output_hash,
                "preview_html": preview_html,
                "report_status": report_status,
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
            }
        except CaseServiceError as exc:
            if not report_committed:
                try:
                    _cleanup_uncommitted_report(output_dir)
                except CaseServiceError as cleanup_error:
                    raise cleanup_error from exc
            raise
        except legacy_bridge.LegacyBridgeError as exc:
            if not report_committed:
                try:
                    _cleanup_uncommitted_report(output_dir)
                except CaseServiceError as cleanup_error:
                    raise cleanup_error from exc
            raise
        except Exception as exc:
            if not report_committed:
                try:
                    _cleanup_uncommitted_report(output_dir)
                except CaseServiceError as cleanup_error:
                    raise cleanup_error from exc
            self._raise_storage(exc)

    def get_report_artifact(self, report_id: str) -> dict[str, Any]:
        """Return one audited historical report without exposing its local path."""

        try:
            store = self._store()
            report = store.get_report(report_id)
            content = _verified_report_binding(store, report, report_id)
            stored_report_id = str(report.get("report_id") or "")
            exam_id = str(report.get("exam_id") or "")
            ai_run_id = str(content.get("ai_run_id") or "") or None
            review_id = str(report.get("review_id") or content.get("review_id") or "")
            export_id = str(content.get("export_id") or "")
            report_format = str(content.get("format") or "").lower()
            expected_hash = str(content.get("download_artifact_hash") or "").lower()
            if not _EXPORT_ID.fullmatch(export_id) or report_format not in _REPORT_FORMATS:
                raise CaseServiceError("REPORT_ARTIFACT_UNAVAILABLE", "该历史报告缺少可验证的本地导出记录。")
            if len(expected_hash) != 64 or any(character not in "0123456789abcdef" for character in expected_hash):
                raise CaseServiceError("REPORT_INTEGRITY_FAILED", "该历史报告缺少有效的文件完整性哈希。")
            data_root = Path(os.environ.get("ENDOSCOPY_AI_DATA_DIR") or legacy_bridge.legacy_root()).expanduser().resolve()
            exports_root = (data_root / "exports").resolve()
            output_dir = (exports_root / export_id).resolve()
            if not output_dir.is_relative_to(exports_root) or not output_dir.is_dir():
                raise CaseServiceError("REPORT_ARTIFACT_UNAVAILABLE", "该历史报告文件已移动或不可用。", retryable=True)
            candidates = [
                path.resolve()
                for path in output_dir.glob(f"*.{report_format}")
                if path.is_file() and path.resolve().is_relative_to(output_dir)
            ]
            if len(candidates) != 1:
                raise CaseServiceError("REPORT_ARTIFACT_AMBIGUOUS", "历史报告文件数量异常，已阻止打开。")
            output_file = candidates[0]
            output_bytes = output_file.read_bytes()
            output_hash = sha256(output_bytes).hexdigest()
            if output_hash != expected_hash:
                raise CaseServiceError("REPORT_INTEGRITY_FAILED", "历史报告文件完整性校验失败，已阻止打开。")
            preview_html = ""
            html_candidates = [
                path.resolve()
                for path in output_dir.glob("*.html")
                if path.is_file() and path.resolve().is_relative_to(output_dir)
            ]
            artifact_hashes = _json_object(content.get("artifact_hashes"))
            expected_html_hash = str(artifact_hashes.get("html") or "").lower()
            if len(html_candidates) == 1 and len(expected_html_hash) == 64:
                html_bytes = html_candidates[0].read_bytes()
                if sha256(html_bytes).hexdigest() == expected_html_hash:
                    preview_html = html_bytes.decode("utf-8")
            mime_type = {
                "html": "text/html",
                "json": "application/json",
                "txt": "text/plain",
                "pdf": "application/pdf",
                "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            }[report_format]
            return {
                "exam_id": exam_id,
                "export_id": export_id,
                "report_id": stored_report_id,
                "format": report_format,
                "ai_run_id": ai_run_id,
                "review_id": review_id,
                "ocr_document_id": str(content.get("ocr_document_id") or "") or None,
                "fusion_confirmation_id": str(report.get("fusion_confirmation_id") or content.get("fusion_confirmation_id") or "") or None,
                "reconstruction_id": str(content.get("reconstruction_id") or "") or None,
                "external_ai_draft_id": str(content.get("external_ai_draft_id") or "") or None,
                "file_name": output_file.name,
                "mime_type": mime_type,
                "content_base64": base64.b64encode(output_bytes).decode("ascii"),
                "content_sha256": output_hash,
                "preview_html": preview_html,
                "report_status": str(report.get("status") or "draft"),
                "generated_at": str(report.get("created_at") or ""),
                "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
            }
        except CaseServiceError as exc:
            if exc.code == "REPORT_NOT_FOUND":
                raise CaseServiceError("REPORT_ARTIFACT_UNAVAILABLE", "历史报告工件不可用。") from exc
            raise
        except legacy_bridge.LegacyBridgeError:
            raise
        except Exception as exc:
            self._raise_storage(exc)

    def _case_summary(self, exam: Mapping[str, Any]) -> dict[str, Any]:
        store = self._store()
        exam_id = str(exam["exam_id"])
        ai_runs = store.list_ai_runs(exam_id)
        documents = store.list_ocr_documents(exam_id)
        reports = store.list_reports(exam_id)
        verified_reports = _verified_bound_reports(store, reports)
        latest_run = _latest_verified(_completed_runs(ai_runs), _verified_ai_result)
        latest_document = _latest(_analyzed_documents(documents))
        raw_result = _verified_ai_result(latest_run) if latest_run else {}
        list_video_ai_runs = getattr(store, "list_video_ai_runs", None)
        video_runs = list_video_ai_runs(exam_id) if callable(list_video_ai_runs) else []
        latest_video_run = _latest(_completed_video_runs(video_runs))
        raw_video_result = _verified_video_ai_result(latest_video_run) if latest_video_run else {}
        latest_review = _latest_review_for_sources(
            store,
            exam_id,
            latest_run,
            latest_document,
            latest_video_run,
        )
        current_reviews = [latest_review] if latest_review is not None else []
        media_hash_by_id = {
            str(item.get("media_id") or ""): str(item.get("source_hash") or "").lower()
            for item in store.list_media(exam_id)
        }
        latest_image_runs_by_media: dict[str, dict[str, Any]] = {}
        for run in _completed_runs(ai_runs):
            media_id = str(run.get("media_id") or "")
            source_key = media_hash_by_id.get(media_id) or media_id
            if source_key:
                latest_image_runs_by_media[source_key] = run
        image_reviews = [
            _latest_verified(
                store.list_reviews(exam_id, ai_run_id=str(run.get("ai_run_id") or "")),
                _verified_review_evidence,
            )
            for run in latest_image_runs_by_media.values()
        ]
        current_review_ids = {str(row.get("review_id") or "") for row in current_reviews}
        valid_video_reviews = []
        current_video_run_id = str(
            (latest_video_run or {}).get("video_ai_run_id") or ""
        )
        for video_review in store.list_video_keyframe_reviews(exam_id):
            try:
                _verified_video_keyframe_review(video_review)
            except CaseServiceError:
                continue
            if (
                current_video_run_id
                and str(video_review.get("video_ai_run_id") or "")
                == current_video_run_id
            ):
                valid_video_reviews.append(video_review)
        completed_report = any(
            str(row.get("status")) in {"signed", "corrected", "archived"}
            and str(row.get("review_id") or "") in current_review_ids
            for row in verified_reports
        )
        signed_review = (
            bool(image_reviews)
            and all(
                review is not None and str(review.get("sign_status") or "") == "signed"
                for review in image_reviews
            )
        ) if latest_image_runs_by_media else any(str(row.get("sign_status")) == "signed" for row in current_reviews)
        completion_ready = signed_review if latest_image_runs_by_media else completed_report or signed_review
        status = "completed" if completion_ready else "review_draft" if current_reviews or valid_video_reviews else "pending_review" if latest_run or latest_video_run or latest_document else "pending_analysis"
        video_risks = [
            _risk_level(segment.get("risk_level"))
            for segment in raw_video_result.get("segments", [])
            if isinstance(segment, Mapping)
        ]
        video_risk = "high" if "high" in video_risks else "review" if "review" in video_risks else "low" if video_risks else None
        return {
            "exam_id": exam_id,
            "patient_display_name": _masked_patient_display(exam.get("patient_id")),
            "exam_type": str(exam.get("exam_type") or "") or None,
            "exam_date": str(exam.get("exam_time") or "") or None,
            "status": status,
            "risk_level": _risk_level(raw_result.get("risk_level")) or video_risk,
            "workspace_archived": bool(exam.get("workspace_archived", 0)),
        }

    def _case_detail(self, exam: Mapping[str, Any]) -> dict[str, Any]:
        store = self._store()
        summary = self._case_summary(exam)
        exam_id = str(exam["exam_id"])
        media = store.list_media(exam_id)
        ai_runs = store.list_ai_runs(exam_id)
        documents = store.list_ocr_documents(exam_id)
        reports = _verified_bound_reports(store, store.list_reports(exam_id))
        latest_run = _latest_verified(_completed_runs(ai_runs), _verified_ai_result)
        latest_document = _latest(_analyzed_documents(documents))
        list_video_ai_runs = getattr(store, "list_video_ai_runs", None)
        video_runs = list_video_ai_runs(exam_id) if callable(list_video_ai_runs) else []
        latest_video_run = _latest(_completed_video_runs(video_runs))
        latest_review = _latest_review_for_sources(
            store,
            exam_id,
            latest_run,
            latest_document,
            latest_video_run,
        )
        current_reviews = [latest_review] if latest_review is not None else []
        integrity_notices: list[str] = []
        image_analyses: list[dict[str, Any]] = []
        media_by_id = {str(item.get("media_id") or ""): item for item in media}
        latest_runs_by_media: dict[str, dict[str, Any]] = {}
        for run in _completed_runs(ai_runs):
            media_id = str(run.get("media_id") or "")
            source_key = str(media_by_id.get(media_id, {}).get("source_hash") or "").lower() or media_id
            if source_key:
                latest_runs_by_media[source_key] = run
        for run in latest_runs_by_media.values():
            try:
                raw = _verified_ai_result(run)
            except CaseServiceError:
                integrity_notices.append("一条历史图像 AI 结果未通过完整性校验，已禁止展示。")
                continue
            media_id = str(run.get("media_id") or "")
            related_media = media_by_id.get(media_id, {})
            source_path = str(related_media.get("source_path") or "")
            source_hash = str(related_media.get("source_hash") or "").lower()
            normalized = legacy_bridge.normalize_image_result(
                raw,
                f"stored-{run['ai_run_id']}",
                source_path,
                exam_id,
            )
            normalized["persistence"] = {
                "exam_id": exam_id,
                "media_id": media_id or None,
                "ai_run_id": str(run.get("ai_run_id") or "") or None,
                "source_hash": str(run.get("result_hash") or "").lower() or None,
                "stored": True,
                "message": "该结果来自本地病例库的原始 AI 运行记录。",
            }
            review = _latest_verified(
                store.list_reviews(exam_id, ai_run_id=str(run.get("ai_run_id") or "")),
                _verified_review_evidence,
            )
            image_analyses.append({
                "media_id": media_id,
                "ai_run_id": str(run.get("ai_run_id") or ""),
                "source_hash": source_hash or None,
                "file_name": Path(source_path).name or "已归档内镜图片",
                "created_at": str(run.get("created_at") or related_media.get("created_at") or ""),
                "analysis": normalized,
                "review": self._review_response(review) if review is not None else None,
            })
        ai_analysis = image_analyses[-1]["analysis"] if image_analyses else None
        video_analysis = None
        if latest_video_run is not None:
            try:
                video_analysis = _verified_video_ai_result(latest_video_run)
                video_source_binding_hash = None
                try:
                    video_source_binding_hash = _current_external_ai_source(
                        store,
                        exam_id,
                        "video_review_bundle",
                    )["source_hash"]
                except CaseServiceError:
                    # A video AI run is still viewable before the doctor has
                    # completed a keyframe/segment review. Cloud assistance
                    # remains unavailable until that auditable bundle exists.
                    pass
                video_analysis["persistence"] = {
                    "exam_id": exam_id,
                    "video_ai_run_id": str(latest_video_run.get("video_ai_run_id") or "") or None,
                    "source_hash": video_source_binding_hash,
                    "stored": True,
                    "message": "该结果来自本地病例库的视频 AI 运行记录。",
                }
            except CaseServiceError:
                integrity_notices.append(
                    "一条历史视频 AI 结果未通过完整性校验，已禁止展示和进入报告。"
                )
        ocr_analysis = None
        if latest_document is not None:
            try:
                raw_ocr = _verified_ocr_result(latest_document)
            except CaseServiceError as exc:
                if exc.code != "OCR_RESULT_INTEGRITY_FAILED":
                    raise
                raw_ocr = {}
                integrity_notices.append("历史 OCR 结果缺少或未通过完整性校验，已禁止用于展示和正式报告；请重新导入报告并识别。")
            if raw_ocr:
                ocr_analysis = legacy_bridge.normalize_ocr_result(
                    raw_ocr,
                    f"stored-{latest_document['ocr_document_id']}",
                    str(latest_document.get("source_path") or ""),
                )
                ocr_analysis["persistence"] = {
                    "exam_id": exam_id,
                    "ocr_document_id": str(latest_document.get("ocr_document_id") or "") or None,
                    "source_hash": str(latest_document.get("result_hash") or "").lower() or None,
                    "stored": True,
                    "message": "该结果来自本地病例库的 OCR 记录。",
                }
        video_reviews: list[dict[str, Any]] = []
        current_video_run_id = str(
            (latest_video_run or {}).get("video_ai_run_id") or ""
        )
        for video_review in store.list_video_keyframe_reviews(exam_id):
            try:
                _verified_video_keyframe_review(video_review)
            except CaseServiceError:
                integrity_notices.append("一条历史视频关键帧复核未通过完整性校验，已禁止展示和进入训练候选。")
                continue
            if (
                current_video_run_id
                and str(video_review.get("video_ai_run_id") or "")
                == current_video_run_id
            ):
                video_reviews.append(self._video_keyframe_review_response(video_review))
        reconstruction_records: list[dict[str, Any]] = []
        list_reconstruction_records = getattr(store, "list_reconstruction_records", None)
        if callable(list_reconstruction_records):
            for record in list_reconstruction_records(exam_id):
                try:
                    reconstruction_records.append(self._reconstruction_record_summary(record))
                except CaseServiceError:
                    integrity_notices.append("一条历史空间重建记录未通过完整性校验，已禁止展示和进入正式报告。")
        training_candidates: list[dict[str, Any]] = []
        for candidate in store.list_training_candidates(exam_id=exam_id):
            try:
                training_candidates.append(self._training_candidate_response(candidate))
            except CaseServiceError:
                integrity_notices.append("一条训练候选记录未通过完整性校验，已禁止质控和导出。")
        return {
            **summary,
            "imported_media_count": len(media),
            "ai_analysis": ai_analysis,
            "image_analyses": image_analyses,
            "video_analysis": video_analysis,
            "ocr_analysis": ocr_analysis,
            "integrity_notices": integrity_notices,
            # A doctor review is displayed only beside the exact AI run it
            # reviewed.  Historical reviews are retained in SQLite but are not
            # silently relabeled as the verdict for a newer analysis.
            "review": self._review_response(_latest(current_reviews)) if current_reviews else None,
            "video_keyframe_reviews": video_reviews,
            "reconstruction_records": reconstruction_records,
            "training_candidates": training_candidates,
            "reports": [self._report_summary(report) for report in reports],
        }

    @staticmethod
    def _reconstruction_record_summary(record: Mapping[str, Any]) -> dict[str, Any]:
        provenance = _verified_reconstruction_provenance(record)
        quality = provenance.get("reconstruction_quality")
        if not isinstance(quality, Mapping):
            raise CaseServiceError("RECONSTRUCTION_QUALITY_MISSING", "空间重建记录缺少质量门记录，已禁止展示。")
        quality_state = str(quality.get("state") or "")
        if quality_state not in {"relative_map_candidate", "relative_map_only"}:
            raise CaseServiceError("RECONSTRUCTION_QUALITY_INVALID", "空间重建记录的质量状态不在允许范围内，已禁止展示。")
        window_start = provenance.get("source_window_start_ms")
        window_end = provenance.get("source_window_end_ms")
        frame_count = provenance.get("frame_count_used")
        accepted_pairs = provenance.get("accepted_pairs")
        if not all(isinstance(value, int) and not isinstance(value, bool) for value in (window_start, window_end, frame_count, accepted_pairs)):
            raise CaseServiceError("RECONSTRUCTION_PROVENANCE_INVALID", "空间重建记录的帧窗口不完整，已禁止展示。")
        if window_start < 0 or window_end <= window_start or frame_count < 1 or accepted_pairs < 0:
            raise CaseServiceError("RECONSTRUCTION_PROVENANCE_INVALID", "空间重建记录的帧窗口无效，已禁止展示。")
        score = quality.get("score")
        valid_frames = quality.get("valid_frames")
        checked_frames = quality.get("checked_frames")
        if not isinstance(score, (int, float)) or isinstance(score, bool) or not 0 <= float(score) <= 100:
            raise CaseServiceError("RECONSTRUCTION_QUALITY_INVALID", "空间重建记录缺少有效质量分，已禁止展示。")
        if not all(isinstance(value, int) and not isinstance(value, bool) and value >= 0 for value in (valid_frames, checked_frames)):
            raise CaseServiceError("RECONSTRUCTION_QUALITY_INVALID", "空间重建记录缺少有效帧计数，已禁止展示。")
        return {
            "reconstruction_id": str(record.get("reconstruction_id") or ""),
            "video_source_hash": str(record.get("video_source_hash") or "").lower(),
            "source_window_start_ms": window_start,
            "source_window_end_ms": window_end,
            "frame_count_used": frame_count,
            "accepted_pairs": accepted_pairs,
            "calibration_used": bool(provenance.get("calibration_used")),
            "quality_state": quality_state,
            "quality_score": float(score),
            "valid_frames": valid_frames,
            "checked_frames": checked_frames,
            "created_at": str(record.get("created_at") or ""),
        }

    @staticmethod
    def _report_summary(report: Mapping[str, Any]) -> dict[str, Any]:
        integrity_status = str(report.get("_integrity_status") or "verified")
        try:
            content = _verified_report_content(report)
        except CaseServiceError:
            content = {}
            integrity_status = "warning"
        report_format = str(content.get("format") or "").lower()
        return {
            "report_id": str(report.get("report_id") or ""),
            "revision": int(report.get("revision") or 1),
            "status": str(report.get("status") or "draft"),
            "format": report_format if report_format in _REPORT_FORMATS else None,
            "review_id": str(report.get("review_id") or "") or None,
            "ai_run_id": str(content.get("ai_run_id") or "") or None,
            "includes_ocr": bool(content.get("ocr_document_id")),
            "created_at": str(report.get("created_at") or ""),
            "integrity_status": integrity_status,
            "integrity_message": str(report.get("_integrity_message") or ""),
        }

    @staticmethod
    def _review_response(review: Mapping[str, Any] | None) -> dict[str, Any] | None:
        if review is None:
            return None
        evidence, doctor_clinical = _verified_review_content(review)
        decision = str(evidence.get("decision") or "pending")
        if decision not in {"pending", "confirmed", "excluded", "quality_insufficient", "needs_more_data"}:
            decision = "pending"
        external_refs = evidence.get("external_ai_drafts")
        external_ai_draft_ids = [
            str(item.get("draft_id") or "")
            for item in external_refs
            if isinstance(item, Mapping) and str(item.get("draft_id") or "")
        ] if isinstance(external_refs, list) else []
        return {
            "review_id": str(review["review_id"]),
            "ai_run_id": str(review.get("ai_run_id") or "") or None,
            "ocr_document_id": str(evidence.get("ocr_document_id") or "") or None,
            "lesion_id": str(review.get("lesion_id") or "") or None,
            "revision": int(review.get("revision") or 1),
            "sign_status": str(review.get("sign_status") or "draft"),
            "exam_id": str(review["exam_id"]),
            "decision": decision,
            "note": str(evidence.get("note") or ""),
            "conclusion": str(review.get("conclusion") or ""),
            "evidence": str(evidence.get("doctor_evidence") or ""),
            "doctor_result": str(
                doctor_clinical.get("doctor_result") or "not_documented"
            ),
            "recommendations": list(doctor_clinical.get("recommendations") or []),
            "disposition_advice": str(
                doctor_clinical.get("disposition_advice") or ""
            ),
            "structured_lesions": list(
                doctor_clinical.get("structured_lesions") or []
            ),
            "reviewed_by": str(review.get("reviewer") or "") or None,
            "reviewed_at": str(review.get("signed_at") or review.get("created_at") or ""),
            "external_ai_draft_ids": external_ai_draft_ids,
        }

    @staticmethod
    def _video_keyframe_review_response(review: Mapping[str, Any]) -> dict[str, Any]:
        _verified_video_keyframe_review(review)
        return {
            "keyframe_review_id": str(review.get("keyframe_review_id") or ""),
            "exam_id": str(review.get("exam_id") or ""),
            "video_ai_run_id": str(review.get("video_ai_run_id") or ""),
            "frame_index": int(review.get("frame_index") or 0),
            "timestamp_ms": int(review.get("timestamp_ms") or 0),
            "label": str(review.get("label") or "other"),
            "decision": str(review.get("decision") or "pending"),
            "note": str(review.get("note") or ""),
            "reviewed_by": str(review.get("reviewer") or ""),
            "training_candidate": bool(review.get("training_candidate")),
            "reviewed_at": str(review.get("created_at") or ""),
            "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
        }

    @staticmethod
    def _training_candidate_response(candidate: Mapping[str, Any]) -> dict[str, Any]:
        _verified_training_candidate(candidate)
        return {
            "candidate_id": str(candidate.get("candidate_id") or ""),
            "exam_id": str(candidate.get("exam_id") or ""),
            "source_type": str(candidate.get("source_type") or "video_keyframe"),
            "source_review_id": str(candidate.get("source_review_id") or ""),
            "label": str(candidate.get("label") or ""),
            "doctor_decision": str(candidate.get("doctor_decision") or ""),
            "qc_status": str(candidate.get("qc_status") or "pending"),
            "qc_note": str(candidate.get("qc_note") or ""),
            "qc_by": str(candidate.get("qc_by") or ""),
            "qc_at": str(candidate.get("qc_at") or ""),
            "dataset_version": str(candidate.get("dataset_version") or ""),
            "created_at": str(candidate.get("created_at") or ""),
            "notice": "训练候选不会自动训练或替换模型，必须经过质控、脱敏和独立验证。",
        }
