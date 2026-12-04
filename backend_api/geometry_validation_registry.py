"""Local registry for de-identified geometry-validation evidence.

This is deliberately a research intake boundary, not a patient-mesh switch.
It records only pseudonymous IDs and integrity evidence for a video window,
calibration, independent geometry truth and scientific review.  A registry
entry cannot issue dense-fusion authorization and cannot enable a clinical
measurement or a patient mesh.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from threading import RLock
from typing import Any, Literal, Mapping


REGISTRY_SCHEMA_VERSION = 1
CLINICAL_SCOPE = "research_validation_only_not_for_patient_mesh_or_measurement"
_CASE_ID = re.compile(r"^GEO-[A-Z0-9][A-Z0-9_-]{5,79}$")
_REFERENCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{3,127}$")
_HASH = re.compile(r"^[0-9a-f]{64}$")
_TRUTH_MODALITIES = {
    "3d_scan",
    "ct",
    "stereo_depth",
    "structured_light",
    "validated_simulator",
    "calibrated_phantom",
}


class GeometryValidationRegistryError(ValueError):
    """Raised when a record cannot prove it is safe for research validation."""


@dataclass(frozen=True)
class GeometryValidationRecord:
    study_case_id: str
    source_video_sha256: str
    calibration_profile_id: str
    calibration_profile_sha256: str
    truth_modality: str
    truth_reference_id: str
    truth_manifest_sha256: str
    quality_report_sha256: str
    candidate_checkpoint_sha256: str
    authorization_reference: str
    reviewer_reference: str
    reviewed_at: str
    clinical_scope: Literal["research_validation_only_not_for_patient_mesh_or_measurement"]

    def public_dict(self) -> dict[str, str]:
        return {
            "study_case_id": self.study_case_id,
            "source_video_sha256": self.source_video_sha256,
            "calibration_profile_id": self.calibration_profile_id,
            "calibration_profile_sha256": self.calibration_profile_sha256,
            "truth_modality": self.truth_modality,
            "truth_reference_id": self.truth_reference_id,
            "truth_manifest_sha256": self.truth_manifest_sha256,
            "quality_report_sha256": self.quality_report_sha256,
            "candidate_checkpoint_sha256": self.candidate_checkpoint_sha256,
            "authorization_reference": self.authorization_reference,
            "reviewer_reference": self.reviewer_reference,
            "reviewed_at": self.reviewed_at,
            "clinical_scope": self.clinical_scope,
        }


class GeometryValidationRegistry:
    """Atomic local store for research-only geometry evidence.

    Source media paths and patient identifiers are intentionally absent from
    the schema.  The separately governed data vault must resolve hashes when a
    benchmark is actually run.
    """

    def __init__(self, destination: Path) -> None:
        self._destination = destination.resolve()
        self._lock = RLock()

    def list_records(self) -> list[GeometryValidationRecord]:
        with self._lock:
            records = self._read()
        return sorted(records.values(), key=lambda record: record.study_case_id)

    def register(self, payload: Mapping[str, Any]) -> GeometryValidationRecord:
        record = record_from_payload(payload)
        with self._lock:
            records = self._read()
            previous = records.get(record.study_case_id)
            if previous is not None and previous != record:
                raise GeometryValidationRegistryError(
                    "A geometry validation case ID is immutable; register a new pseudonymous study ID for changed evidence."
                )
            records[record.study_case_id] = record
            self._write(records)
        return record

    def _read(self) -> dict[str, GeometryValidationRecord]:
        if not self._destination.exists():
            return {}
        try:
            document = json.loads(self._destination.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise GeometryValidationRegistryError("Geometry validation registry is unreadable.") from exc
        if not isinstance(document, dict) or document.get("schema_version") != REGISTRY_SCHEMA_VERSION:
            raise GeometryValidationRegistryError("Geometry validation registry has an invalid schema.")
        raw_records = document.get("records")
        if not isinstance(raw_records, list):
            raise GeometryValidationRegistryError("Geometry validation registry records are invalid.")
        result: dict[str, GeometryValidationRecord] = {}
        for raw in raw_records:
            if not isinstance(raw, dict):
                raise GeometryValidationRegistryError("Geometry validation registry contains an invalid record.")
            record = record_from_payload(raw)
            if record.study_case_id in result:
                raise GeometryValidationRegistryError("Geometry validation registry contains duplicate study IDs.")
            result[record.study_case_id] = record
        return result

    def _write(self, records: Mapping[str, GeometryValidationRecord]) -> None:
        self._destination.parent.mkdir(parents=True, exist_ok=True)
        document = {
            "schema_version": REGISTRY_SCHEMA_VERSION,
            "notice": "Research validation evidence only. This registry cannot authorize a patient mesh, metric measurement, diagnosis, or treatment decision.",
            "records": [record.public_dict() for record in sorted(records.values(), key=lambda item: item.study_case_id)],
        }
        temporary = self._destination.with_suffix(self._destination.suffix + ".tmp")
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self._destination)


def record_from_payload(payload: Mapping[str, Any]) -> GeometryValidationRecord:
    if not isinstance(payload, Mapping):
        raise GeometryValidationRegistryError("Geometry validation record must be an object.")
    if "patient_name" in payload or "patient_id" in payload or "medical_record_number" in payload:
        raise GeometryValidationRegistryError("Patient identifiers are not allowed in the geometry validation registry.")
    scope = payload.get("clinical_scope")
    if scope != CLINICAL_SCOPE:
        raise GeometryValidationRegistryError("Only research-validation scope can enter this registry.")
    truth_modality = str(payload.get("truth_modality") or "")
    if truth_modality not in _TRUTH_MODALITIES:
        raise GeometryValidationRegistryError("Geometry truth modality is not independently verifiable.")
    reviewed_at = _timestamp(payload.get("reviewed_at"), "reviewed_at")
    return GeometryValidationRecord(
        study_case_id=_reference(payload.get("study_case_id"), "study_case_id", _CASE_ID),
        source_video_sha256=_hash(payload.get("source_video_sha256"), "source_video_sha256"),
        calibration_profile_id=_reference(payload.get("calibration_profile_id"), "calibration_profile_id", _REFERENCE_ID),
        calibration_profile_sha256=_hash(payload.get("calibration_profile_sha256"), "calibration_profile_sha256"),
        truth_modality=truth_modality,
        truth_reference_id=_reference(payload.get("truth_reference_id"), "truth_reference_id", _REFERENCE_ID),
        truth_manifest_sha256=_hash(payload.get("truth_manifest_sha256"), "truth_manifest_sha256"),
        quality_report_sha256=_hash(payload.get("quality_report_sha256"), "quality_report_sha256"),
        candidate_checkpoint_sha256=_hash(payload.get("candidate_checkpoint_sha256"), "candidate_checkpoint_sha256"),
        authorization_reference=_reference(payload.get("authorization_reference"), "authorization_reference", _REFERENCE_ID),
        reviewer_reference=_reference(payload.get("reviewer_reference"), "reviewer_reference", _REFERENCE_ID),
        reviewed_at=reviewed_at,
        clinical_scope=CLINICAL_SCOPE,
    )


def _reference(value: Any, field: str, pattern: re.Pattern[str]) -> str:
    text = str(value or "").strip()
    if not pattern.fullmatch(text):
        raise GeometryValidationRegistryError(f"{field} is invalid.")
    return text


def _hash(value: Any, field: str) -> str:
    text = str(value or "").strip().lower()
    if not _HASH.fullmatch(text):
        raise GeometryValidationRegistryError(f"{field} must be a SHA-256 hash.")
    return text


def _timestamp(value: Any, field: str) -> str:
    text = str(value or "").strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise GeometryValidationRegistryError(f"{field} must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None or parsed > datetime.now(timezone.utc):
        raise GeometryValidationRegistryError(f"{field} must be a non-future timezone-aware timestamp.")
    return parsed.isoformat(timespec="seconds")
