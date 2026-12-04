"""Local registry evidence for an admitted relative-geometry research model."""

from __future__ import annotations

from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import secrets
from typing import Any

from .depth_model_registry import dense_model_capability


class RelativeModelEvidenceError(ValueError):
    pass


class RelativeModelEvidenceStore:
    """Keep candidate admission outside an untrusted result bundle.

    The local model-administration workflow is the only allowed issuer. This
    store deliberately calls the model registry again on resolve so changed
    weights, reports, or manifests invalidate old evidence.
    """

    def __init__(self, root: Path) -> None:
        self._root = root.expanduser().resolve()
        self._records = self._root / "records"
        self._key_file = self._root / "model-evidence-signing-key.bin"

    def issue_from_local_registry(self, manifest_path: Path) -> dict[str, Any]:
        """Refuse local self-attestation.

        A local JSON manifest, checkpoint and benchmark report are useful
        development metadata, but cannot be promoted to trusted evidence by
        signing them with another key stored under the same Windows account.
        """
        del manifest_path
        raise RelativeModelEvidenceError("RELATIVE_MODEL_EVIDENCE_EXTERNAL_ATTESTATION_REQUIRED")

    def _issue_from_independently_attested_registry(self, manifest_path: Path) -> dict[str, Any]:
        """Future internal path after pinned external attestation is implemented."""
        manifest = manifest_path.expanduser().resolve()
        capability = _relative_candidate(manifest)
        evidence_id = f"relative_model_{secrets.token_hex(16)}"
        payload = {
            "schema_version": 1,
            "evidence_id": evidence_id,
            "manifest_path": str(manifest),
            "model_id": capability["model_id"],
            "version": capability["version"],
            "checkpoint_sha256": capability["checkpoint_sha256"],
            "relative_runtime_output_contract": capability["relative_runtime_output_contract"],
            "clinical_scope": "local_evidence_candidate_relative_research_only",
        }
        self._records.mkdir(parents=True, exist_ok=True)
        target = self._records / f"{evidence_id}.json"
        document = {"payload": payload, "signature": _sign(self._key(), payload)}
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(temporary, target)
        return payload

    def resolve(self, evidence_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"relative_model_[a-f0-9]{32}", str(evidence_id or "")):
            raise RelativeModelEvidenceError("RELATIVE_MODEL_EVIDENCE_ID_INVALID")
        target = (self._records / f"{evidence_id}.json").resolve()
        try:
            target.relative_to(self._records.resolve())
            document = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RelativeModelEvidenceError("RELATIVE_MODEL_EVIDENCE_NOT_FOUND") from exc
        payload = document.get("payload") if isinstance(document, dict) else None
        signature = document.get("signature") if isinstance(document, dict) else None
        if not isinstance(payload, dict) or not isinstance(signature, str) or not hmac.compare_digest(_sign(self._key(), payload), signature):
            raise RelativeModelEvidenceError("RELATIVE_MODEL_EVIDENCE_INTEGRITY_FAILED")
        if payload.get("evidence_id") != evidence_id:
            raise RelativeModelEvidenceError("RELATIVE_MODEL_EVIDENCE_INTEGRITY_FAILED")
        capability = _relative_candidate(Path(str(payload.get("manifest_path") or "")))
        if any(capability.get(key) != payload.get(key) for key in ("model_id", "version", "checkpoint_sha256", "relative_runtime_output_contract")):
            raise RelativeModelEvidenceError("RELATIVE_MODEL_EVIDENCE_STALE")
        return capability

    def _key(self) -> bytes:
        self._root.mkdir(parents=True, exist_ok=True)
        if self._key_file.exists():
            key = self._key_file.read_bytes()
            if len(key) == 32:
                return key
            raise RelativeModelEvidenceError("RELATIVE_MODEL_EVIDENCE_KEY_INVALID")
        key = secrets.token_bytes(32)
        temporary = self._key_file.with_suffix(".tmp")
        temporary.write_bytes(key)
        os.replace(temporary, self._key_file)
        return key


def _relative_candidate(manifest_path: Path) -> dict[str, Any]:
    if not manifest_path.is_file():
        raise RelativeModelEvidenceError("RELATIVE_MODEL_EVIDENCE_MANIFEST_MISSING")
    capability = dense_model_capability(manifest_path)
    if capability.get("state") != "research_candidate_local_evidence" or capability.get("mesh_enabled") is not False or not isinstance(capability.get("relative_runtime_output_contract"), dict):
        raise RelativeModelEvidenceError("RELATIVE_MODEL_EVIDENCE_CANDIDATE_NOT_ADMITTED")
    return capability


def _sign(key: bytes, payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(key, canonical, sha256).hexdigest()
