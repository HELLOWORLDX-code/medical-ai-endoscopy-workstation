"""Audit intake for a future C3VDv2 official-loader equivalence experiment.

This module does not project data, enable a model, or unlock a mesh. It only
checks that the evidence record names immutable local inputs, three or more
paired frames, numerical comparison results, and an independent reviewer. A
valid intake record is still research evidence awaiting a separate manual gate.
"""

from __future__ import annotations

from datetime import datetime
from hashlib import md5, sha256
import math
from pathlib import Path
import re
from typing import Any


class C3VDv2LoaderEquivalenceIntakeError(ValueError):
    """Raised when a loader-equivalence evidence record is incomplete."""


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_GIT_COMMIT = re.compile(r"^[0-9a-f]{40}$")


def validate_loader_equivalence_intake(
    record: dict[str, Any],
    *,
    archive: Path,
    official_loader_source: Path,
) -> dict[str, Any]:
    """Validate a manifest for manual C3VDv2 loader-equivalence review.

    The caller must provide a checksum-locked archive plus a source file from
    an immutable official-loader checkout. A passing result is deliberately not
    a runtime admission and cannot turn on any patient reconstruction path.
    """
    if not isinstance(record, dict) or record.get("schema_version") != 1:
        raise C3VDv2LoaderEquivalenceIntakeError("Equivalence record must use schema_version 1.")
    if record.get("dataset_id") != "C3VDv2":
        raise C3VDv2LoaderEquivalenceIntakeError("Equivalence record must name C3VDv2.")
    if not archive.is_file() or not official_loader_source.is_file() or archive.stat().st_size <= 0 or official_loader_source.stat().st_size <= 0:
        raise C3VDv2LoaderEquivalenceIntakeError("Archive and official loader source must both exist locally.")

    _match_hash(record.get("archive_sha256"), _hash(archive, "sha256"), "archive_sha256")
    _match_hash(record.get("archive_md5"), _hash(archive, "md5"), "archive_md5", length=32)
    loader = _object(record.get("official_loader"), "official_loader")
    source_url = _text(loader.get("repository_url"), "official_loader.repository_url")
    if source_url.rstrip("/") not in {"https://github.com/DurrLab/C3VD", "https://github.com/DurrLab/C3VD.git"}:
        raise C3VDv2LoaderEquivalenceIntakeError("official_loader.repository_url must point to the DurrLab C3VD source.")
    commit = _text(loader.get("immutable_commit"), "official_loader.immutable_commit").lower()
    if not _GIT_COMMIT.fullmatch(commit):
        raise C3VDv2LoaderEquivalenceIntakeError("official_loader.immutable_commit must be a full 40-character commit hash.")
    _match_hash(loader.get("source_sha256"), _hash(official_loader_source, "sha256"), "official_loader.source_sha256")

    pose = _object(record.get("pose_contract"), "pose_contract")
    if pose != {
        "record_layout": "timestamp_plus_16",
        "timestamp_unit": "seconds",
        "matrix_storage": "column_major",
    }:
        raise C3VDv2LoaderEquivalenceIntakeError("pose_contract must explicitly declare timestamped column-major C3VD pose records.")

    thresholds = _object(record.get("comparison_thresholds"), "comparison_thresholds")
    max_origin = _bounded_number(thresholds.get("max_camera_origin_error_mm"), "max_camera_origin_error_mm", 0.0, 1.0)
    max_surface = _bounded_number(thresholds.get("max_point_surface_error_mm"), "max_point_surface_error_mm", 0.0, 2.0)
    max_reprojection = _bounded_number(thresholds.get("max_reprojection_error_px"), "max_reprojection_error_px", 0.0, 2.0)

    frames = record.get("frames")
    if not isinstance(frames, list) or len(frames) < 3:
        raise C3VDv2LoaderEquivalenceIntakeError("At least three paired frame comparisons are required.")
    seen_indices: set[int] = set()
    for frame in frames:
        item = _object(frame, "frame")
        index = item.get("frame_index")
        if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index in seen_indices:
            raise C3VDv2LoaderEquivalenceIntakeError("Frame indices must be unique non-negative integers.")
        seen_indices.add(index)
        _bounded_number(item.get("timestamp_seconds"), "timestamp_seconds", 0.0, 1_000_000.0)
        _hex(item.get("rgb_sha256"), "rgb_sha256", 64)
        _hex(item.get("official_projection_sha256"), "official_projection_sha256", 64)
        _hex(item.get("adapter_projection_sha256"), "adapter_projection_sha256", 64)
        if _bounded_number(item.get("camera_origin_error_mm"), "camera_origin_error_mm", 0.0, max_origin) > max_origin:
            raise C3VDv2LoaderEquivalenceIntakeError("Camera-origin comparison exceeds its declared threshold.")
        if _bounded_number(item.get("point_surface_error_mm"), "point_surface_error_mm", 0.0, max_surface) > max_surface:
            raise C3VDv2LoaderEquivalenceIntakeError("Point-surface comparison exceeds its declared threshold.")
        if _bounded_number(item.get("reprojection_error_px"), "reprojection_error_px", 0.0, max_reprojection) > max_reprojection:
            raise C3VDv2LoaderEquivalenceIntakeError("Pixel reprojection comparison exceeds its declared threshold.")

    review = _object(record.get("independent_review"), "independent_review")
    _text(review.get("reviewer_id"), "independent_review.reviewer_id")
    if review.get("independent_from_adapter_author") is not True:
        raise C3VDv2LoaderEquivalenceIntakeError("Independent review must attest separation from the adapter author.")
    _iso_timestamp(review.get("reviewed_at"), "independent_review.reviewed_at")
    return {
        "dataset_id": "C3VDv2",
        "frame_count": len(frames),
        "archive_sha256": _hash(archive, "sha256"),
        "official_loader_source_sha256": _hash(official_loader_source, "sha256"),
        "status": "evidence_complete_pending_manual_runtime_admission",
        "clinical_scope": "research_evidence_only_no_patient_mesh_or_measurement",
    }


def _object(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise C3VDv2LoaderEquivalenceIntakeError(f"{name} must be an object.")
    return value


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise C3VDv2LoaderEquivalenceIntakeError(f"{name} must be a non-empty string.")
    return value.strip()


def _hex(value: Any, name: str, length: int) -> str:
    text = _text(value, name).lower()
    pattern = _SHA256 if length == 64 else re.compile(r"^[0-9a-f]{32}$")
    if not pattern.fullmatch(text):
        raise C3VDv2LoaderEquivalenceIntakeError(f"{name} is not a valid hexadecimal checksum.")
    return text


def _match_hash(value: Any, actual: str, name: str, *, length: int = 64) -> None:
    if _hex(value, name, length) != actual:
        raise C3VDv2LoaderEquivalenceIntakeError(f"{name} does not match the local file.")


def _bounded_number(value: Any, name: str, minimum: float, maximum: float) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)):
        raise C3VDv2LoaderEquivalenceIntakeError(f"{name} must be a finite number.")
    number = float(value)
    if not minimum <= number <= maximum:
        raise C3VDv2LoaderEquivalenceIntakeError(f"{name} must be from {minimum} to {maximum}.")
    return number


def _iso_timestamp(value: Any, name: str) -> None:
    try:
        datetime.fromisoformat(_text(value, name).replace("Z", "+00:00"))
    except ValueError as exc:
        raise C3VDv2LoaderEquivalenceIntakeError(f"{name} must use ISO-8601 time.") from exc


def _hash(path: Path, algorithm: str) -> str:
    digest = sha256() if algorithm == "sha256" else md5()  # noqa: S324 - publisher MD5 is verified for provenance only.
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()
