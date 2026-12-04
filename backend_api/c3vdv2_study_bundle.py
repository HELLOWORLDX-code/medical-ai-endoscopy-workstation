"""Strict local importer for C3VDv2 geometry-ground-truth study archives.

The importer deliberately accepts only the registered-video archive layout
published by the C3VDv2 maintainers.  It verifies provenance before any later
depth or pose benchmark can use the files, and it never treats the phantom
data, its mesh, or its camera calibration as patient anatomy.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import md5, sha256
import json
import math
from pathlib import Path, PurePosixPath
import re
from typing import Any
from zipfile import BadZipFile, ZipFile


DATASET_URL = "https://archive.data.jhu.edu/dataset.xhtml?persistentId=doi%3A10.7281%2FT1%2FJC64MK"
PROJECT_URL = "https://durrlab.github.io/C3VDv2/"
LICENSE = "CC BY 4.0"
MAX_ARCHIVE_BYTES = 4 * 1024 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 12 * 1024 * 1024 * 1024

_RGB_FRAME = re.compile(r"^rgb/\d{4}\.png$")
_DEPTH_FRAME = re.compile(r"^depth/\d{4}_depth\.tiff$")

# C3VD's public README documents a timestamp followed by a column-major 4x4
# pose. C3VDv2 coordinates stay quarantined until its archive and loader
# convention are independently verified against that contract.
POSE_LAYOUT_UNVERIFIED_MATRIX_16 = "unverified_matrix_16"
POSE_LAYOUT_UNVERIFIED_TIMESTAMP_17 = "unverified_timestamp_plus_16"


class C3VDv2BundleError(ValueError):
    """Raised when an archive cannot prove it is a usable study bundle."""


@dataclass(frozen=True)
class C3VDv2TruthFrame:
    """Reserved research-frame shape, unavailable until pose equivalence passes.

    Depth values are decoded from the official 16-bit 0-100 mm encoding.  The
    result deliberately contains no reconstructed points: C3VDv2 needs its
    omnidirectional camera model before pixels can be projected safely.
    """

    frame_index: int
    rgb_shape: tuple[int, int, int]
    depth_shape: tuple[int, int]
    depth_mm_min: float
    depth_mm_max: float
    valid_depth_ratio: float
    camera_to_world_pose: tuple[tuple[float, float, float, float], ...]

    def public_dict(self) -> dict[str, Any]:
        return {
            "dataset_id": "C3VDv2",
            "frame_index": self.frame_index,
            "rgb_shape": list(self.rgb_shape),
            "depth_shape": list(self.depth_shape),
            "depth_mm_min": self.depth_mm_min,
            "depth_mm_max": self.depth_mm_max,
            "valid_depth_ratio": self.valid_depth_ratio,
            "camera_to_world_pose": [list(row) for row in self.camera_to_world_pose],
            "depth_encoding": "uint16_linear_0_to_100_mm",
            "projection_state": "disabled_pending_verified_omnidirectional_camera_model",
            "clinical_scope": "research_benchmark_only_not_for_patient_claims",
            "notice": "该帧用于离线几何真值评估；尚未执行像素反投影、表面融合或患者三维重建。",
        }


@dataclass(frozen=True)
class C3VDv2BundleInspection:
    archive: str
    archive_md5: str
    archive_sha256: str
    archive_bytes: int
    rgb_frame_count: int
    depth_frame_count: int
    pose_present: bool
    coverage_mesh_present: bool
    pose_layout: str
    status: str
    limitations: tuple[str, ...]

    def public_dict(self) -> dict[str, Any]:
        return {
            "dataset_id": "C3VDv2",
            "archive": self.archive,
            "archive_md5": self.archive_md5,
            "archive_sha256": self.archive_sha256,
            "archive_bytes": self.archive_bytes,
            "rgb_frame_count": self.rgb_frame_count,
            "depth_frame_count": self.depth_frame_count,
            "pose_present": self.pose_present,
            "coverage_mesh_present": self.coverage_mesh_present,
            "pose_layout": self.pose_layout,
            "status": self.status,
            "source_url": DATASET_URL,
            "project_url": PROJECT_URL,
            "license": LICENSE,
            "clinical_scope": "research_benchmark_only_not_for_patient_claims",
            "limitations": list(self.limitations),
            "notice": "该数据为结肠仿真模型研究基准；仅用于深度、位姿与表面误差评估，不能映射或外推为患者肠道三维结果。",
        }


def inspect_registered_archive(archive_path: Path, *, expected_md5: str | None = None) -> C3VDv2BundleInspection:
    """Validate a locally downloaded C3VDv2 registered-video ZIP without extraction."""
    if not archive_path.is_file():
        raise C3VDv2BundleError("未找到本地 C3VDv2 压缩包。")
    size = archive_path.stat().st_size
    if size <= 0 or size > MAX_ARCHIVE_BYTES:
        raise C3VDv2BundleError("研究压缩包大小异常，已拒绝导入。")
    actual_md5 = _file_md5(archive_path)
    if expected_md5 is not None and actual_md5.lower() != _validate_md5(expected_md5):
        raise C3VDv2BundleError("研究压缩包 MD5 与官方登记值不一致，未导入。")
    try:
        with ZipFile(archive_path) as archive:
            entries = _safe_entry_names(archive)
            pose_rows, pose_layout = _read_pose_rows_with_layout(archive)
    except BadZipFile as exc:
        raise C3VDv2BundleError("研究压缩包损坏或不是有效 ZIP。") from exc

    rgb_count = sum(bool(_RGB_FRAME.fullmatch(name)) for name in entries)
    depth_count = sum(bool(_DEPTH_FRAME.fullmatch(name)) for name in entries)
    pose_present = "pose.txt" in entries
    coverage_mesh_present = "coverage_mesh.obj" in entries
    required_missing = []
    if not rgb_count:
        required_missing.append("rgb")
    if not depth_count:
        required_missing.append("depth")
    if not pose_present:
        required_missing.append("pose.txt")
    if not coverage_mesh_present:
        required_missing.append("coverage_mesh.obj")
    if required_missing:
        raise C3VDv2BundleError(f"压缩包不是完整的像素真值研究视频，缺少：{', '.join(required_missing)}。")
    if rgb_count != depth_count:
        raise C3VDv2BundleError("RGB 与深度帧数量不一致，未进入几何评测。")
    if len(pose_rows) != rgb_count:
        raise C3VDv2BundleError("位姿行数与 RGB 帧数量不一致，未进入几何评测。")
    return C3VDv2BundleInspection(
        archive=archive_path.name,
        archive_md5=actual_md5,
        archive_sha256=_file_sha256(archive_path),
        archive_bytes=size,
        rgb_frame_count=rgb_count,
        depth_frame_count=depth_count,
        pose_present=pose_present,
        coverage_mesh_present=coverage_mesh_present,
        pose_layout=pose_layout,
        status="registered_truth_bundle_pending_pose_validation",
        limitations=(
            "phantom_geometry_only",
            "requires_omnidirectional_camera_model",
            "not_a_patient_reconstruction",
            "no_clinical_measurement_or_diagnosis",
            "pose_layout_pending_official_loader_equivalence",
        ),
    )


def register_study_bundle(archive_path: Path, destination: Path, *, expected_md5: str | None = None) -> dict[str, Any]:
    """Persist an auditable manifest for a validated local research archive."""
    inspection = inspect_registered_archive(archive_path, expected_md5=expected_md5)
    record = inspection.public_dict()
    record["archive_path"] = str(archive_path.resolve())
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def load_registered_truth_frame(
    archive_path: Path,
    frame_index: int,
    *,
    expected_md5: str | None = None,
) -> C3VDv2TruthFrame:
    """Refuse raw pose-frame decoding until loader equivalence is verified.

    The archive is inspected first for provenance. The raw matrix is not
    returned because neither its layout nor its RGB pairing has been verified
    against an immutable official loader yet.
    """
    if not isinstance(frame_index, int) or isinstance(frame_index, bool) or frame_index < 0:
        raise C3VDv2BundleError("研究帧序号必须是非负整数。")
    inspection = inspect_registered_archive(archive_path, expected_md5=expected_md5)
    if inspection.pose_layout.startswith("unverified_"):
        raise C3VDv2BundleError(
            "C3VDv2 pose values remain unavailable pending official loader-equivalence validation. "
            "The archive may be registered for provenance only."
        )
    if frame_index >= inspection.rgb_frame_count:
        raise C3VDv2BundleError("研究帧序号超出已验证压缩包的范围。")

    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise C3VDv2BundleError("本地研究运行时缺少 OpenCV 或 NumPy，未读取几何真值帧。") from exc

    rgb_name = f"rgb/{frame_index:04d}.png"
    depth_name = f"depth/{frame_index:04d}_depth.tiff"
    try:
        with ZipFile(archive_path) as archive:
            rgb = cv2.imdecode(np.frombuffer(archive.read(rgb_name), dtype=np.uint8), cv2.IMREAD_COLOR)
            depth = cv2.imdecode(np.frombuffer(archive.read(depth_name), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            pose_rows = _read_pose_rows(archive)
    except (BadZipFile, KeyError, OSError) as exc:
        raise C3VDv2BundleError("已验证研究压缩包无法读取指定 RGB、深度或位姿帧。") from exc

    if rgb is None or depth is None:
        raise C3VDv2BundleError("研究帧图像解码失败，未进入几何评估。")
    if depth.dtype != np.uint16 or depth.ndim != 2:
        raise C3VDv2BundleError("深度帧不是 C3VDv2 约定的单通道 16 位深度真值。")
    if rgb.ndim != 3 or rgb.shape[:2] != depth.shape:
        raise C3VDv2BundleError("RGB 与深度帧尺寸不一致，未进入几何评估。")
    if frame_index >= len(pose_rows):
        raise C3VDv2BundleError("指定研究帧缺少对应位姿，未进入几何评估。")

    depth_mm = depth.astype(np.float32) * (100.0 / 65535.0)
    # The official loader treats encoded 0 and 65535 (100 mm) as invalid or
    # clipped depth. They must not become artificial far-wall geometry.
    valid = np.isfinite(depth_mm) & (depth > 0) & (depth < 65535)
    if not np.any(valid):
        raise C3VDv2BundleError("指定深度帧没有有效真值像素，未进入几何评估。")
    flat_pose = pose_rows[frame_index]
    pose = tuple(tuple(float(value) for value in flat_pose[row * 4 : row * 4 + 4]) for row in range(4))
    if not all(math.isfinite(value) for row in pose for value in row):
        raise C3VDv2BundleError("指定研究帧位姿包含非有限数值，未进入几何评估。")
    return C3VDv2TruthFrame(
        frame_index=frame_index,
        rgb_shape=tuple(int(value) for value in rgb.shape),
        depth_shape=tuple(int(value) for value in depth.shape),
        depth_mm_min=float(depth_mm[valid].min()),
        depth_mm_max=float(depth_mm[valid].max()),
        valid_depth_ratio=float(valid.mean()),
        camera_to_world_pose=pose,
    )


def _safe_entry_names(archive: ZipFile) -> set[str]:
    total_uncompressed = 0
    names: set[str] = set()
    for info in archive.infolist():
        path = PurePosixPath(info.filename)
        if path.is_absolute() or ".." in path.parts or "\\" in info.filename:
            raise C3VDv2BundleError("压缩包包含不安全路径，未导入。")
        total_uncompressed += max(0, info.file_size)
        if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
            raise C3VDv2BundleError("压缩包解压后的体积超过研究导入安全上限。")
        if not info.is_dir():
            names.add(info.filename)
    return names


def _read_pose_rows_legacy_16_only(archive: ZipFile) -> list[list[float]]:
    """Validate C3VDv2's documented one row-major 4x4 pose per RGB frame."""
    try:
        raw = archive.read("pose.txt")
    except KeyError:
        return []
    if len(raw) > 64 * 1024 * 1024:
        raise C3VDv2BundleError("位姿文件异常过大，未导入。")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise C3VDv2BundleError("位姿文件不是 UTF-8 文本，未导入。") from exc
    rows: list[list[float]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            values = [float(value) for value in re.split(r"[\s,]+", line.strip()) if value]
        except ValueError as exc:
            raise C3VDv2BundleError("位姿文件包含无法解析的数值，未导入。") from exc
        if len(values) != 16:
            raise C3VDv2BundleError("位姿文件不是每帧一条 4×4 矩阵，未导入。")
        rows.append(values)
    return rows


def _read_pose_rows_with_layout(archive: ZipFile) -> tuple[list[list[float]], str]:
    """Read 16- or 17-value logs without assigning metric pose semantics."""
    try:
        raw = archive.read("pose.txt")
    except KeyError:
        return [], POSE_LAYOUT_UNVERIFIED_MATRIX_16
    if len(raw) > 64 * 1024 * 1024:
        raise C3VDv2BundleError("Pose file exceeds the safe research-import limit.")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise C3VDv2BundleError("Pose file must be UTF-8 text.") from exc

    rows: list[list[float]] = []
    record_width: int | None = None
    for line in lines:
        if not line.strip():
            continue
        try:
            values = [float(value) for value in re.split(r"[\s,]+", line.strip()) if value]
        except ValueError as exc:
            raise C3VDv2BundleError("Pose file contains a non-numeric record.") from exc
        if len(values) not in (16, 17):
            raise C3VDv2BundleError("Pose records must contain 16 values, or a timestamp plus 16 values.")
        if record_width is None:
            record_width = len(values)
        elif len(values) != record_width:
            raise C3VDv2BundleError("Pose file mixes incompatible record widths.")
        rows.append(values)
    return (
        rows,
        POSE_LAYOUT_UNVERIFIED_TIMESTAMP_17 if record_width == 17 else POSE_LAYOUT_UNVERIFIED_MATRIX_16,
    )


def _read_pose_rows(archive: ZipFile) -> list[list[float]]:
    """Return matrix rows only when no timestamped pose convention is assumed."""
    rows, layout = _read_pose_rows_with_layout(archive)
    if layout != POSE_LAYOUT_UNVERIFIED_MATRIX_16:
        raise C3VDv2BundleError(
            "Timestamped C3VD pose records require official loader-equivalence validation before use."
        )
    return rows


def _validate_md5(value: str) -> str:
    normalized = value.strip().lower()
    if len(normalized) != 32 or any(character not in "0123456789abcdef" for character in normalized):
        raise C3VDv2BundleError("官方 MD5 格式无效，未导入。")
    return normalized


def _file_md5(path: Path) -> str:
    digest = md5()  # noqa: S324 - MD5 is only used to match the publisher's public checksum.
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _file_sha256(path: Path) -> str:
    """Keep a modern local integrity record in addition to publisher MD5."""
    digest = sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()
