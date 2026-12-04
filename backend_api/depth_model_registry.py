"""Fail-closed registry for future dense endoscopy reconstruction models."""

from __future__ import annotations

import json
import math
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


class DepthModelAdmissionError(RuntimeError):
    pass


REQUIRED_METRICS = {
    "depth_error_mm",
    "trajectory_drift",
    "point_surface_distance_mm",
    "valid_reconstruction_rate",
}
REQUIRED_MODEL_FIELDS = {
    "model_id",
    "version",
    "validation_status",
    "device_profiles",
    "validated_calibration_profiles",
    "model_provenance",
    "metrics",
    "model_path",
    "geometry_benchmark_report",
    "minimum_validation_case_count",
    "checkpoint_sha256",
    "research_acceptance_thresholds",
}
REQUIRED_THRESHOLD_FIELDS = {
    "max_depth_error_mm",
    "max_trajectory_drift",
    "max_point_surface_distance_mm",
    "min_valid_reconstruction_rate",
}


def dense_model_capability(manifest_path: Path | None = None) -> dict[str, Any]:
    """Return a public capability record; weak or missing evidence never enables a mesh."""
    path = manifest_path or Path(__file__).resolve().parents[1] / "models" / "endoscopy_depth_model.manifest.json"
    if not path.is_file():
        return _blocked("未安装经验证的内镜深度模型；系统仅提供可追溯的相对点云。")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blocked("内镜深度模型清单无效；系统仅提供可追溯的相对点云。")
    missing = [key for key in REQUIRED_MODEL_FIELDS if not payload.get(key)]
    metrics = payload.get("metrics") if isinstance(payload.get("metrics"), dict) else {}
    device_profiles = _normalized_device_profiles(payload.get("device_profiles"))
    calibration_profiles = _normalized_calibration_profiles(payload.get("validated_calibration_profiles"))
    model_provenance = _model_provenance(payload.get("model_provenance"))
    if missing or not device_profiles or set(device_profiles) != set(calibration_profiles) or model_provenance is None or not REQUIRED_METRICS <= set(metrics) or not all(_finite_number(metrics.get(key)) for key in REQUIRED_METRICS):
        return _blocked("内镜深度模型缺少设备适用范围或几何验证指标；系统仅提供可追溯的相对点云。")
    model_path = _resolve_local(path.parent, payload["model_path"])
    benchmark_path = _resolve_local(path.parent, payload["geometry_benchmark_report"])
    validation_status = str(payload.get("validation_status") or "")
    if validation_status not in {"approved", "local_evidence_candidate"} or not model_path.is_file():
        return _blocked("内镜深度模型尚未通过本地几何验证；系统仅提供可追溯的相对点云。")
    expected_hash = str(payload.get("checkpoint_sha256") or "").lower()
    if len(expected_hash) != 64 or any(character not in "0123456789abcdef" for character in expected_hash):
        return _blocked("内镜深度模型缺少有效的权重哈希；系统仅提供可追溯的相对点云。")
    if _file_sha256(model_path) != expected_hash:
        return _blocked("内镜深度模型文件与已验证的权重哈希不匹配；系统仅提供可追溯的相对点云。")
    if validation_status == "local_evidence_candidate":
        expected_report_hash = str(payload.get("geometry_benchmark_report_sha256") or "").lower()
        if len(expected_report_hash) != 64 or any(character not in "0123456789abcdef" for character in expected_report_hash):
            return _blocked("研究候选缺少有效的几何评估报告哈希；系统仅提供可追溯的相对点云。")
        if not benchmark_path.is_file() or _file_sha256(benchmark_path) != expected_report_hash:
            return _blocked("研究候选的几何评估报告已变化或无法校验；系统仅提供可追溯的相对点云。")
    report = _load_benchmark_report(benchmark_path)
    minimum_case_count = payload.get("minimum_validation_case_count")
    if not isinstance(minimum_case_count, int) or minimum_case_count < 1:
        return _blocked("内镜深度模型缺少有效的最小几何验证病例数；系统仅提供可追溯的相对点云。")
    if report is None or report.get("status") != "research_evidence_ready":
        return _blocked("内镜深度模型未附带完整的独立几何评估报告；系统仅提供可追溯的相对点云。")
    if int(report.get("valid_case_count") or 0) < minimum_case_count:
        return _blocked("内镜深度模型的几何验证病例数不足；系统仅提供可追溯的相对点云。")
    report_metrics = report.get("metrics") if isinstance(report.get("metrics"), dict) else {}
    if not REQUIRED_METRICS <= set(report_metrics) or not all(_finite_number(report_metrics.get(key)) for key in REQUIRED_METRICS):
        return _blocked("内镜深度模型的几何评估指标不完整；系统仅提供可追溯的相对点云。")
    thresholds = payload.get("research_acceptance_thresholds")
    if not _valid_research_thresholds(thresholds):
        return _blocked("内镜深度模型缺少有效的预登记研究验收阈值；系统仅提供可追溯的相对点云。")
    if not _metrics_meet_thresholds(report_metrics, thresholds):
        return _blocked("内镜深度模型未达到预登记的研究几何验收阈值；系统仅提供可追溯的相对点云。")
    return {
        "state": "research_candidate_local_evidence",
        "mesh_enabled": False,
        "message": "已检测到本地证据深度模型候选；尚未获得独立几何、设备级连续视频与病例授权验证，不能开放网格。",
        "model_id": str(payload["model_id"]),
        "version": str(payload["version"]),
        "checkpoint_sha256": expected_hash,
        "device_profiles": device_profiles,
        "validated_calibration_profiles": calibration_profiles,
        "model_provenance": model_provenance,
        "runtime_output_contract": _runtime_output_contract(payload.get("runtime_output_contract")),
        "relative_runtime_output_contract": _relative_runtime_output_contract(payload.get("relative_runtime_output_contract")),
        "valid_case_count": int(report["valid_case_count"]),
        "notice": "深度模型结果仅供研究和医生复核，不作为独立诊断或毫米测量结论。",
    }


def _blocked(message: str) -> dict[str, Any]:
    return {
        "state": "unavailable",
        "mesh_enabled": False,
        "message": message,
        "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
    }


def _resolve_local(root: Path, value: Any) -> Path:
    candidate = (root / str(value)).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as exc:
        raise DepthModelAdmissionError("深度模型清单包含越界的本地文件路径。") from exc
    return candidate


def _load_benchmark_report(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _finite_number(value: Any) -> bool:
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(float(value))


def _normalized_device_profiles(value: Any) -> list[str]:
    """Keep model/device applicability explicit at the runtime boundary."""
    if not isinstance(value, list):
        return []
    return sorted({str(item).strip() for item in value if str(item).strip()})


def _normalized_calibration_profiles(value: Any) -> dict[str, str]:
    """Require a candidate to bind each device profile to one immutable calibration hash."""
    if not isinstance(value, dict):
        return {}
    normalized: dict[str, str] = {}
    for profile_id, profile_hash in value.items():
        identifier = str(profile_id or "").strip()
        checksum = str(profile_hash or "").strip().lower()
        if not identifier or len(checksum) != 64 or any(character not in "0123456789abcdef" for character in checksum):
            return {}
        normalized[identifier] = checksum
    return dict(sorted(normalized.items()))


def _model_provenance(value: Any) -> dict[str, Any] | None:
    """Keep source, license, and executable environment reviewable before admission."""
    if not isinstance(value, dict):
        return None
    source_repository_url = str(value.get("source_repository_url") or "").strip()
    parsed = urlparse(source_repository_url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        return None
    code_license = str(value.get("code_license") or "").strip()
    weights_license = str(value.get("weights_license") or "").strip()
    runtime_entrypoint = str(value.get("runtime_entrypoint") or "").strip()
    environment = value.get("runtime_environment")
    if (
        not code_license
        or code_license.lower() == "unknown"
        or not weights_license
        or weights_license.lower() == "unknown"
        or not runtime_entrypoint
        or len(runtime_entrypoint) > 240
        or any(character in runtime_entrypoint for character in "\r\n\x00")
        or not isinstance(environment, dict)
    ):
        return None
    python_version = str(environment.get("python_version") or "").strip()
    platform = str(environment.get("platform") or "").strip()
    acceleration = str(environment.get("acceleration") or "").strip()
    if not python_version or platform not in {"windows", "linux", "cross_platform"} or acceleration not in {"cpu", "cuda", "cpu_or_cuda"}:
        return None
    return {
        "source_repository_url": source_repository_url,
        "code_license": code_license,
        "weights_license": weights_license,
        "runtime_entrypoint": runtime_entrypoint,
        "runtime_environment": {
            "python_version": python_version,
            "platform": platform,
            "acceleration": acceleration,
        },
    }


def _runtime_output_contract(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    conventions = value.get("pose_conventions")
    if value.get("depth_unit") != "mm" or value.get("scope") != "research_candidate_only_no_patient_mesh" or not isinstance(conventions, list):
        return None
    allowed = {"c2w_meters_column", "c2w_millimeters_row"}
    if not conventions or any(item not in allowed for item in conventions):
        return None
    minimum_depth_mm = value.get("minimum_depth_mm")
    maximum_depth_mm = value.get("maximum_depth_mm")
    minimum_valid_depth_ratio = value.get("minimum_valid_depth_ratio")
    max_adjacent_median_depth_ratio = value.get("max_adjacent_median_depth_ratio")
    if (
        not _finite_number(minimum_depth_mm)
        or not _finite_number(maximum_depth_mm)
        or not _finite_number(minimum_valid_depth_ratio)
        or not _finite_number(max_adjacent_median_depth_ratio)
        or not 1.0 <= float(minimum_depth_mm) <= 100.0
        or not float(minimum_depth_mm) < float(maximum_depth_mm) <= 500.0
        or not 0.10 <= float(minimum_valid_depth_ratio) <= 0.90
        or not 1.10 <= float(max_adjacent_median_depth_ratio) <= 5.0
    ):
        return None
    return {
        "depth_unit": "mm",
        "pose_conventions": sorted(set(conventions)),
        "scope": "research_candidate_only_no_patient_mesh",
        "minimum_depth_mm": float(minimum_depth_mm),
        "maximum_depth_mm": float(maximum_depth_mm),
        "minimum_valid_depth_ratio": float(minimum_valid_depth_ratio),
        "max_adjacent_median_depth_ratio": float(max_adjacent_median_depth_ratio),
    }


def _relative_runtime_output_contract(value: Any) -> dict[str, Any] | None:
    """Validate the distinct, non-metric contract used by relative candidates."""
    if not isinstance(value, dict):
        return None
    conventions = value.get("pose_conventions")
    if (
        value.get("depth_unit") != "model_relative"
        or value.get("scope") != "relative_geometry_research_only_no_mesh_or_measurement"
        or value.get("allow_uncalibrated_video") is not True
        or conventions != ["c2w_model_relative"]
    ):
        return None
    return {
        "depth_unit": "model_relative",
        "pose_conventions": ["c2w_model_relative"],
        "scope": "relative_geometry_research_only_no_mesh_or_measurement",
        "allow_uncalibrated_video": True,
    }


def _valid_research_thresholds(value: Any) -> bool:
    """Require a pre-registered benchmark target before admitting a candidate.

    These are research gates, not clinical safety limits. Their purpose is to
    prevent a later evaluator from moving the goalposts after seeing results.
    """
    if not isinstance(value, dict) or not REQUIRED_THRESHOLD_FIELDS <= set(value):
        return False
    for key in REQUIRED_THRESHOLD_FIELDS:
        if not _finite_number(value.get(key)):
            return False
    return (
        all(float(value[key]) >= 0.0 for key in REQUIRED_THRESHOLD_FIELDS - {"min_valid_reconstruction_rate"})
        and 0.05 <= float(value["min_valid_reconstruction_rate"]) <= 1.0
    )


def _metrics_meet_thresholds(metrics: dict[str, Any], thresholds: dict[str, Any]) -> bool:
    return bool(
        float(metrics["depth_error_mm"]) <= float(thresholds["max_depth_error_mm"])
        and float(metrics["trajectory_drift"]) <= float(thresholds["max_trajectory_drift"])
        and float(metrics["point_surface_distance_mm"]) <= float(thresholds["max_point_surface_distance_mm"])
        and float(metrics["valid_reconstruction_rate"]) >= float(thresholds["min_valid_reconstruction_rate"])
    )


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()
