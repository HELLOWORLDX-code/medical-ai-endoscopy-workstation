"""YOLO-based endoscopy lesion detection helpers.

This module is optional at runtime: if the model file or Ultralytics is not
available, callers receive a structured fallback instead of a UI-breaking
exception.
"""

from __future__ import annotations

from functools import lru_cache
from io import BytesIO
import os
import json
from pathlib import Path
from datetime import datetime
from typing import Any

from PIL import Image, ImageDraw, ImageFont


NOTICE = "AI结果仅供医生复核参考，不作为独立诊断结论。"
DEFAULT_MODEL_RELATIVE = Path("models") / "endoscopy_lesion.pt"
DETECT_MODES: dict[str, dict[str, float]] = {
    "敏感模式": {"conf": 0.25, "iou": 0.7, "imgsz": 640},
    "默认模式": {"conf": 0.35, "iou": 0.7, "imgsz": 640},
    "保守模式": {"conf": 0.45, "iou": 0.7, "imgsz": 640},
}


def app_root() -> Path:
    return Path(__file__).resolve().parents[1]


def model_path() -> Path:
    return app_root() / DEFAULT_MODEL_RELATIVE


def output_root() -> Path:
    return app_root() / "outputs" / "yolo_detections"


def ultralytics_config_dir() -> Path:
    path = app_root() / "runtime" / "ultralytics"
    path.mkdir(parents=True, exist_ok=True)
    return path


def risk_level(confidence: float) -> str:
    if confidence < 0.40:
        return "低可信疑似"
    if confidence < 0.70:
        return "中可信疑似"
    return "高可信疑似"


def choose_device() -> str:
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


@lru_cache(maxsize=1)
def load_model_once() -> Any:
    path = model_path()
    if not path.exists():
        raise FileNotFoundError(f"未找到YOLO模型文件：{path}")
    os.environ.setdefault("YOLO_CONFIG_DIR", str(ultralytics_config_dir()))
    os.environ.setdefault("ULTRALYTICS_SKIP_REQUIREMENTS_CHECKS", "1")
    from ultralytics import YOLO

    return YOLO(str(path))


@lru_cache(maxsize=1)
def detector_readiness() -> dict[str, Any]:
    """Return cached detector readiness without running prediction."""
    path = model_path()
    if not path.exists():
        return {
            "available": False,
            "reason": f"未找到模型文件：{path}",
            "model_path": str(path),
            "device": "cpu",
        }
    try:
        load_model_once()
    except Exception as exc:
        return {
            "available": False,
            "reason": f"YOLO模型加载失败：{exc}",
            "model_path": str(path),
            "device": "cpu",
        }
    return {
        "available": True,
        "reason": "",
        "model_path": str(path),
        "device": choose_device(),
    }


def _font(size: int) -> ImageFont.ImageFont:
    candidates = [
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("C:/Windows/Fonts/simsun.ttc"),
    ]
    for path in candidates:
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size)
            except Exception:
                pass
    return ImageFont.load_default()


def _draw_findings(image: Image.Image, findings: list[dict[str, Any]]) -> Image.Image:
    canvas = image.convert("RGB").copy()
    draw = ImageDraw.Draw(canvas)
    label_font = _font(max(16, min(canvas.size) // 34))
    line_width = max(3, min(canvas.size) // 180)
    colors = {
        "低可信疑似": "#f59e0b",
        "中可信疑似": "#ef4444",
        "高可信疑似": "#dc2626",
    }
    for item in findings:
        x1, y1, x2, y2 = [int(v) for v in item["box"]]
        color = colors.get(item["risk_level"], "#ef4444")
        draw.rectangle((x1, y1, x2, y2), outline=color, width=line_width)
        text = f"疑似息肉 {item['confidence'] * 100:.1f}% {item['risk_level']}"
        bbox = draw.textbbox((x1, y1), text, font=label_font)
        label_h = bbox[3] - bbox[1] + 8
        label_w = bbox[2] - bbox[0] + 10
        label_top = max(0, y1 - label_h)
        draw.rectangle((x1, label_top, x1 + label_w, label_top + label_h), fill=color)
        draw.text((x1 + 5, label_top + 3), text, fill="white", font=label_font)
    return canvas


def _write_report(payload: dict[str, Any]) -> str:
    findings = payload.get("findings", [])
    lines = [
        "新疆消化内镜AI工作站 - 内镜图像学习与分析YOLO检测报告",
        f"图片：{payload.get('image')}",
        f"检测模式：{payload.get('mode')}",
        f"设备：{payload.get('device')}",
        "",
        NOTICE,
        "",
    ]
    if not findings:
        lines.append("结论：未发现明显疑似息肉区域，建议结合医生复核。")
    else:
        lines.append(f"结论：发现 {len(findings)} 个疑似息肉区域。")
        for idx, item in enumerate(findings, 1):
            box = ", ".join(str(v) for v in item["box"])
            lines.append(
                f"{idx}. {item['label']} | 可信度 {item['confidence'] * 100:.1f}% | "
                f"{item['risk_level']} | box=[{box}]"
            )
    lines.extend(
        [
            "",
            "建议：",
            "1. AI框选区域用于医生快速复核，不作为独立诊断结论。",
            "2. 高可信疑似区域建议结合原始内镜、病理、检查报告和医生意见确认。",
            "3. 未检出时仍不能排除微小、遮挡、模糊或低质量图片中的病变。",
        ]
    )
    return "\n".join(lines)


def unavailable_result(reason: str) -> dict[str, Any]:
    return {
        "available": False,
        "reason": reason,
        "image": "",
        "mode": "默认模式",
        "device": "cpu",
        "parameters": DETECT_MODES["默认模式"],
        "findings": [],
        "message": "YOLO息肉检测暂不可用，已保留规则分析和人工复核建议。",
        "notice": NOTICE,
    }


def detect_endoscopy_lesions(
    image_bytes: bytes,
    image_name: str,
    mode_name: str = "默认模式",
) -> dict[str, Any]:
    """Run YOLO lesion detection and persist image/JSON/text outputs."""
    if mode_name not in DETECT_MODES:
        mode_name = "默认模式"
    params = DETECT_MODES[mode_name]
    readiness = detector_readiness()
    if not readiness["available"]:
        return unavailable_result(str(readiness["reason"]))
    try:
        model = load_model_once()
    except Exception as exc:
        return unavailable_result(f"YOLO模型加载失败：{exc}")

    try:
        image = Image.open(BytesIO(image_bytes)).convert("RGB")
    except Exception as exc:
        return unavailable_result(f"图片无法解析：{exc}")

    device = choose_device()
    try:
        results = model.predict(
            source=image,
            imgsz=int(params["imgsz"]),
            conf=float(params["conf"]),
            iou=float(params["iou"]),
            device=device,
            verbose=False,
        )
    except Exception as exc:
        return unavailable_result(f"YOLO检测失败：{exc}")

    findings: list[dict[str, Any]] = []
    if results:
        result = results[0]
        boxes = getattr(result, "boxes", None)
        if boxes is not None:
            xyxy = boxes.xyxy.cpu().tolist() if hasattr(boxes.xyxy, "cpu") else boxes.xyxy.tolist()
            confs = boxes.conf.cpu().tolist() if hasattr(boxes.conf, "cpu") else boxes.conf.tolist()
            for box, conf in zip(xyxy, confs):
                confidence = float(conf)
                findings.append(
                    {
                        "label": "疑似息肉",
                        "confidence": round(confidence, 4),
                        "box": [round(float(v), 2) for v in box],
                        "risk_level": risk_level(confidence),
                        "notice": NOTICE,
                    }
                )

    annotated = _draw_findings(image, findings)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    stem = Path(image_name).stem or "endoscopy_image"
    case_dir = output_root() / f"{stem}_{timestamp}"
    case_dir.mkdir(parents=True, exist_ok=True)
    result_image_path = case_dir / f"{stem}_yolo_detected.jpg"
    json_path = case_dir / f"{stem}_yolo_result.json"
    report_path = case_dir / f"{stem}_yolo_report.txt"
    annotated.save(result_image_path, quality=95)

    payload: dict[str, Any] = {
        "available": True,
        "image": image_name,
        "mode": mode_name,
        "device": device,
        "parameters": params,
        "findings": findings,
        "result_image": str(result_image_path),
        "json": str(json_path),
        "report": str(report_path),
        "notice": NOTICE,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    if not findings:
        payload["message"] = "未发现明显疑似息肉区域，建议结合医生复核。"

    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.write_text(_write_report(payload), encoding="utf-8")
    return payload
