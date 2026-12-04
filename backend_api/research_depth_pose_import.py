"""Import an auditable depth/pose candidate output bundle for research only.

This importer is deliberately not a video decoder or a patient reconstruction
route. A future runner must write one NPZ per exact calibrated RGB input frame
and a small JSON manifest. The importer checks the model manifest, device
scope, output convention, frame identity and RGB hashes before passing records
to the research output contract.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .depth_model_registry import dense_model_capability
from .depth_pose_runtime_contract import normalize_research_depth_pose_outputs


class ResearchDepthPoseImportError(ValueError):
    pass


def import_research_depth_pose_bundle(source: Path) -> dict[str, Any]:
    """Reject externally produced metric depth/pose bundles.

    A local candidate manifest and a bundle that labels its arrays as
    millimetres do not establish physical scale, model provenance, device
    applicability, or that this output was actually produced by that model.
    Keep the detailed contract below for a future managed runtime, but never
    expose it as a desktop import pathway before independent attestation and
    device/case-bound execution are available.
    """
    del source
    raise ResearchDepthPoseImportError(
        "DEPTH_POSE_EXTERNAL_IMPORT_DISABLED: 外部毫米深度/位姿包不能证明物理尺度或受控模型来源，"
        "已拒绝导入。需完成独立签名评测、受控运行器和设备/病例绑定后才能开放。"
    )


def _import_research_depth_pose_bundle_after_managed_runtime(source: Path) -> dict[str, Any]:
    """Internal future contract; not an application or CLI entry point."""
    root = source.expanduser().resolve().parent
    payload = _read_json(source)
    model_manifest = _inside(root, payload.get("model_manifest"), "model_manifest")
    capability = dense_model_capability(model_manifest)
    if capability.get("state") != "research_candidate_local_evidence" or capability.get("mesh_enabled") is not False:
        raise ResearchDepthPoseImportError("The referenced depth/pose candidate is not admitted for research import.")
    frames_payload = payload.get("frames")
    if not isinstance(frames_payload, list) or not 24 <= len(frames_payload) <= 72:
        raise ResearchDepthPoseImportError("The bundle must contain one ordered 24 to 72 frame window.")
    outputs: list[dict[str, Any]] = []
    for position, record in enumerate(frames_payload, start=1):
        if not isinstance(record, dict):
            raise ResearchDepthPoseImportError(f"Frame entry {position} is invalid.")
        npz = _inside(root, record.get("prediction_npz"), f"frames[{position}].prediction_npz")
        outputs.append(_read_prediction(npz, record, position))
    try:
        normalized = normalize_research_depth_pose_outputs(
            outputs,
            capability=capability,
            calibration=_mapping(payload.get("calibration"), "calibration"),
            frame_manifest=_mapping(payload.get("frame_manifest"), "frame_manifest"),
            pose_convention=_text(payload.get("pose_convention"), "pose_convention"),
            depth_unit=_text(payload.get("depth_unit"), "depth_unit"),
        )
    except ValueError as exc:
        raise ResearchDepthPoseImportError(str(exc)) from exc
    return {
        "state": "research_depth_pose_candidate_inputs_consistent",
        "model_id": capability["model_id"],
        "model_version": capability["version"],
        "frame_count": len(normalized),
        "outputs": normalized,
        "clinical_scope": "research_candidate_only_no_patient_mesh",
        "notice": "仅完成候选包内部一致性检查，不代表真实视频、设备标定或几何精度已获独立验证；不得生成患者网格、测量或诊断。",
    }


def _read_prediction(path: Path, record: dict[str, Any], position: int) -> dict[str, Any]:
    try:
        import numpy as np
    except Exception as exc:
        raise ResearchDepthPoseImportError("NumPy is required to import NPZ candidate outputs.") from exc
    try:
        with np.load(path, allow_pickle=False) as loaded:
            required = {"color_rgb", "depth_mm", "confidence", "pose_c2w"}
            missing = required - set(loaded.files)
            if missing:
                raise ResearchDepthPoseImportError(f"Frame {position} is missing: {', '.join(sorted(missing))}.")
            return {
                "color_rgb": loaded["color_rgb"].copy(),
                "depth_mm": loaded["depth_mm"].copy(),
                "confidence": loaded["confidence"].copy(),
                "pose_c2w": loaded["pose_c2w"].copy(),
                "source_frame_index": record.get("source_frame_index"),
                "source_timestamp_ms": record.get("source_timestamp_ms"),
            }
    except ResearchDepthPoseImportError:
        raise
    except (OSError, ValueError) as exc:
        raise ResearchDepthPoseImportError(f"Frame {position} prediction NPZ is unreadable.") from exc


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ResearchDepthPoseImportError("Candidate bundle manifest is missing.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ResearchDepthPoseImportError("Candidate bundle manifest is unreadable.") from exc
    return _mapping(value, "candidate bundle manifest")


def _inside(root: Path, value: Any, field: str) -> Path:
    path = (root / _text(value, field)).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ResearchDepthPoseImportError(f"{field} must stay inside the bundle folder.") from exc
    if not path.is_file():
        raise ResearchDepthPoseImportError(f"{field} does not exist.")
    return path


def _mapping(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ResearchDepthPoseImportError(f"{field} must be an object.")
    return value


def _text(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ResearchDepthPoseImportError(f"{field} is required.")
    return text
