"""Resolve immutable geometry truth bundles outside candidate control.

Candidate manifests may name a bundle ID, but must never name the truth
archive, calibration file, checksum, or lesion target.  Production resolution
uses the project-owned registry below; tests may inject another registry file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import md5, sha256
from pathlib import Path
from typing import Any

from .c3vdv2_loader_equivalence_intake import (
    C3VDv2LoaderEquivalenceIntakeError,
    validate_loader_equivalence_intake,
)


class GeometryTruthRegistryError(ValueError):
    pass


@dataclass(frozen=True)
class GeometryTruthBundle:
    bundle_id: str
    dataset_id: str
    archive: Path
    intrinsics: Path
    archive_md5: str
    intrinsics_sha256: str
    allowed_frame_indices: frozenset[int]
    stride: int
    source_url: str
    pose_equivalence_record: Path
    pose_equivalence_record_sha256: str


def resolve_geometry_truth_bundle(bundle_id: str, registry_path: Path | None = None) -> GeometryTruthBundle:
    registry = registry_path or Path(__file__).with_name("geometry_truth_registry.json")
    try:
        payload = json.loads(registry.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GeometryTruthRegistryError("Geometry truth registry is unreadable.") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != 2 or not isinstance(payload.get("bundles"), list):
        raise GeometryTruthRegistryError("Geometry truth registry has an invalid schema.")
    selected = next((item for item in payload["bundles"] if isinstance(item, dict) and item.get("bundle_id") == bundle_id), None)
    if selected is None:
        raise GeometryTruthRegistryError("The requested truth bundle is not registered by this project.")
    root = registry.parent.resolve()
    archive = _registered_file(root, selected.get("archive"), "archive")
    intrinsics = _registered_file(root, selected.get("intrinsics"), "intrinsics")
    archive_md5 = _hex(selected.get("archive_md5"), 32, "archive_md5")
    intrinsics_sha256 = _hex(selected.get("intrinsics_sha256"), 64, "intrinsics_sha256")
    if _hash(archive, "md5") != archive_md5 or _hash(intrinsics, "sha256") != intrinsics_sha256:
        raise GeometryTruthRegistryError("A registered truth bundle no longer matches its independent checksum.")
    equivalence_record = _registered_file(root, selected.get("pose_equivalence_record"), "pose_equivalence_record")
    equivalence_record_sha256 = _hex(selected.get("pose_equivalence_record_sha256"), 64, "pose_equivalence_record_sha256")
    if _hash(equivalence_record, "sha256") != equivalence_record_sha256:
        raise GeometryTruthRegistryError("The pose-equivalence evidence record no longer matches its independent checksum.")
    try:
        evidence = json.loads(equivalence_record.read_text(encoding="utf-8"))
        loader_source = _registered_file(root, evidence.get("official_loader_source_relative_path"), "official_loader_source")
        validate_loader_equivalence_intake(evidence, archive=archive, official_loader_source=loader_source)
    except (OSError, ValueError, C3VDv2LoaderEquivalenceIntakeError) as exc:
        raise GeometryTruthRegistryError("Registered truth bundle lacks valid official-loader pose-equivalence evidence.") from exc
    frame_indices = selected.get("allowed_frame_indices")
    if not isinstance(frame_indices, list) or not frame_indices or not all(isinstance(value, int) and value >= 0 for value in frame_indices):
        raise GeometryTruthRegistryError("Registered truth bundle has no fixed frame allow-list.")
    stride = selected.get("stride")
    if not isinstance(stride, int) or not 1 <= stride <= 64:
        raise GeometryTruthRegistryError("Registered truth bundle has an invalid sampling stride.")
    source_url = selected.get("source_url")
    if not isinstance(source_url, str) or not source_url.strip():
        raise GeometryTruthRegistryError("Registered truth bundle has no provenance URL.")
    return GeometryTruthBundle(
        bundle_id=bundle_id,
        dataset_id=str(selected.get("dataset_id") or ""),
        archive=archive,
        intrinsics=intrinsics,
        archive_md5=archive_md5,
        intrinsics_sha256=intrinsics_sha256,
        allowed_frame_indices=frozenset(frame_indices),
        stride=stride,
        source_url=source_url.strip(),
        pose_equivalence_record=equivalence_record,
        pose_equivalence_record_sha256=equivalence_record_sha256,
    )


def _registered_file(root: Path, value: Any, field: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise GeometryTruthRegistryError(f"Registered {field} path is invalid.")
    path = (root / value).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise GeometryTruthRegistryError(f"Registered {field} is unavailable.")
    return path


def _hex(value: Any, length: int, field: str) -> str:
    text = str(value or "").lower()
    if len(text) != length or any(char not in "0123456789abcdef" for char in text):
        raise GeometryTruthRegistryError(f"Registered {field} is invalid.")
    return text


def _hash(path: Path, algorithm: str) -> str:
    digest = md5() if algorithm == "md5" else sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()
