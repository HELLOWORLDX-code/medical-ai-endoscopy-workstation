"""Import an auditable, scale-unknown depth/pose bundle for research only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

from .relative_frame_evidence import RelativeFrameEvidenceError, RelativeFrameEvidenceStore
from .relative_model_evidence import RelativeModelEvidenceError, RelativeModelEvidenceStore
from .relative_depth_pose_runtime_contract import (
    RelativeDepthPoseContractError,
    normalize_relative_depth_pose_outputs,
)


class ResearchRelativeDepthPoseImportError(ValueError):
    pass


_MAX_NPZ_BYTES = 64 * 1024 * 1024
_MAX_NPZ_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
_MAX_TOTAL_NPZ_UNCOMPRESSED_BYTES = 192 * 1024 * 1024
_MAX_TOTAL_PIXELS = 4_000_000


def import_relative_depth_pose_bundle(source: Path, *, evidence_store: RelativeFrameEvidenceStore, model_evidence_store: RelativeModelEvidenceStore) -> dict[str, Any]:
    """Reject externally produced depth/pose bundles until a managed runner exists.

    A local manifest and a self-consistent NPZ cannot prove that an approved
    model generated the output. Leaving this pathway usable would invite a
    fabricated relative map to be displayed as AI-derived research evidence.
    The functions below remain as a contract implementation for a future
    managed runtime, but no desktop or CLI flow may invoke them today.
    """
    del source, evidence_store, model_evidence_store
    raise ResearchRelativeDepthPoseImportError(
        "RELATIVE_DEPTH_POSE_EXTERNAL_IMPORT_DISABLED: 外部深度/位姿结果包尚不能证明由受控模型运行产生，"
        "已拒绝导入。需完成受控本地运行器、独立签名评测和设备/病例授权绑定后才能开放。"
    )


def _import_relative_depth_pose_bundle_after_managed_runtime(
    source: Path,
    *,
    evidence_store: RelativeFrameEvidenceStore,
    model_evidence_store: RelativeModelEvidenceStore,
) -> dict[str, Any]:
    """Internal future contract; do not expose before managed runtime attestation.

    This deliberately private function makes the required validation rules
    testable without offering an application entry point for arbitrary NPZ.
    """
    root = source.expanduser().resolve().parent
    payload = _read_json(source)
    try:
        capability = model_evidence_store.resolve(_text(payload.get("trusted_model_evidence_id"), "trusted_model_evidence_id"))
    except RelativeModelEvidenceError as exc:
        raise ResearchRelativeDepthPoseImportError(str(exc)) from exc
    frame_entries = payload.get("frames")
    if not isinstance(frame_entries, list) or not 24 <= len(frame_entries) <= 72:
        raise ResearchRelativeDepthPoseImportError("The bundle must contain one ordered 24 to 72 frame window.")
    try:
        evidence = evidence_store.resolve(_text(payload.get("trusted_evidence_id"), "trusted_evidence_id"))
    except RelativeFrameEvidenceError as exc:
        raise ResearchRelativeDepthPoseImportError(str(exc)) from exc
    if payload.get("source_video_sha256") != evidence.get("source_video_sha256"):
        raise ResearchRelativeDepthPoseImportError("RELATIVE_DEPTH_POSE_VIDEO_EVIDENCE_MISMATCH")
    _verify_model_device_scope(capability, evidence)
    outputs: list[dict[str, Any]] = []
    budget = {"uncompressed_bytes": 0, "pixels": 0}
    for position, entry in enumerate(frame_entries, start=1):
        if not isinstance(entry, dict):
            raise ResearchRelativeDepthPoseImportError(f"Frame entry {position} is invalid.")
        outputs.append(_read_prediction(_inside(root, entry.get("prediction_npz"), f"frames[{position}].prediction_npz"), entry, position, budget))
    try:
        normalized = normalize_relative_depth_pose_outputs(
            outputs,
            capability=capability,
            frame_manifest=_mapping(evidence.get("frame_manifest"), "trusted frame manifest"),
            pose_convention=_text(payload.get("pose_convention"), "pose_convention"),
            depth_unit=_text(payload.get("depth_unit"), "depth_unit"),
        )
    except RelativeDepthPoseContractError as exc:
        raise ResearchRelativeDepthPoseImportError(str(exc)) from exc
    return {
        "state": "relative_depth_pose_declared_relative_and_frames_consistent",
        "model_id": capability["model_id"],
        "model_version": capability["version"],
        "frame_count": len(normalized),
        "outputs": normalized,
        "metric_scale_available": False,
        "clinical_scope": "relative_geometry_research_only_no_mesh_or_measurement",
        "notice": "仅完成本机登记候选、连续原始帧和输出的一致性检查。深度单位为模型声明的相对单位，尚未获得独立物理尺度验证，不代表毫米、病灶体积、患者网格或诊断。",
    }


def _read_prediction(path: Path, entry: dict[str, Any], position: int, budget: dict[str, int]) -> dict[str, Any]:
    if path.stat().st_size <= 0 or path.stat().st_size > _MAX_NPZ_BYTES:
        raise ResearchRelativeDepthPoseImportError(f"Frame {position} prediction NPZ exceeds the safe size limit.")
    _reserve_zip_budget(path, position, budget)
    try:
        import numpy as np
    except Exception as exc:  # pragma: no cover - environment failure
        raise ResearchRelativeDepthPoseImportError("NumPy is required to import NPZ candidate outputs.") from exc
    try:
        with np.load(path, allow_pickle=False) as loaded:
            required = {"color_rgb", "depth_relative", "confidence", "pose_c2w"}
            missing = required - set(loaded.files)
            if missing:
                raise ResearchRelativeDepthPoseImportError(f"Frame {position} is missing: {', '.join(sorted(missing))}.")
            color = loaded["color_rgb"]
            depth = loaded["depth_relative"]
            confidence = loaded["confidence"]
            pose = loaded["pose_c2w"]
            if (
                color.ndim != 3 or color.shape[2] != 3 or color.shape[0] < 160 or color.shape[1] < 160
                or color.shape[0] > 4096 or color.shape[1] > 4096 or color.shape[0] * color.shape[1] > 1_000_000
                or depth.shape != color.shape[:2] or confidence.shape != color.shape[:2] or pose.shape != (4, 4)
                or any(array.nbytes > 64 * 1024 * 1024 for array in (color, depth, confidence, pose))
            ):
                raise ResearchRelativeDepthPoseImportError(f"Frame {position} prediction NPZ exceeds the safe shape limit.")
            budget["pixels"] += int(color.shape[0] * color.shape[1])
            if budget["pixels"] > _MAX_TOTAL_PIXELS:
                raise ResearchRelativeDepthPoseImportError("Relative candidate bundle exceeds the total safe pixel budget.")
            return {
                "color_rgb": color.copy(),
                "depth_relative": depth.copy(),
                "confidence": confidence.copy(),
                "pose_c2w": pose.copy(),
                "source_frame_index": entry.get("source_frame_index"),
                "source_timestamp_ms": entry.get("source_timestamp_ms"),
            }
    except ResearchRelativeDepthPoseImportError:
        raise
    except (OSError, ValueError) as exc:
        raise ResearchRelativeDepthPoseImportError(f"Frame {position} prediction NPZ is unreadable.") from exc


def _reserve_zip_budget(path: Path, position: int, budget: dict[str, int]) -> None:
    try:
        with ZipFile(path) as archive:
            total = 0
            for info in archive.infolist():
                if info.is_dir() or info.flag_bits & 0x1 or info.file_size < 0 or info.file_size > _MAX_NPZ_UNCOMPRESSED_BYTES:
                    raise ResearchRelativeDepthPoseImportError(f"Frame {position} prediction NPZ has unsafe members.")
                total += info.file_size
            if total <= 0 or total > _MAX_NPZ_UNCOMPRESSED_BYTES:
                raise ResearchRelativeDepthPoseImportError(f"Frame {position} prediction NPZ exceeds the safe extraction limit.")
            budget["uncompressed_bytes"] += total
            if budget["uncompressed_bytes"] > _MAX_TOTAL_NPZ_UNCOMPRESSED_BYTES:
                raise ResearchRelativeDepthPoseImportError("Relative candidate bundle exceeds the total safe extraction budget.")
    except ResearchRelativeDepthPoseImportError:
        raise
    except (BadZipFile, OSError) as exc:
        raise ResearchRelativeDepthPoseImportError(f"Frame {position} prediction NPZ is not a safe ZIP archive.") from exc


def _verify_model_device_scope(capability: dict[str, Any], evidence: dict[str, Any]) -> None:
    calibration = evidence.get("calibration")
    contract = capability.get("relative_runtime_output_contract")
    if not isinstance(calibration, dict) or not isinstance(contract, dict):
        raise ResearchRelativeDepthPoseImportError("RELATIVE_DEPTH_POSE_EVIDENCE_INVALID")
    state = calibration.get("state")
    if state == "matched_validated":
        profile_id = str(calibration.get("profile_id") or "")
        profile_hash = str(calibration.get("profile_sha256") or "").lower()
        expected = capability.get("validated_calibration_profiles")
        if not isinstance(expected, dict) or expected.get(profile_id) != profile_hash:
            raise ResearchRelativeDepthPoseImportError("RELATIVE_DEPTH_POSE_DEVICE_PROFILE_MISMATCH")
    elif state in {"uncalibrated", "resolution_mismatch", "profile_not_validated"}:
        if contract.get("allow_uncalibrated_video") is not True:
            raise ResearchRelativeDepthPoseImportError("RELATIVE_DEPTH_POSE_UNCALIBRATED_NOT_ALLOWED")
    else:
        raise ResearchRelativeDepthPoseImportError("RELATIVE_DEPTH_POSE_EVIDENCE_INVALID")


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ResearchRelativeDepthPoseImportError("Candidate bundle manifest is missing.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ResearchRelativeDepthPoseImportError("Candidate bundle manifest is unreadable.") from exc
    return _mapping(value, "candidate bundle manifest")


def _inside(root: Path, value: Any, field: str) -> Path:
    path = (root / _text(value, field)).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ResearchRelativeDepthPoseImportError(f"{field} must stay inside the bundle folder.") from exc
    if not path.is_file():
        raise ResearchRelativeDepthPoseImportError(f"{field} does not exist.")
    return path


def _mapping(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ResearchRelativeDepthPoseImportError(f"{field} must be an object.")
    return value


def _text(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ResearchRelativeDepthPoseImportError(f"{field} is required.")
    return text
