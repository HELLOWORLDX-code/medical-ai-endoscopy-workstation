"""Local signed evidence for scale-unknown video geometry research."""

from __future__ import annotations

from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping


class RelativeFrameEvidenceError(ValueError):
    pass


class RelativeFrameEvidenceStore:
    """Seal video-service evidence before an external candidate may read it.

    There is deliberately no CLI that creates an evidence record. The desktop
    video service must issue it after it has revalidated the selected local
    video grant and extracted the continuous RGB window.
    """

    def __init__(self, root: Path) -> None:
        self._root = root.expanduser().resolve()
        self._records = self._root / "records"
        self._key_file = self._root / "evidence-signing-key.bin"

    EVIDENCE_TTL_MINUTES = 15

    def issue_from_verified_video(
        self,
        *,
        video_session_id: str,
        source_video_sha256: str,
        reconstruction_quality: Mapping[str, Any],
        calibration: Mapping[str, Any],
        frame_manifest: Mapping[str, Any],
    ) -> dict[str, Any]:
        if not re.fullmatch(r"video_[a-f0-9]{16,64}", str(video_session_id or "")):
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_SESSION_INVALID")
        if reconstruction_quality.get("state") == "not_reconstructable":
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_QUALITY_INSUFFICIENT")
        source_hash = _sha256(source_video_sha256)
        manifest = _validate_manifest(frame_manifest, source_hash, calibration)
        evidence_id = f"relative_evidence_{secrets.token_hex(16)}"
        issued_at = datetime.now(timezone.utc)
        payload = {
            "schema_version": 1,
            "evidence_id": evidence_id,
            "video_session_id": video_session_id,
            "source_video_sha256": source_hash,
            "calibration": _calibration_evidence(calibration),
            "frame_manifest": manifest,
            "issued_at": issued_at.isoformat(),
            "expires_at": (issued_at + timedelta(minutes=self.EVIDENCE_TTL_MINUTES)).isoformat(),
            "clinical_scope": "relative_geometry_research_only_no_mesh_or_measurement",
        }
        signature = _sign(self._key(), payload)
        document = {"payload": payload, "signature": signature}
        self._records.mkdir(parents=True, exist_ok=True)
        target = self._records / f"{evidence_id}.json"
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(temporary, target)
        return payload

    def resolve(self, evidence_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"relative_evidence_[a-f0-9]{32}", str(evidence_id or "")):
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_ID_INVALID")
        target = (self._records / f"{evidence_id}.json").resolve()
        try:
            target.relative_to(self._records.resolve())
        except ValueError as exc:  # pragma: no cover - regex makes this defensive
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_ID_INVALID") from exc
        try:
            document = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_NOT_FOUND") from exc
        payload = document.get("payload") if isinstance(document, dict) else None
        signature = document.get("signature") if isinstance(document, dict) else None
        if not isinstance(payload, dict) or not isinstance(signature, str) or not hmac.compare_digest(_sign(self._key(), payload), signature):
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_INTEGRITY_FAILED")
        if payload.get("evidence_id") != evidence_id:
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_INTEGRITY_FAILED")
        expires_at = _parse_utc_timestamp(payload.get("expires_at"))
        if expires_at is None:
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_INTEGRITY_FAILED")
        if expires_at <= datetime.now(timezone.utc):
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_EXPIRED")
        return payload

    def _key(self) -> bytes:
        self._root.mkdir(parents=True, exist_ok=True)
        if self._key_file.exists():
            key = self._key_file.read_bytes()
            if len(key) == 32:
                return key
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_KEY_INVALID")
        key = secrets.token_bytes(32)
        temporary = self._key_file.with_suffix(".tmp")
        temporary.write_bytes(key)
        os.replace(temporary, self._key_file)
        return key


def _validate_manifest(value: Mapping[str, Any], source_hash: str, calibration: Mapping[str, Any]) -> dict[str, Any]:
    if value.get("source_video_sha256") != source_hash:
        raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_VIDEO_MISMATCH")
    preprocessing = value.get("preprocessing")
    frames = value.get("frames")
    if not isinstance(preprocessing, Mapping) or preprocessing.get("color_order") != "rgb" or preprocessing.get("undistorted") not in {True, False}:
        raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_MANIFEST_INVALID")
    if not isinstance(frames, list) or not 24 <= len(frames) <= 72:
        raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_MANIFEST_INVALID")
    expected_calibration = _calibration_evidence(calibration)
    if preprocessing.get("calibration_state") != expected_calibration["state"]:
        raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_CALIBRATION_MISMATCH")
    if expected_calibration["state"] == "matched_validated" and (
        preprocessing.get("calibration_profile_id") != expected_calibration["profile_id"]
        or preprocessing.get("calibration_profile_sha256") != expected_calibration["profile_sha256"]
        or preprocessing.get("undistorted") is not True
    ):
        raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_CALIBRATION_MISMATCH")
    normalized: list[dict[str, Any]] = []
    previous_index = previous_timestamp = -1
    seen_hashes: set[str] = set()
    for record in frames:
        if not isinstance(record, Mapping):
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_MANIFEST_INVALID")
        index, timestamp = record.get("source_frame_index"), record.get("source_timestamp_ms")
        frame_hash = _sha256(record.get("frame_sha256"))
        if not isinstance(index, int) or not isinstance(timestamp, int) or index <= previous_index or timestamp <= previous_timestamp or frame_hash in seen_hashes:
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_SEQUENCE_INVALID")
        normalized.append({"source_frame_index": index, "source_timestamp_ms": timestamp, "frame_sha256": frame_hash})
        seen_hashes.add(frame_hash)
        previous_index, previous_timestamp = index, timestamp
    return {"source_video_sha256": source_hash, "preprocessing": dict(preprocessing), "frames": normalized}


def _calibration_evidence(calibration: Mapping[str, Any]) -> dict[str, Any]:
    state = str(calibration.get("state") or "")
    if state == "matched_validated":
        profile = calibration.get("profile") if isinstance(calibration.get("profile"), Mapping) else calibration
        profile_id = str(profile.get("profile_id") or calibration.get("profile_id") or "")
        profile_hash = _sha256(calibration.get("profile_sha256") or profile.get("profile_sha256"))
        if not profile_id:
            raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_CALIBRATION_MISMATCH")
        return {"state": state, "profile_id": profile_id, "profile_sha256": profile_hash}
    if state in {"uncalibrated", "resolution_mismatch", "profile_not_validated"}:
        return {"state": state}
    raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_CALIBRATION_MISMATCH")


def _sha256(value: Any) -> str:
    text = str(value or "").lower()
    if len(text) != 64 or any(character not in "0123456789abcdef" for character in text):
        raise RelativeFrameEvidenceError("RELATIVE_EVIDENCE_HASH_INVALID")
    return text


def _sign(key: bytes, payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(key, canonical, sha256).hexdigest()


def _parse_utc_timestamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)
