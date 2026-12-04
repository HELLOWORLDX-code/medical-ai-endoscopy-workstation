"""Optional image quality/material classifier with heuristic fallback."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.image_module import assess_image_material, extract_image_descriptors
from src.model_readiness import assess_quality_model_readiness, load_metrics_file


NOTICE = "图片质量判断仅用于选择分析流程，不能替代医生对原始内镜图和报告的复核。"
DEFAULT_MODEL_RELATIVE = Path("models") / "endoscopy_quality.pt"
DEFAULT_ARCHITECTURE = "mobilenet_v3_small"
IMAGE_SIZE = 224

QUALITY_CLASSES: list[dict[str, Any]] = [
    {
        "id": "clear_endoscopy",
        "name": "清晰内镜图",
        "analysis_route": "图像检测优先",
        "image_model_allowed": True,
        "yolo_allowed": True,
        "suggestion": "可进入YOLO和多病种图像模型；仍需结合报告文字和医生复核。",
    },
    {
        "id": "report_sheet",
        "name": "报告单截图/纸质报告照片",
        "analysis_route": "OCR文字优先",
        "image_model_allowed": False,
        "yolo_allowed": False,
        "suggestion": "优先OCR识别报告文字，或裁剪清晰内镜小图后再做图像检测。",
    },
    {
        "id": "low_quality",
        "name": "低质量图：模糊/过暗/反光",
        "analysis_route": "重拍或裁剪",
        "image_model_allowed": False,
        "yolo_allowed": False,
        "suggestion": "建议重新导出或拍摄清晰内镜图，避免把低质量图硬判为疾病。",
    },
    {
        "id": "non_endoscopy",
        "name": "非内镜/信息不足图片",
        "analysis_route": "补充资料",
        "image_model_allowed": False,
        "yolo_allowed": False,
        "suggestion": "请上传内镜原图、关键小图，或粘贴检查所见/诊断意见文字。",
    },
]

CLASS_BY_ID = {item["id"]: item for item in QUALITY_CLASSES}
DEFAULT_LABEL_IDS = [item["id"] for item in QUALITY_CLASSES]


def app_root() -> Path:
    return Path(__file__).resolve().parents[1]


def model_path() -> Path:
    return app_root() / DEFAULT_MODEL_RELATIVE


def metrics_path() -> Path:
    return model_path().with_suffix(".metrics.json")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_quality_readiness() -> dict[str, Any]:
    path = metrics_path()
    metrics = load_metrics_file(path)
    readiness = assess_quality_model_readiness(metrics)
    return {
        "metrics": metrics,
        "readiness": readiness,
        "metrics_path": str(path),
        "metrics_exists": path.exists(),
    }


def _quality_model_id(data: dict[str, Any]) -> str:
    return str(data.get("quality_model_id") or data.get("model_id") or "").strip()


def _same_metric_value(left: Any, right: Any) -> bool:
    try:
        return json_stable(left) == json_stable(right)
    except Exception:
        return left == right


def json_stable(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def quality_checkpoint_binding_problem(metrics: dict[str, Any], checkpoint_path: Path) -> str:
    expected_hash = str(metrics.get("checkpoint_sha256", "")).strip().lower()
    if not expected_hash:
        return "图片质量模型指标文件缺少 checkpoint_sha256，无法确认指标与模型文件是否对应。"
    try:
        actual_hash = file_sha256(checkpoint_path).lower()
    except Exception as exc:
        return f"无法读取图片质量模型文件指纹：{exc}"
    if actual_hash != expected_hash:
        return "图片质量模型文件与准入指标文件不匹配，已使用启发式质量门控兜底。"
    return ""


def quality_checkpoint_metrics_problem(sidecar_metrics: dict[str, Any], bundle: dict[str, Any]) -> str:
    checkpoint_metrics = bundle.get("metrics")
    if not isinstance(checkpoint_metrics, dict) or not checkpoint_metrics:
        return "图片质量模型checkpoint缺少内嵌metrics，无法确认模型与准入指标一致。"

    sidecar_model_id = _quality_model_id(sidecar_metrics)
    checkpoint_model_id = _quality_model_id(bundle)
    checkpoint_metric_model_id = _quality_model_id(checkpoint_metrics)
    if not sidecar_model_id or not checkpoint_model_id or not checkpoint_metric_model_id:
        return "图片质量模型缺少 quality_model_id，无法确认模型与指标属于同一训练产物。"
    if sidecar_model_id != checkpoint_model_id or sidecar_model_id != checkpoint_metric_model_id:
        return "图片质量模型ID与准入指标文件不一致，已使用启发式质量门控兜底。"

    if str(sidecar_metrics.get("scope_note", "")) != str(bundle.get("scope_note", "")):
        return "图片质量模型scope_note与准入指标文件不一致，已使用启发式质量门控兜底。"

    required_metric_keys = [
        "quality_model_id",
        "accuracy",
        "balanced_accuracy",
        "rejection_recall_min",
        "rejection_recall_mean",
        "clear_endoscopy_precision",
        "per_class",
        "confusion_matrix",
    ]
    for key in required_metric_keys:
        if key not in sidecar_metrics:
            return f"图片质量模型指标文件缺少 {key}，已使用启发式质量门控兜底。"
        if key not in checkpoint_metrics:
            return f"图片质量模型checkpoint内嵌metrics缺少 {key}，已使用启发式质量门控兜底。"
        if not _same_metric_value(sidecar_metrics.get(key), checkpoint_metrics.get(key)):
            return f"图片质量模型checkpoint内嵌metrics与准入指标文件字段 {key} 不一致，已使用启发式质量门控兜底。"
    return ""


def choose_device() -> str:
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def confidence_level(confidence: float) -> str:
    if confidence >= 0.80:
        return "高"
    if confidence >= 0.55:
        return "中"
    return "低"


def _build_model(architecture: str, num_classes: int):
    try:
        import torch
        from torchvision import models
    except Exception as exc:
        raise RuntimeError("图片质量模型需要 torch/torchvision 组件，请重新运行一键安装。") from exc

    architecture = architecture.lower()
    if architecture == "mobilenet_v3_small":
        model = models.mobilenet_v3_small(weights=None)
        in_features = model.classifier[3].in_features
        model.classifier[3] = torch.nn.Linear(in_features, num_classes)
    elif architecture == "efficientnet_b0":
        model = models.efficientnet_b0(weights=None)
        in_features = model.classifier[1].in_features
        model.classifier[1] = torch.nn.Linear(in_features, num_classes)
    elif architecture == "convnext_tiny":
        model = models.convnext_tiny(weights=None)
        in_features = model.classifier[2].in_features
        model.classifier[2] = torch.nn.Linear(in_features, num_classes)
    else:
        raise ValueError(f"暂不支持的图片质量模型结构：{architecture}")
    return model


@lru_cache(maxsize=1)
def load_quality_classifier_once() -> dict[str, Any]:
    import torch

    path = model_path()
    if not path.exists():
        raise FileNotFoundError(f"未找到图片质量模型：{path}")
    checkpoint = torch.load(path, map_location="cpu")
    if not isinstance(checkpoint, dict):
        raise ValueError("图片质量模型格式不正确，应为包含 state_dict 的 checkpoint。")

    raw_labels = checkpoint.get("labels") or checkpoint.get("label_ids")
    if not isinstance(raw_labels, list) or not raw_labels:
        raise ValueError("图片质量模型checkpoint缺少显式 labels。")
    labels = [str(item) for item in raw_labels]
    architecture = str(checkpoint.get("architecture", DEFAULT_ARCHITECTURE))
    state_dict = checkpoint.get("state_dict") or checkpoint.get("model_state_dict")
    if state_dict is None:
        raise ValueError("图片质量模型缺少 state_dict。")

    model = _build_model(architecture, len(labels))
    model.load_state_dict(state_dict)
    device = choose_device()
    model.to(device)
    model.eval()
    return {
        "model": model,
        "labels": labels,
        "architecture": architecture,
        "device": device,
        "path": str(path),
        "metrics": checkpoint.get("metrics", {}),
        "quality_model_id": _quality_model_id(checkpoint),
        "scope_note": str(checkpoint.get("scope_note", "")),
    }


def _image_tensor(image_bytes: bytes):
    import torch

    image = Image.open(BytesIO(image_bytes)).convert("RGB").resize((IMAGE_SIZE, IMAGE_SIZE))
    arr = np.asarray(image).astype("float32") / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype="float32")
    std = np.array([0.229, 0.224, 0.225], dtype="float32")
    arr = (arr - mean) / std
    arr = np.transpose(arr, (2, 0, 1))
    return torch.from_numpy(arr).unsqueeze(0)


def _label_from_material(material_gate: dict[str, Any]) -> str:
    material = str(material_gate.get("material_type", ""))
    if "报告单" in material:
        return "report_sheet"
    if "非内镜" in material or "信息不足" in material:
        return "non_endoscopy"
    if "低质量" in material or material_gate.get("image_model_allowed") is False:
        return "low_quality"
    return "clear_endoscopy"


def _fallback_result(reason: str, material_gate: dict[str, Any]) -> dict[str, Any]:
    label_id = _label_from_material(material_gate)
    meta = CLASS_BY_ID[label_id]
    confidence = 0.72 if label_id != "clear_endoscopy" else 0.62
    reasons = [str(item) for item in material_gate.get("reasons", []) if item]
    return {
        "available": False,
        "used_fallback": True,
        "reason": reason,
        "label_id": label_id,
        "label": meta["name"],
        "confidence": confidence,
        "confidence_level": confidence_level(confidence),
        "analysis_route": material_gate.get("analysis_route", meta["analysis_route"]),
        "image_model_allowed": bool(material_gate.get("image_model_allowed", meta["image_model_allowed"])),
        "yolo_allowed": bool(material_gate.get("yolo_allowed", meta["yolo_allowed"])),
        "evidence": reasons or ["使用启发式材料/质量门控作为图片质量模型兜底。"],
        "suggestions": list(material_gate.get("suggestions", [])) or [meta["suggestion"]],
        "source": "heuristic_material_gate",
        "notice": NOTICE,
    }


def classify_image_quality(
    image_bytes: bytes,
    image_name: str = "",
    *,
    descriptors: dict[str, float] | None = None,
    material_gate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify image material/quality, falling back to existing gates if needed."""
    if descriptors is None:
        try:
            descriptors = extract_image_descriptors(image_bytes)
        except Exception as exc:
            gate = {
                "material_type": "非内镜/信息不足图片",
                "analysis_route": "补充资料",
                "image_model_allowed": False,
                "yolo_allowed": False,
                "reasons": [f"图片无法解析：{exc}"],
                "suggestions": ["请换成清晰JPG/PNG内镜截图，或补充报告文字。"],
            }
            return _fallback_result("图片无法解析，已使用保守质量门控。", gate)
    material_gate = material_gate or assess_image_material(descriptors)

    path = model_path()
    if not path.exists():
        return _fallback_result(f"图片质量模型待训练：未找到 {path}", material_gate)
    readiness_bundle = load_quality_readiness()
    readiness = readiness_bundle["readiness"]
    if not readiness.get("passed"):
        fallback = _fallback_result(
            f"图片质量模型未通过准入：{readiness.get('status', '未知状态')}。已使用启发式质量门控兜底。",
            material_gate,
        )
        fallback["quality_model_readiness"] = readiness
        fallback["quality_model_metrics_path"] = readiness_bundle["metrics_path"]
        fallback["quality_model_metrics_exists"] = readiness_bundle["metrics_exists"]
        return fallback
    binding_problem = quality_checkpoint_binding_problem(readiness_bundle["metrics"], path)
    if binding_problem:
        fallback = _fallback_result(binding_problem, material_gate)
        fallback["quality_model_readiness"] = readiness
        fallback["quality_model_metrics_path"] = readiness_bundle["metrics_path"]
        fallback["quality_model_metrics_exists"] = readiness_bundle["metrics_exists"]
        fallback["quality_model_expected_sha256"] = str(readiness_bundle["metrics"].get("checkpoint_sha256", ""))
        return fallback
    try:
        bundle = load_quality_classifier_once()
        sidecar_model_id = _quality_model_id(readiness_bundle["metrics"])
        checkpoint_model_id = _quality_model_id(bundle)
        if not sidecar_model_id or not checkpoint_model_id or sidecar_model_id != checkpoint_model_id:
            fallback = _fallback_result(
                "图片质量模型ID与准入指标文件不一致，已使用启发式质量门控兜底。",
                material_gate,
            )
            fallback["quality_model_readiness"] = readiness
            fallback["quality_model_metrics_path"] = readiness_bundle["metrics_path"]
            fallback["quality_model_metrics_exists"] = readiness_bundle["metrics_exists"]
            fallback["sidecar_quality_model_id"] = sidecar_model_id
            fallback["checkpoint_quality_model_id"] = checkpoint_model_id
            return fallback
        if list(bundle["labels"]) != list(readiness.get("labels", [])):
            fallback = _fallback_result(
                "图片质量模型标签与准入指标文件不一致，已使用启发式质量门控兜底。",
                material_gate,
            )
            fallback["quality_model_readiness"] = readiness
            fallback["quality_model_metrics_path"] = readiness_bundle["metrics_path"]
            fallback["quality_model_metrics_exists"] = readiness_bundle["metrics_exists"]
            fallback["checkpoint_labels"] = list(bundle["labels"])
            return fallback
        metrics_problem = quality_checkpoint_metrics_problem(readiness_bundle["metrics"], bundle)
        if metrics_problem:
            fallback = _fallback_result(metrics_problem, material_gate)
            fallback["quality_model_readiness"] = readiness
            fallback["quality_model_metrics_path"] = readiness_bundle["metrics_path"]
            fallback["quality_model_metrics_exists"] = readiness_bundle["metrics_exists"]
            fallback["sidecar_quality_model_id"] = sidecar_model_id
            fallback["checkpoint_quality_model_id"] = checkpoint_model_id
            return fallback
        tensor = _image_tensor(image_bytes).to(bundle["device"])
        import torch

        with torch.no_grad():
            logits = bundle["model"](tensor)
            probabilities = torch.softmax(logits, dim=1)[0].detach().cpu().numpy()
    except Exception as exc:
        return _fallback_result(f"图片质量模型不可用，已使用启发式兜底：{exc}", material_gate)

    labels = bundle["labels"]
    ranked = sorted(
        [
            {
                "label_id": labels[idx],
                "label": CLASS_BY_ID.get(labels[idx], {"name": labels[idx]})["name"],
                "confidence": round(float(prob), 4),
            }
            for idx, prob in enumerate(probabilities)
        ],
        key=lambda item: item["confidence"],
        reverse=True,
    )
    top = ranked[0] if ranked else {"label_id": "non_endoscopy", "label": "非内镜/信息不足图片", "confidence": 0.0}
    meta = CLASS_BY_ID.get(top["label_id"], CLASS_BY_ID["non_endoscopy"])
    return {
        "available": True,
        "used_fallback": False,
        "image": image_name,
        "label_id": top["label_id"],
        "label": top["label"],
        "confidence": float(top["confidence"]),
        "confidence_level": confidence_level(float(top["confidence"])),
        "analysis_route": meta["analysis_route"],
        "image_model_allowed": bool(meta["image_model_allowed"]),
        "yolo_allowed": bool(meta["yolo_allowed"]),
        "evidence": [f"图片质量模型Top结果：{top['label']}，可信度 {float(top['confidence']) * 100:.1f}%。"],
        "suggestions": [meta["suggestion"]],
        "top_predictions": ranked[:4],
        "architecture": bundle["architecture"],
        "device": bundle["device"],
        "model_path": bundle["path"],
        "metrics": readiness_bundle["metrics"],
        "quality_model_readiness": readiness,
        "quality_model_metrics_path": readiness_bundle["metrics_path"],
        "quality_model_metrics_exists": readiness_bundle["metrics_exists"],
        "scope_note": bundle.get("scope_note", ""),
        "source": "quality_model",
        "notice": NOTICE,
    }
