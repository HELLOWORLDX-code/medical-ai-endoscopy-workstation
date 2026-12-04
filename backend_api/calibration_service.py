"""Local camera-calibration profiles for endoscopy-video reconstruction.

Profiles contain device optics only.  They never contain patient frames or a
source video path.  A profile has to pass strict validation and match the
actual video resolution before it can change a video from uncalibrated to a
candidate for later metric reconstruction validation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from threading import RLock
from typing import Any, Literal
from uuid import uuid4


CALIBRATION_NOTICE = (
    "相机标定档案仅描述内镜设备光学参数。匹配标定不等于真实三维重建、病灶尺寸或诊断结论；"
    "AI结果仅供医生复核参考，不作为独立诊断结论。"
)
PROFILE_SCHEMA_VERSION = 1
ProfileStatus = Literal["draft", "validated"]
ProfileSource = Literal["checkerboard", "device_file", "manual"]


class CalibrationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CameraCalibrationProfile:
    profile_id: str
    device_label: str
    width: int
    height: int
    camera_matrix: tuple[float, float, float, float, float, float, float, float, float]
    distortion_coefficients: tuple[float, ...]
    source: ProfileSource
    status: ProfileStatus
    checkerboard_images: int
    reprojection_error_px: float | None
    created_at: str
    updated_at: str
    field_of_view_degrees: float | None = None
    illumination_profile: str = "unknown"
    optical_metadata_source: str = "unknown"

    @property
    def is_metric_candidate(self) -> bool:
        return (
            self.status == "validated"
            and self.source in {"checkerboard", "device_file"}
            and self.checkerboard_images >= 10
            and self.reprojection_error_px is not None
            and self.reprojection_error_px <= 0.8
        )

    def public_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "device_label": self.device_label,
            "width": self.width,
            "height": self.height,
            "source": self.source,
            "status": self.status,
            "checkerboard_images": self.checkerboard_images,
            "reprojection_error_px": self.reprojection_error_px,
            "field_of_view_degrees": self.field_of_view_degrees,
            "illumination_profile": self.illumination_profile,
            "optical_metadata_source": self.optical_metadata_source,
            "metric_candidate": self.is_metric_candidate,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "profile_sha256": profile_sha256(self),
            "notice": CALIBRATION_NOTICE,
        }


def calibration_data_root() -> Path:
    configured = os.environ.get("ENDOSCOPY_AI_DATA_DIR")
    if configured:
        return Path(configured).expanduser().resolve() / "calibration-profiles"
    return Path(__file__).resolve().parents[1] / "runtime" / "calibration-profiles"


class CalibrationProfileStore:
    """Small local-only store with atomic writes and no patient material."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = (root or calibration_data_root()).resolve()
        self._file = self._root / "profiles.json"
        self._lock = RLock()

    def list_profiles(self) -> list[CameraCalibrationProfile]:
        with self._lock:
            profiles = self._read()
        return sorted(profiles.values(), key=lambda item: (item.updated_at, item.profile_id), reverse=True)

    def get(self, profile_id: str) -> CameraCalibrationProfile:
        profile_id = _validate_profile_id(profile_id)
        with self._lock:
            profile = self._read().get(profile_id)
        if profile is None:
            raise CalibrationError("CALIBRATION_PROFILE_NOT_FOUND", "未找到所选设备标定档案。")
        return profile

    def save(self, payload: dict[str, Any]) -> CameraCalibrationProfile:
        candidate = profile_from_payload(payload)
        with self._lock:
            profiles = self._read()
            previous = profiles.get(candidate.profile_id)
            if previous is not None:
                candidate = CameraCalibrationProfile(
                    **{**asdict(candidate), "created_at": previous.created_at, "updated_at": _now()}
                )
            profiles[candidate.profile_id] = candidate
            self._write(profiles)
        return candidate

    def delete(self, profile_id: str) -> None:
        profile_id = _validate_profile_id(profile_id)
        with self._lock:
            profiles = self._read()
            if profile_id not in profiles:
                raise CalibrationError("CALIBRATION_PROFILE_NOT_FOUND", "未找到所选设备标定档案。")
            del profiles[profile_id]
            self._write(profiles)

    def match_video(self, profile_id: str | None, *, width: int, height: int) -> dict[str, Any]:
        if not profile_id:
            return {
                "state": "uncalibrated",
                "profile": None,
                "message": "未选择设备标定档案：本次仅可生成非计量相对空间地图，不显示毫米尺度。",
                "notice": CALIBRATION_NOTICE,
            }
        profile = self.get(profile_id)
        public = profile.public_dict()
        if profile.width != width or profile.height != height:
            return {
                "state": "resolution_mismatch",
                "profile": public,
                "message": "所选标定档案与当前视频分辨率不一致：本次不会使用其内参，也不会显示毫米尺度。",
                "notice": CALIBRATION_NOTICE,
            }
        if not profile.is_metric_candidate:
            return {
                "state": "profile_not_validated",
                "profile": public,
                "message": "所选标定档案尚未达到设备级验证条件：本次仅可生成非计量相对空间地图。",
                "notice": CALIBRATION_NOTICE,
            }
        return {
            "state": "matched_validated",
            "profile": public,
            "profile_sha256": profile_sha256(profile),
            "camera_matrix": list(profile.camera_matrix),
            "distortion_coefficients": list(profile.distortion_coefficients),
            "message": "已匹配已验证设备标定档案；仍需通过视频质量、轨迹和网格验证，不能直接推断真实尺寸。",
            "notice": CALIBRATION_NOTICE,
        }

    def _read(self) -> dict[str, CameraCalibrationProfile]:
        if not self._file.exists():
            return {}
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise CalibrationError("CALIBRATION_STORAGE_INVALID", "设备标定档案无法读取，已拒绝使用该档案。") from exc
        if not isinstance(raw, dict) or raw.get("schema_version") != PROFILE_SCHEMA_VERSION:
            raise CalibrationError("CALIBRATION_STORAGE_INVALID", "设备标定档案版本无效，已拒绝使用该档案。")
        result: dict[str, CameraCalibrationProfile] = {}
        for item in raw.get("profiles", []):
            if not isinstance(item, dict):
                raise CalibrationError("CALIBRATION_STORAGE_INVALID", "设备标定档案包含无效条目，已拒绝使用该档案。")
            profile = profile_from_payload(item)
            result[profile.profile_id] = profile
        return result

    def _write(self, profiles: dict[str, CameraCalibrationProfile]) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        document = {
            "schema_version": PROFILE_SCHEMA_VERSION,
            "profiles": [asdict(profile) for profile in profiles.values()],
        }
        temporary = self._file.with_suffix(".tmp")
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self._file)


def calibrate_checkerboard_images(
    image_paths: list[Path],
    *,
    device_label: str,
    board_columns: int,
    board_rows: int,
    square_size_mm: float,
    field_of_view_degrees: float | None = None,
    illumination_profile: str = "unknown",
    optical_metadata_source: str = "unknown",
) -> tuple[CameraCalibrationProfile, dict[str, Any]]:
    """Create a local camera profile from checkerboard photographs.

    ``board_columns`` and ``board_rows`` mean *inner-corner* counts. Source
    photographs are read only for this call and are never copied into the
    calibration store.
    """
    if not 10 <= len(image_paths) <= 40:
        raise CalibrationError("CALIBRATION_INPUT_INSUFFICIENT", "棋盘格标定需要选择 10 至 40 张本机图片。")
    if not 3 <= board_columns <= 20 or not 3 <= board_rows <= 20:
        raise CalibrationError("CALIBRATION_BOARD_INVALID", "棋盘格内角点横纵数量必须在 3 到 20 之间。")
    square_size = _finite_float(square_size_mm, "棋盘格方格边长")
    if not 0.1 <= square_size <= 100.0:
        raise CalibrationError("CALIBRATION_BOARD_INVALID", "棋盘格方格边长必须在 0.1 到 100 毫米之间。")
    normalized_label = str(device_label or "").strip()
    if not normalized_label or len(normalized_label) > 120:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "设备名称不能为空，且不能超过 120 个字符。")
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
    except Exception as exc:
        raise CalibrationError("CALIBRATION_RUNTIME_NOT_READY", "本机 OpenCV 或 NumPy 组件不可用，无法运行棋盘格标定。") from exc

    object_template = np.zeros((board_columns * board_rows, 3), np.float32)
    object_template[:, :2] = np.mgrid[0:board_columns, 0:board_rows].T.reshape(-1, 2) * square_size
    board_size = (board_columns, board_rows)
    object_points: list[Any] = []
    image_points: list[Any] = []
    rejected: list[dict[str, Any]] = []
    image_size: tuple[int, int] | None = None
    for index, path in enumerate(image_paths, start=1):
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            rejected.append({"index": index, "reason": "无法读取图片"})
            continue
        height, width = image.shape[:2]
        if width < 160 or height < 160:
            rejected.append({"index": index, "reason": "图片分辨率过低"})
            continue
        if image_size is None:
            image_size = (width, height)
        elif image_size != (width, height):
            rejected.append({"index": index, "reason": "与首张图片分辨率不一致"})
            continue
        grayscale = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        found, corners = _find_checkerboard_corners(cv2, grayscale, board_size)
        if not found or corners is None or len(corners) != board_columns * board_rows:
            rejected.append({"index": index, "reason": "未检测到完整棋盘格内角点"})
            continue
        refined = cv2.cornerSubPix(
            grayscale,
            corners,
            (11, 11),
            (-1, -1),
            (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001),
        )
        object_points.append(object_template.copy())
        image_points.append(refined)
    if len(object_points) < 10 or image_size is None:
        raise CalibrationError(
            "CALIBRATION_CORNERS_INSUFFICIENT",
            f"仅检测到 {len(object_points)} 张有效棋盘格图片，至少需要 10 张；请补充清晰、角度不同且分辨率一致的图片。",
        )
    try:
        rms, camera_matrix, distortion, rotations, translations = cv2.calibrateCamera(
            object_points, image_points, image_size, None, None
        )
    except Exception as exc:
        raise CalibrationError("CALIBRATION_FAILED", "棋盘格标定计算失败，请检查图片质量和角点设置。") from exc
    rms_value = _finite_float(rms, "重投影误差")
    per_view_errors = _per_view_reprojection_errors(
        cv2,
        np,
        object_points,
        image_points,
        rotations,
        translations,
        camera_matrix,
        distortion,
    )
    payload = {
        "device_label": normalized_label,
        "width": image_size[0],
        "height": image_size[1],
        "camera_matrix": [float(item) for item in camera_matrix.reshape(-1).tolist()],
        "distortion_coefficients": [float(item) for item in distortion.reshape(-1).tolist()],
        "source": "checkerboard",
        "status": "validated" if rms_value <= 0.8 else "draft",
        "checkerboard_images": len(object_points),
        "reprojection_error_px": rms_value,
        "field_of_view_degrees": field_of_view_degrees,
        "illumination_profile": illumination_profile,
        "optical_metadata_source": optical_metadata_source,
    }
    profile = profile_from_payload(payload)
    return profile, {
        "input_count": len(image_paths),
        "accepted_count": len(object_points),
        "rejected": rejected,
        "rms_reprojection_error_px": round(rms_value, 4),
        "per_view_reprojection_error_px": [round(value, 4) for value in per_view_errors],
        "validation_state": profile.status,
        "message": "棋盘格标定通过本机质量阈值。" if profile.status == "validated" else "棋盘格参数已计算，但重投影误差偏高；档案仅保存为草稿，不能用于设备级建图。",
        "notice": CALIBRATION_NOTICE,
    }


def _find_checkerboard_corners(cv2: Any, grayscale: Any, board_size: tuple[int, int]) -> tuple[bool, Any]:
    if hasattr(cv2, "findChessboardCornersSB"):
        found, corners = cv2.findChessboardCornersSB(grayscale, board_size, flags=0)
        if found:
            return bool(found), corners
    flags = cv2.CALIB_CB_ADAPTIVE_THRESH + cv2.CALIB_CB_NORMALIZE_IMAGE
    return cv2.findChessboardCorners(grayscale, board_size, flags)


def _per_view_reprojection_errors(
    cv2: Any,
    np: Any,
    object_points: list[Any],
    image_points: list[Any],
    rotations: list[Any],
    translations: list[Any],
    camera_matrix: Any,
    distortion: Any,
) -> list[float]:
    errors: list[float] = []
    for object_points_for_view, image_points_for_view, rotation, translation in zip(object_points, image_points, rotations, translations):
        projected, _ = cv2.projectPoints(object_points_for_view, rotation, translation, camera_matrix, distortion)
        error = cv2.norm(image_points_for_view, projected, cv2.NORM_L2) / max(1, len(projected))
        if math.isfinite(float(error)):
            errors.append(float(error))
    return errors


def profile_from_payload(payload: dict[str, Any]) -> CameraCalibrationProfile:
    if not isinstance(payload, dict):
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "设备标定档案格式无效。")
    profile_id = str(payload.get("profile_id") or f"calibration_{uuid4().hex}")
    profile_id = _validate_profile_id(profile_id)
    device_label = str(payload.get("device_label") or "").strip()
    if not device_label or len(device_label) > 120:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "设备名称不能为空，且不能超过 120 个字符。")
    width = _positive_int(payload.get("width"), "标定宽度")
    height = _positive_int(payload.get("height"), "标定高度")
    if width > 4096 or height > 4096:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "标定分辨率超出当前工作站支持范围。")
    matrix = _finite_numbers(payload.get("camera_matrix"), 9, "相机内参")
    if matrix[0] <= 0 or matrix[4] <= 0 or abs(matrix[8] - 1.0) > 0.01:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "相机内参不符合标准针孔相机矩阵要求。")
    distortion = _finite_numbers(payload.get("distortion_coefficients"), None, "畸变参数")
    if len(distortion) < 4 or len(distortion) > 14:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "畸变参数数量必须在 4 到 14 个之间。")
    source = str(payload.get("source") or "manual")
    if source not in {"checkerboard", "device_file", "manual"}:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "标定来源无效。")
    status = str(payload.get("status") or "draft")
    if status not in {"draft", "validated"}:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "标定状态无效。")
    image_count = _nonnegative_int(payload.get("checkerboard_images", 0), "标定样本数")
    reprojection = payload.get("reprojection_error_px")
    reprojection_value = None if reprojection is None else _finite_float(reprojection, "重投影误差")
    if reprojection_value is not None and reprojection_value < 0:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "重投影误差不能为负数。")
    if status == "validated":
        if source == "manual":
            raise CalibrationError("CALIBRATION_PROFILE_INVALID", "手工录入参数不能直接标记为已验证。")
        if image_count < 10 or reprojection_value is None or reprojection_value > 0.8:
            raise CalibrationError("CALIBRATION_PROFILE_INVALID", "已验证标定至少需要 10 张有效棋盘格图像且重投影误差不高于 0.8 像素。")
    field_of_view = _optional_field_of_view(payload.get("field_of_view_degrees"))
    illumination = _optical_metadata_text(payload.get("illumination_profile", "unknown"), "illumination_profile", 80)
    metadata_source = _optical_metadata_source(payload.get("optical_metadata_source", "unknown"))
    created_at = _timestamp_or_now(payload.get("created_at"))
    updated_at = _timestamp_or_now(payload.get("updated_at"))
    return CameraCalibrationProfile(
        profile_id=profile_id,
        device_label=device_label,
        width=width,
        height=height,
        camera_matrix=tuple(matrix),
        distortion_coefficients=tuple(distortion),
        source=source,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        checkerboard_images=image_count,
        reprojection_error_px=reprojection_value,
        created_at=created_at,
        updated_at=updated_at,
        field_of_view_degrees=field_of_view,
        illumination_profile=illumination,
        optical_metadata_source=metadata_source,
    )


def _validate_profile_id(value: str) -> str:
    normalized = value.strip()
    if not re.fullmatch(r"calibration_[a-z0-9]{8,64}", normalized):
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "设备标定档案标识无效。")
    return normalized


def _positive_int(value: Any, label: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", f"{label}必须为正整数。") from exc
    if number < 160:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", f"{label}必须不小于 160。")
    return number


def _nonnegative_int(value: Any, label: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", f"{label}必须为非负整数。") from exc
    if number < 0 or number > 500:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", f"{label}超出允许范围。")
    return number


def _finite_numbers(value: Any, expected_length: int | None, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or (expected_length is not None and len(value) != expected_length):
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", f"{label}格式无效。")
    return [_finite_float(item, label) for item in value]


def _finite_float(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", f"{label}必须为有限数值。") from exc
    if not math.isfinite(number):
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", f"{label}必须为有限数值。")
    return number


def _optional_field_of_view(value: Any) -> float | None:
    if value is None:
        return None
    field_of_view = _finite_float(value, "视场角")
    if not 20.0 <= field_of_view <= 220.0:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "视场角必须在 20 到 220 度之间。")
    return field_of_view


def _optical_metadata_text(value: Any, field: str, maximum: int) -> str:
    text = str(value or "unknown").strip()
    if not text or len(text) > maximum or any(ord(character) < 32 for character in text):
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", f"{field}格式无效。")
    return text


def _optical_metadata_source(value: Any) -> str:
    source = str(value or "unknown").strip()
    if source not in {"unknown", "manufacturer", "measured", "manual"}:
        raise CalibrationError("CALIBRATION_PROFILE_INVALID", "光学元数据来源无效。")
    return source


def _timestamp_or_now(value: Any) -> str:
    if isinstance(value, str) and value.endswith("Z") and len(value) >= 20:
        return value
    return _now()


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def profile_sha256(profile: CameraCalibrationProfile) -> str:
    """Fingerprint every optical parameter and validation field, not just its name."""
    payload = json.dumps(
        asdict(profile),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return sha256(payload).hexdigest()
