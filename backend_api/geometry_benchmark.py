"""Offline, fail-closed evaluation for research endoscopy geometry models.

The application must never turn an arbitrary depth/pose checkpoint into a
clinical-looking mesh.  This module evaluates a candidate only when it is
paired with explicitly supplied geometry ground truth.  Missing correspondences
are reported as missing evidence, not estimated or filled with a proxy value.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any


REQUIRED_METRICS = (
    "depth_error_mm",
    "trajectory_drift",
    "point_surface_distance_mm",
    "lesion_localization_error_mm",
    "valid_reconstruction_rate",
)


class GeometryBenchmarkError(ValueError):
    """Raised when a benchmark package does not contain usable truth data."""


@dataclass(frozen=True)
class GeometryBenchmarkResult:
    case_count: int
    valid_case_count: int
    metrics: dict[str, float | None]
    missing_evidence: list[str]
    status: str
    notice: str = "几何评估仅用于研究验证，不构成临床诊断、病灶尺寸或手术决策依据。"

    def public_dict(self) -> dict[str, Any]:
        return {
            "case_count": self.case_count,
            "valid_case_count": self.valid_case_count,
            "metrics": self.metrics,
            "missing_evidence": self.missing_evidence,
            "status": self.status,
            "notice": self.notice,
        }


def evaluate_geometry_package(package: dict[str, Any]) -> GeometryBenchmarkResult:
    """Evaluate exact correspondence pairs supplied by a truth-labelled package.

    A package is intentionally simple and portable JSON.  Every evaluated case
    needs independently acquired truth fields.  The evaluator refuses to infer
    depth, scale, lesions, or correspondences from the prediction itself.
    """
    _validate_provenance(package.get("provenance"))
    cases = package.get("cases")
    if not isinstance(cases, list) or not cases:
        raise GeometryBenchmarkError("评估包缺少 cases；未执行几何模型准入。")

    values: dict[str, list[float]] = {metric: [] for metric in REQUIRED_METRICS}
    missing: set[str] = set()
    valid_cases = 0
    for case in cases:
        if not isinstance(case, dict):
            missing.add("存在无效病例记录")
            continue
        _validate_case_identity(case)
        outcome = _evaluate_case(case)
        for metric, value in outcome["metrics"].items():
            if value is None:
                missing.add(f"{case.get('case_id', 'unknown')} 缺少 {metric} 真值对应")
            else:
                values[metric].append(value)
        if outcome["complete"]:
            valid_cases += 1

    metrics = {
        metric: (sum(numbers) / len(numbers) if numbers else None)
        for metric, numbers in values.items()
    }
    status = "research_evidence_ready" if valid_cases and all(metrics[metric] is not None for metric in REQUIRED_METRICS) else "insufficient_ground_truth"
    return GeometryBenchmarkResult(
        case_count=len(cases),
        valid_case_count=valid_cases,
        metrics=metrics,
        missing_evidence=sorted(missing),
        status=status,
    )


def _validate_provenance(provenance: Any) -> None:
    if not isinstance(provenance, dict):
        raise GeometryBenchmarkError("评估包缺少独立真值来源说明；未执行几何模型准入。")
    if provenance.get("independent_from_candidate") is not True:
        raise GeometryBenchmarkError("几何真值未声明独立于候选模型；未执行几何模型准入。")
    modality = provenance.get("truth_modality")
    allowed_modalities = {"3d_scan", "ct", "stereo_depth", "structured_light", "validated_simulator", "calibrated_phantom"}
    if modality not in allowed_modalities:
        raise GeometryBenchmarkError("几何真值类型不受支持；必须使用扫描、CT、立体深度、结构光、经验证仿真或标定模型。")
    if not isinstance(provenance.get("truth_reference"), str) or not provenance["truth_reference"].strip():
        raise GeometryBenchmarkError("评估包缺少可追溯的真值参考编号；未执行几何模型准入。")


def _validate_case_identity(case: dict[str, Any]) -> None:
    for field in ("case_id", "truth_reference_id"):
        if not isinstance(case.get(field), str) or not case[field].strip():
            raise GeometryBenchmarkError(f"评估病例缺少 {field}；未执行几何模型准入。")


def evaluate_geometry_file(source: Path, destination: Path | None = None) -> dict[str, Any]:
    """Read one locally supplied benchmark package and optionally save its report."""
    try:
        package = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GeometryBenchmarkError("无法读取本地几何评估包。") from exc
    result = evaluate_geometry_package(package).public_dict()
    result["source"] = source.name
    if destination:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _evaluate_case(case: dict[str, Any]) -> dict[str, Any]:
    prediction = case.get("prediction") if isinstance(case.get("prediction"), dict) else {}
    truth = case.get("ground_truth") if isinstance(case.get("ground_truth"), dict) else {}
    metrics = {
        "depth_error_mm": _mean_absolute_error(prediction.get("depth_mm"), truth.get("depth_mm")),
        "trajectory_drift": _mean_point_distance(prediction.get("trajectory_mm"), truth.get("trajectory_mm")),
        "point_surface_distance_mm": _mean_point_distance(prediction.get("surface_points_mm"), truth.get("surface_points_mm")),
        "lesion_localization_error_mm": _mean_point_distance(prediction.get("lesion_centers_mm"), truth.get("lesion_centers_mm")),
        "valid_reconstruction_rate": _reconstruction_success(prediction.get("reconstruction_valid"), truth.get("reconstruction_expected")),
    }
    return {"metrics": metrics, "complete": all(value is not None for value in metrics.values())}


def _mean_absolute_error(predicted: Any, expected: Any) -> float | None:
    if not isinstance(predicted, list) or not isinstance(expected, list) or not predicted or len(predicted) != len(expected):
        return None
    errors: list[float] = []
    for actual, truth in zip(predicted, expected):
        if not _finite_number(actual) or not _finite_number(truth):
            return None
        errors.append(abs(float(actual) - float(truth)))
    return sum(errors) / len(errors)


def _mean_point_distance(predicted: Any, expected: Any) -> float | None:
    if not isinstance(predicted, list) or not isinstance(expected, list) or not predicted or len(predicted) != len(expected):
        return None
    distances: list[float] = []
    for actual, truth in zip(predicted, expected):
        if not _valid_point(actual) or not _valid_point(truth):
            return None
        distances.append(math.sqrt(sum((float(a) - float(b)) ** 2 for a, b in zip(actual, truth))))
    return sum(distances) / len(distances)


def _reconstruction_success(predicted: Any, expected: Any) -> float | None:
    if not isinstance(predicted, bool) or not isinstance(expected, bool):
        return None
    return 1.0 if predicted == expected else 0.0


def _finite_number(value: Any) -> bool:
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(float(value))


def _valid_point(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 3 and all(_finite_number(item) for item in value)
