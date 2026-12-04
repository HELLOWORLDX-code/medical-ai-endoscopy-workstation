"""Multi-class endoscopy image classification interface.

This module is intentionally optional at runtime. The software can ship before
the classifier is trained; callers receive a structured "model pending" result
instead of a crash. Once ``models/endoscopy_multiclass.pt`` exists, the same
interface loads it once and returns disease-scene probabilities.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.model_readiness import assess_multiclass_readiness, load_metrics_file
from src.scene_advice import build_scene_advice


NOTICE = "AI图像分类结果仅供医生复核参考，不作为独立诊断结论。"
DEFAULT_MODEL_RELATIVE = Path("models") / "endoscopy_multiclass.pt"
DEFAULT_ARCHITECTURE = "convnext_tiny"
IMAGE_SIZE = 224

CLASS_SCENES: list[dict[str, str]] = [
    {
        "id": "normal",
        "name": "正常/未见明显异常",
        "risk_level": "常规复核",
        "review_priority": "常规复核",
        "suggestion": "如无报警症状，可结合报告文字和医生意见常规随访。",
    },
    {
        "id": "gastritis",
        "name": "慢性胃炎/充血",
        "risk_level": "低风险",
        "review_priority": "常规复核",
        "suggestion": "建议结合幽门螺杆菌、症状和用药史评估炎症管理。",
    },
    {
        "id": "erosion",
        "name": "糜烂性胃炎",
        "risk_level": "低风险",
        "review_priority": "建议复核",
        "suggestion": "重点复核糜烂范围、出血风险、HP结果和黏膜保护/抑酸治疗方向。",
    },
    {
        "id": "ulcer",
        "name": "胃/十二指肠溃疡",
        "risk_level": "中风险",
        "review_priority": "建议复核",
        "suggestion": "重点核对溃疡部位、大小、分期、是否活检和复查胃镜安排。",
    },
    {
        "id": "bleeding",
        "name": "出血/血痂/活动性出血",
        "risk_level": "高风险",
        "review_priority": "高优先级复核",
        "suggestion": "需优先排除活动性出血、贫血和急诊/住院内镜处理需求。",
    },
    {
        "id": "polyp",
        "name": "息肉/隆起病变",
        "risk_level": "中风险",
        "review_priority": "建议复核",
        "suggestion": "建议核对大小、数量、部位、形态、是否切除和病理结果。",
    },
    {
        "id": "tumor_suspected",
        "name": "疑似肿瘤/占位",
        "risk_level": "高风险",
        "review_priority": "高优先级复核",
        "suggestion": "建议尽快结合原始内镜、病理和专科意见复核，不能按普通胃炎处理。",
    },
    {
        "id": "barrett_reflux",
        "name": "Barrett食管/反流性食管炎",
        "risk_level": "中风险",
        "review_priority": "建议复核",
        "suggestion": "建议结合LA分级、病理、反流症状和随访计划综合判断。",
    },
    {
        "id": "varices",
        "name": "静脉曲张",
        "risk_level": "高风险",
        "review_priority": "高优先级复核",
        "suggestion": "建议结合肝病史、门脉高压和出血风险由消化/肝病专科复核。",
    },
    {
        "id": "low_quality",
        "name": "质量差/非内镜图/报告单截图",
        "risk_level": "无法分层",
        "review_priority": "需补充资料",
        "suggestion": "建议重新上传清晰内镜图，或改走报告OCR文字识别流程。",
    },
]

CLASS_BY_ID = {item["id"]: item for item in CLASS_SCENES}
DEFAULT_LABEL_IDS = [item["id"] for item in CLASS_SCENES]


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


def load_multiclass_readiness() -> dict[str, Any]:
    path = metrics_path()
    metrics = load_metrics_file(path)
    readiness = assess_multiclass_readiness(metrics)
    return {
        "metrics": metrics,
        "readiness": readiness,
        "metrics_path": str(path),
        "metrics_exists": path.exists(),
    }


def _model_id(data: dict[str, Any]) -> str:
    return str(data.get("multiclass_model_id") or data.get("model_id") or "").strip()


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def multiclass_checkpoint_binding_problem(metrics: dict[str, Any], checkpoint_path: Path) -> str:
    expected_hash = str(metrics.get("checkpoint_sha256", "")).strip().lower()
    if not expected_hash:
        return "多病种分类模型指标文件缺少 checkpoint_sha256，无法确认指标与模型文件是否对应。"
    try:
        actual_hash = file_sha256(checkpoint_path).lower()
    except Exception as exc:
        return f"无法读取多病种分类模型文件指纹：{exc}"
    if actual_hash != expected_hash:
        return "多病种分类模型文件与准入指标文件不匹配，已跳过图像病种分类。"
    return ""


def multiclass_checkpoint_metrics_problem(sidecar_metrics: dict[str, Any], bundle: dict[str, Any]) -> str:
    checkpoint_metrics = bundle.get("metrics")
    if not isinstance(checkpoint_metrics, dict) or not checkpoint_metrics:
        return "多病种分类模型checkpoint缺少内嵌metrics，无法确认模型与准入指标一致。"

    sidecar_model_id = _model_id(sidecar_metrics)
    checkpoint_model_id = _model_id(bundle)
    checkpoint_metric_model_id = _model_id(checkpoint_metrics)
    if not sidecar_model_id or not checkpoint_model_id or not checkpoint_metric_model_id:
        return "多病种分类模型缺少 multiclass_model_id，无法确认模型与指标属于同一训练产物。"
    if sidecar_model_id != checkpoint_model_id or sidecar_model_id != checkpoint_metric_model_id:
        return "多病种分类模型ID与准入指标文件不一致，已跳过图像病种分类。"

    if str(sidecar_metrics.get("scope_note", "")) != str(bundle.get("scope_note", "")):
        return "多病种分类模型scope_note与准入指标文件不一致，已跳过图像病种分类。"

    required_metric_keys = [
        "multiclass_model_id",
        "labels",
        "accuracy",
        "balanced_accuracy",
        "high_risk_recall_min",
        "high_risk_recall_mean",
        "low_quality_recall",
        "per_class",
        "confusion_matrix",
    ]
    for key in required_metric_keys:
        if key not in sidecar_metrics:
            return f"多病种分类模型指标文件缺少 {key}，已跳过图像病种分类。"
        if key not in checkpoint_metrics:
            return f"多病种分类模型checkpoint内嵌metrics缺少 {key}，已跳过图像病种分类。"
        if _stable_json(sidecar_metrics.get(key)) != _stable_json(checkpoint_metrics.get(key)):
            return f"多病种分类模型checkpoint内嵌metrics与准入指标文件字段 {key} 不一致，已跳过图像病种分类。"
    return ""


def choose_device() -> str:
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def confidence_level(confidence: float) -> str:
    if confidence >= 0.75:
        return "高"
    if confidence >= 0.50:
        return "中"
    return "低"


def _build_model(architecture: str, num_classes: int):
    try:
        import torch
        from torchvision import models
    except Exception as exc:
        raise RuntimeError("多病种分类需要 torch/torchvision 组件，请重新运行一键安装。") from exc

    architecture = architecture.lower()
    if architecture == "convnext_tiny":
        model = models.convnext_tiny(weights=None)
        in_features = model.classifier[2].in_features
        model.classifier[2] = torch.nn.Linear(in_features, num_classes)
    elif architecture == "efficientnet_b0":
        model = models.efficientnet_b0(weights=None)
        in_features = model.classifier[1].in_features
        model.classifier[1] = torch.nn.Linear(in_features, num_classes)
    elif architecture == "mobilenet_v3_small":
        model = models.mobilenet_v3_small(weights=None)
        in_features = model.classifier[3].in_features
        model.classifier[3] = torch.nn.Linear(in_features, num_classes)
    else:
        raise ValueError(f"暂不支持的分类模型结构：{architecture}")
    return model


@lru_cache(maxsize=1)
def load_classifier_once() -> dict[str, Any]:
    import torch

    path = model_path()
    if not path.exists():
        raise FileNotFoundError(f"未找到多病种分类模型：{path}")
    checkpoint = torch.load(path, map_location="cpu")
    if not isinstance(checkpoint, dict):
        raise ValueError("多病种分类模型格式不正确，应为包含 state_dict 的 checkpoint。")

    raw_labels = checkpoint.get("labels") or checkpoint.get("label_ids")
    if not isinstance(raw_labels, list) or not raw_labels:
        raise ValueError("多病种分类模型checkpoint缺少显式 labels。")
    labels = [str(item) for item in raw_labels]
    architecture = str(checkpoint.get("architecture", DEFAULT_ARCHITECTURE))
    state_dict = checkpoint.get("state_dict") or checkpoint.get("model_state_dict")
    if state_dict is None:
        raise ValueError("多病种分类模型缺少 state_dict。")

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
        "multiclass_model_id": _model_id(checkpoint),
        "scope_note": str(checkpoint.get("scope_note", "")),
        "pretrained": bool(checkpoint.get("pretrained", False)),
        "is_pilot_model": set(labels) != set(DEFAULT_LABEL_IDS),
    }


def _image_tensor(image_bytes: bytes):
    import torch

    image = Image.open(BytesIO(image_bytes)).convert("RGB")
    image = image.resize((IMAGE_SIZE, IMAGE_SIZE))
    arr = np.asarray(image).astype("float32") / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype="float32")
    std = np.array([0.229, 0.224, 0.225], dtype="float32")
    arr = (arr - mean) / std
    arr = np.transpose(arr, (2, 0, 1))
    return torch.from_numpy(arr).unsqueeze(0)


def unavailable_result(reason: str) -> dict[str, Any]:
    structured_advice = build_scene_advice("model_pending", confidence=0.0, source="image_model")
    return {
        "available": False,
        "reason": reason,
        "label_id": "model_pending",
        "label": "多病种分类模型待训练",
        "confidence": 0.0,
        "confidence_level": "低",
        "risk_level": "无法分层",
        "review_priority": "需补充模型",
        "suggestion": structured_advice["summary"],
        "structured_advice": structured_advice,
        "top_predictions": [],
        "notice": NOTICE,
    }


def classify_endoscopy_image(image_bytes: bytes, image_name: str = "") -> dict[str, Any]:
    """Classify an endoscopy image into one of the configured disease scenes."""
    path = model_path()
    if not path.exists():
        return unavailable_result(f"未找到多病种分类模型：{path}")
    readiness_bundle = load_multiclass_readiness()
    readiness = readiness_bundle["readiness"]
    if not readiness.get("passed"):
        result = unavailable_result(
            f"多病种分类模型未通过准入：{readiness.get('status', '未知状态')}。当前仅保留OCR、YOLO和医生复核建议。"
        )
        result["multiclass_readiness"] = readiness
        result["multiclass_metrics_path"] = readiness_bundle["metrics_path"]
        result["multiclass_metrics_exists"] = readiness_bundle["metrics_exists"]
        return result
    binding_problem = multiclass_checkpoint_binding_problem(readiness_bundle["metrics"], path)
    if binding_problem:
        result = unavailable_result(binding_problem)
        result["multiclass_readiness"] = readiness
        result["multiclass_metrics_path"] = readiness_bundle["metrics_path"]
        result["multiclass_metrics_exists"] = readiness_bundle["metrics_exists"]
        result["multiclass_expected_sha256"] = str(readiness_bundle["metrics"].get("checkpoint_sha256", ""))
        return result
    try:
        bundle = load_classifier_once()
    except Exception as exc:
        return unavailable_result(f"多病种分类模型加载失败：{exc}")

    sidecar_model_id = _model_id(readiness_bundle["metrics"])
    checkpoint_model_id = _model_id(bundle)
    if not sidecar_model_id or not checkpoint_model_id or sidecar_model_id != checkpoint_model_id:
        result = unavailable_result("多病种分类模型ID与准入指标文件不一致，已跳过图像病种分类。")
        result["multiclass_readiness"] = readiness
        result["sidecar_multiclass_model_id"] = sidecar_model_id
        result["checkpoint_multiclass_model_id"] = checkpoint_model_id
        return result
    if list(bundle["labels"]) != list(readiness.get("labels", [])):
        result = unavailable_result("多病种分类模型标签与准入指标文件不一致，已跳过图像病种分类。")
        result["multiclass_readiness"] = readiness
        result["checkpoint_labels"] = list(bundle["labels"])
        return result
    metrics_problem = multiclass_checkpoint_metrics_problem(readiness_bundle["metrics"], bundle)
    if metrics_problem:
        result = unavailable_result(metrics_problem)
        result["multiclass_readiness"] = readiness
        result["sidecar_multiclass_model_id"] = sidecar_model_id
        result["checkpoint_multiclass_model_id"] = checkpoint_model_id
        return result

    try:
        tensor = _image_tensor(image_bytes).to(bundle["device"])
    except Exception as exc:
        return unavailable_result(f"图片无法解析：{exc}")

    try:
        import torch

        with torch.no_grad():
            logits = bundle["model"](tensor)
            probabilities = torch.softmax(logits, dim=1)[0].detach().cpu().numpy()
    except Exception as exc:
        return unavailable_result(f"多病种分类推理失败：{exc}")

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
    top = ranked[0] if ranked else {"label_id": "unknown", "label": "未识别", "confidence": 0.0}
    meta = CLASS_BY_ID.get(top["label_id"], {})
    confidence = float(top["confidence"])
    structured_advice = build_scene_advice(
        top["label_id"],
        confidence=confidence,
        source="image_model",
        extra_evidence=[
            f"图像多病种分类Top结果：{top['label']}，可信度 {confidence * 100:.1f}%。"
        ],
    )
    return {
        "available": True,
        "image": image_name,
        "label_id": top["label_id"],
        "label": top["label"],
        "confidence": confidence,
        "confidence_level": structured_advice["confidence_level"],
        "risk_level": structured_advice.get("risk_level", meta.get("risk_level", "常规复核")),
        "review_priority": structured_advice.get("review_priority", meta.get("review_priority", "常规复核")),
        "suggestion": structured_advice.get("summary", meta.get("suggestion", "建议结合医生意见复核。")),
        "structured_advice": structured_advice,
        "top_predictions": ranked[:5],
        "architecture": bundle["architecture"],
        "device": bundle["device"],
        "model_path": bundle["path"],
        "metrics": bundle.get("metrics", {}),
        "multiclass_readiness": readiness,
        "multiclass_metrics_path": readiness_bundle["metrics_path"],
        "multiclass_metrics_exists": readiness_bundle["metrics_exists"],
        "scope_note": bundle.get("scope_note", ""),
        "pretrained": bundle.get("pretrained", False),
        "is_pilot_model": bundle.get("is_pilot_model", False),
        "trained_labels": labels,
        "notice": NOTICE,
    }
