"""Signed, local-only authorization boundary for future dense mesh fusion.

The TSDF primitive must never trust a caller-supplied ``dict`` saying that a
model or a case is approved. This module creates a short-lived, HMAC-bound
authorization after a future device/case approval workflow has completed.
There is intentionally no public HTTP route that issues one in this release.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping
from uuid import uuid4


class DenseFusionAuthorizationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DenseFusionAuthorization:
    """Opaque signed envelope; callers cannot turn a mapping into approval."""

    authorization_id: str
    payload: dict[str, Any]
    signature: str


@dataclass(frozen=True)
class VerifiedDenseFusionContext:
    """Verified input boundary accepted by the TSDF integration primitive."""

    exam_id: str
    capability: dict[str, Any]
    quality_gate: dict[str, Any]
    camera_calibration: dict[str, Any]
    model_provenance: dict[str, Any]
    frame_manifest: dict[str, Any]
    frame_manifest_sha256: str
    authorization_id: str


class DenseFusionAuthorizationService:
    """Keeps the local signing key outside request payloads and UI state."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        self._key_file = self._root / "dense-fusion-signing-key.bin"

    def issue_for_verified_case(
        self,
        **_untrusted_input: Any,
    ) -> DenseFusionAuthorization:
        """Refuse direct production issuance from caller-provided dictionaries.

        This release has no external signed device/case verification receipt
        workflow. Keeping this public method fail-closed prevents a future UI
        or API route from accidentally treating status strings as evidence.
        The private primitive below exists only to test the downstream TSDF
        boundary against a deliberately constructed verified context.
        """
        raise DenseFusionAuthorizationError(
            "DENSE_PATIENT_MESH_ISSUANCE_DISABLED",
            "Patient mesh authorization is disabled until externally signed device and case verification receipts are integrated.",
        )

    def _issue_after_external_verified_receipt(
        self,
        *,
        exam_id: str,
        capability: Mapping[str, Any],
        quality_gate: Mapping[str, Any],
        camera_calibration: Mapping[str, Any],
        model_provenance: Mapping[str, Any],
        frame_manifest: Mapping[str, Any],
        doctor_approval: Mapping[str, Any],
        lifetime_minutes: int = 30,
    ) -> DenseFusionAuthorization:
        """Create a signed context only after an external verification workflow.

        This internal primitive must not be connected to a UI or HTTP route.
        Production issuance remains disabled by ``issue_for_verified_case``
        until an external signed receipt verifier replaces the mapping inputs.
        """
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,128}", str(exam_id or "")):
            raise DenseFusionAuthorizationError("DENSE_CASE_INVALID", "病例标识无效，不能授权稠密融合。")
        if capability.get("state") != "device_case_approved" or capability.get("mesh_enabled") is not True:
            raise DenseFusionAuthorizationError("DENSE_PATIENT_MESH_NOT_APPROVED", "深度/位姿模型尚未通过设备级和病例级网格批准。")
        if quality_gate.get("state") != "relative_map_candidate" or camera_calibration.get("state") != "matched_validated":
            raise DenseFusionAuthorizationError("DENSE_EVIDENCE_NOT_APPROVED", "病例质量或设备标定尚未达到稠密融合的批准状态。")
        normalized_manifest = _validate_frame_manifest(frame_manifest, quality_gate, camera_calibration)
        _require_hash(capability.get("checkpoint_sha256"), "DENSE_MODEL_PROVENANCE_MISSING")
        _require_hash(quality_gate.get("source_video_sha256"), "DENSE_QUALITY_EVIDENCE_INVALID")
        _require_hash(quality_gate.get("report_sha256"), "DENSE_QUALITY_EVIDENCE_INVALID")
        _require_hash(camera_calibration.get("profile_sha256"), "DENSE_CALIBRATION_EVIDENCE_MISSING")
        _require_hash(model_provenance.get("checkpoint_sha256"), "DENSE_MODEL_PROVENANCE_MISSING")
        if str(model_provenance.get("checkpoint_sha256") or "").lower() != str(capability.get("checkpoint_sha256") or "").lower():
            raise DenseFusionAuthorizationError("DENSE_MODEL_PROVENANCE_MISMATCH", "模型权重与病例批准记录不一致。")
        doctor_id = str(doctor_approval.get("doctor_id") or "").strip()
        if not doctor_id or doctor_approval.get("scope") != "research_dense_mesh" or not str(doctor_approval.get("approved_at") or "").strip():
            raise DenseFusionAuthorizationError("DENSE_DOCTOR_APPROVAL_REQUIRED", "缺少限定用途的医生病例级网格批准记录。")
        if not isinstance(lifetime_minutes, int) or not 1 <= lifetime_minutes <= 60:
            raise DenseFusionAuthorizationError("DENSE_AUTHORIZATION_INVALID", "稠密融合授权有效期无效。")
        issued = datetime.now(timezone.utc)
        payload = {
            "authorization_id": f"dense_{uuid4().hex}",
            "exam_id": str(exam_id),
            "issued_at": issued.isoformat(timespec="seconds"),
            "expires_at": (issued + timedelta(minutes=lifetime_minutes)).isoformat(timespec="seconds"),
            "capability": dict(capability),
            "quality_gate": dict(quality_gate),
            "camera_calibration": dict(camera_calibration),
            "model_provenance": dict(model_provenance),
            "frame_manifest": normalized_manifest,
            "frame_manifest_sha256": sha256(_canonical_json(normalized_manifest)).hexdigest(),
            "doctor_approval": {
                "doctor_id": doctor_id,
                "scope": "research_dense_mesh",
                "approved_at": str(doctor_approval["approved_at"]),
            },
        }
        return DenseFusionAuthorization(
            authorization_id=str(payload["authorization_id"]),
            payload=payload,
            signature=self._sign(payload),
        )

    def verify(self, authorization: DenseFusionAuthorization, *, exam_id: str) -> VerifiedDenseFusionContext:
        if not isinstance(authorization, DenseFusionAuthorization):
            raise DenseFusionAuthorizationError("DENSE_AUTHORIZATION_REQUIRED", "稠密融合只能使用本地验证过的病例授权。")
        payload = authorization.payload
        if not isinstance(payload, dict) or authorization.authorization_id != str(payload.get("authorization_id") or ""):
            raise DenseFusionAuthorizationError("DENSE_AUTHORIZATION_INVALID", "稠密融合授权结构无效。")
        if not hmac.compare_digest(authorization.signature, self._sign(payload)):
            raise DenseFusionAuthorizationError("DENSE_AUTHORIZATION_INTEGRITY_FAILED", "稠密融合授权完整性校验失败。")
        if str(payload.get("exam_id") or "") != exam_id:
            raise DenseFusionAuthorizationError("DENSE_AUTHORIZATION_CASE_MISMATCH", "稠密融合授权不属于当前病例。")
        try:
            expires_at = datetime.fromisoformat(str(payload.get("expires_at") or ""))
        except ValueError as exc:
            raise DenseFusionAuthorizationError("DENSE_AUTHORIZATION_INVALID", "稠密融合授权时间无效。") from exc
        if expires_at.tzinfo is None or expires_at <= datetime.now(timezone.utc):
            raise DenseFusionAuthorizationError("DENSE_AUTHORIZATION_EXPIRED", "稠密融合授权已过期，请重新完成病例级复核。")
        return VerifiedDenseFusionContext(
            exam_id=exam_id,
            capability=dict(payload.get("capability") or {}),
            quality_gate=dict(payload.get("quality_gate") or {}),
            camera_calibration=dict(payload.get("camera_calibration") or {}),
            model_provenance=dict(payload.get("model_provenance") or {}),
            frame_manifest=dict(payload.get("frame_manifest") or {}),
            frame_manifest_sha256=str(payload.get("frame_manifest_sha256") or ""),
            authorization_id=authorization.authorization_id,
        )

    def _sign(self, payload: Mapping[str, Any]) -> str:
        return hmac.new(self._key(), _canonical_json(payload), sha256).hexdigest()

    def _key(self) -> bytes:
        self._root.mkdir(parents=True, exist_ok=True)
        if self._key_file.is_file():
            key = self._key_file.read_bytes()
            if len(key) >= 32:
                return key
            raise DenseFusionAuthorizationError("DENSE_AUTHORIZATION_STORAGE_INVALID", "本地稠密融合授权密钥无效。")
        key = os.urandom(32)
        temporary = self._key_file.with_suffix(".tmp")
        temporary.write_bytes(key)
        os.replace(temporary, self._key_file)
        return key


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _require_hash(value: Any, code: str) -> None:
    text = str(value or "").lower()
    if len(text) != 64 or any(character not in "0123456789abcdef" for character in text):
        raise DenseFusionAuthorizationError(code, "稠密融合证据缺少有效完整性哈希。")


def _validate_frame_manifest(
    manifest: Mapping[str, Any],
    quality_gate: Mapping[str, Any],
    camera_calibration: Mapping[str, Any],
) -> dict[str, Any]:
    """Accept only an ordered, bounded frame manifest for the approved window."""
    if not isinstance(manifest, Mapping):
        raise DenseFusionAuthorizationError("DENSE_FRAME_MANIFEST_INVALID", "稠密融合缺少后端生成的连续帧清单。")
    if manifest.get("source_video_sha256") != quality_gate.get("source_video_sha256"):
        raise DenseFusionAuthorizationError("DENSE_FRAME_MANIFEST_MISMATCH", "帧清单不属于当前已验证视频。")
    preprocessing = manifest.get("preprocessing")
    if not isinstance(preprocessing, Mapping):
        raise DenseFusionAuthorizationError("DENSE_FRAME_MANIFEST_INVALID", "稠密融合帧清单缺少预处理与设备标定证据。")
    if preprocessing.get("color_order") != "rgb" or preprocessing.get("undistorted") is not True:
        raise DenseFusionAuthorizationError("DENSE_FRAME_MANIFEST_INVALID", "稠密融合帧清单未声明经去畸变的 RGB 输入。")
    profile_id = str(preprocessing.get("calibration_profile_id") or "").strip()
    profile_hash = str(preprocessing.get("calibration_profile_sha256") or "").lower()
    if not profile_id or not _is_hash(profile_hash):
        raise DenseFusionAuthorizationError("DENSE_FRAME_MANIFEST_INVALID", "稠密融合帧清单缺少有效的设备标定档案证据。")
    if profile_id != str(camera_calibration.get("profile_id") or "") or profile_hash != str(camera_calibration.get("profile_sha256") or "").lower():
        raise DenseFusionAuthorizationError("DENSE_FRAME_MANIFEST_MISMATCH", "稠密融合帧清单使用的设备标定档案与病例授权不一致。")
    records = manifest.get("frames")
    if not isinstance(records, list) or not 24 <= len(records) <= 72:
        raise DenseFusionAuthorizationError("DENSE_FRAME_MANIFEST_INVALID", "稠密融合帧清单必须包含 24 至 72 帧连续窗口。")
    start = int(quality_gate["window_start_ms"])
    end = int(quality_gate["window_end_ms"])
    normalized: list[dict[str, Any]] = []
    previous_index = -1
    previous_timestamp = -1
    for record in records:
        if not isinstance(record, Mapping):
            raise DenseFusionAuthorizationError("DENSE_FRAME_MANIFEST_INVALID", "稠密融合帧清单包含无效记录。")
        index = record.get("source_frame_index")
        timestamp = record.get("source_timestamp_ms")
        frame_hash = str(record.get("frame_sha256") or "").lower()
        if not isinstance(index, int) or not isinstance(timestamp, int) or not _is_hash(frame_hash):
            raise DenseFusionAuthorizationError("DENSE_FRAME_MANIFEST_INVALID", "稠密融合帧清单缺少有效的来源帧、时间或哈希。")
        if index <= previous_index or timestamp <= previous_timestamp or not start <= timestamp <= end:
            raise DenseFusionAuthorizationError("DENSE_FRAME_MANIFEST_INVALID", "稠密融合帧清单不在已批准的连续视频窗口内。")
        normalized.append({"source_frame_index": index, "source_timestamp_ms": timestamp, "frame_sha256": frame_hash})
        previous_index = index
        previous_timestamp = timestamp
    return {
        "source_video_sha256": str(quality_gate["source_video_sha256"]).lower(),
        "frames": normalized,
        "preprocessing": {
            "color_order": "rgb",
            "undistorted": True,
            "calibration_profile_id": profile_id,
            "calibration_profile_sha256": profile_hash,
        },
    }


def _is_hash(value: Any) -> bool:
    text = str(value or "").lower()
    return len(text) == 64 and all(character in "0123456789abcdef" for character in text)
