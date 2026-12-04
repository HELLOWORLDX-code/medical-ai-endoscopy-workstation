"""Audit C3VDv2 spherical-omnidirectional calibration before any projection.

This module intentionally registers parameters only.  It does not implement
pixel-ray backprojection: that formula must be reproduced from the official
implementation and validated against C3VDv2 truth before it may enter a mesh
pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
from typing import Any


REQUIRED_PARAMETERS = ("width", "height", "cx", "cy", "a0", "a1", "a2", "a3", "a4", "c", "d", "e")
MAX_CALIBRATION_BYTES = 256 * 1024


class C3VDv2CalibrationError(ValueError):
    """Raised when a calibration file cannot prove its required contents."""


@dataclass(frozen=True)
class C3VDv2CameraCalibration:
    source_file: str
    sha256: str
    parameters: dict[str, float]

    def public_dict(self) -> dict[str, Any]:
        return {
            "dataset_id": "C3VDv2",
            "camera_model": "spherical_omnidirectional",
            "source_file": self.source_file,
            "sha256": self.sha256,
            "parameters": self.parameters,
            "projection_state": "parameters_registered_official_formula_available_research_validation_required",
            "clinical_scope": "research_benchmark_only_not_for_patient_claims",
            "notice": "参数已登记，但尚未用官方实现和独立几何真值验证反投影；不得据此生成患者网格或测量值。",
        }


def inspect_camera_intrinsics(source: Path, *, expected_sha256: str | None = None) -> C3VDv2CameraCalibration:
    """Parse a local official intrinsics file with strict required fields."""
    if not source.is_file():
        raise C3VDv2CalibrationError("未找到 C3VDv2 全向相机参数文件。")
    raw = source.read_bytes()
    if not raw or len(raw) > MAX_CALIBRATION_BYTES:
        raise C3VDv2CalibrationError("全向相机参数文件大小异常，未登记。")
    digest = sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != _validate_sha256(expected_sha256):
        raise C3VDv2CalibrationError("全向相机参数文件 SHA-256 与登记值不一致，未登记。")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise C3VDv2CalibrationError("全向相机参数文件不是 UTF-8 文本，未登记。") from exc
    parameters = _parse_parameters(text)
    missing = [name for name in REQUIRED_PARAMETERS if name not in parameters]
    if missing:
        raise C3VDv2CalibrationError(f"全向相机参数不完整，缺少：{', '.join(missing)}。")
    if parameters["width"] <= 0 or parameters["height"] <= 0:
        raise C3VDv2CalibrationError("全向相机参数中的图像宽高必须为正数。")
    return C3VDv2CameraCalibration(source_file=source.name, sha256=digest, parameters=parameters)


def register_camera_intrinsics(source: Path, destination: Path, *, expected_sha256: str | None = None) -> dict[str, Any]:
    """Store an auditable local calibration manifest without copying raw data."""
    record = inspect_camera_intrinsics(source, expected_sha256=expected_sha256).public_dict()
    record["source_path"] = str(source.resolve())
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def _parse_parameters(text: str) -> dict[str, float]:
    values: dict[str, float] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        normalized = line.replace("=", " ").replace(":", " ")
        pieces = normalized.split()
        if len(pieces) != 2:
            continue
        name, raw_value = pieces
        # A previous local manifest used the letter "o" in place of zero.
        # Official C3VD files and the maintainer's loader use ``a0``.
        if name == "ao":
            name = "a0"
        if name not in REQUIRED_PARAMETERS:
            continue
        try:
            number = float(raw_value)
        except ValueError as exc:
            raise C3VDv2CalibrationError(f"相机参数 {name} 不是有效数值。") from exc
        if not math.isfinite(number):
            raise C3VDv2CalibrationError(f"相机参数 {name} 不是有限数值。")
        values[name] = number
    return values


def _validate_sha256(value: str) -> str:
    normalized = value.strip().lower()
    if len(normalized) != 64 or any(character not in "0123456789abcdef" for character in normalized):
        raise C3VDv2CalibrationError("相机参数 SHA-256 格式无效，未登记。")
    return normalized
