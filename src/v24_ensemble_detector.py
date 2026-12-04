"""V24 three-model ensemble adapter for the Streamlit workstation.

The original V24 runtime script remains bundled under ``scripts/`` for command
line use.  This module wraps the same fusion functions for the GUI and keeps
the three YOLO models loaded once per Streamlit process.
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from io import BytesIO
import csv
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

from PIL import Image


NOTICE = "AI结果仅供医生复核参考，不作为独立诊断结论。"
DEFAULT_IMGSZ = 768

MODEL_FILES = {
    "主模型：基础息肉/残渣检测": Path("models") / "endoscopy_multiclass_current_best.pt",
    "息肉专用副模型：提高息肉复核可靠性": Path("models") / "endoscopy_polyp_specialist_v23.pt",
    "残渣/遮挡副模型：辅助清洁度判断": Path("models") / "endoscopy_multiclass_v15_recovered_candidate.pt",
}

STATUS_LABELS = {
    "HIGH_PRIORITY_POLYP": {
        "label": "高优先级疑似息肉",
        "risk": "高优先级复核",
        "summary": "三模型融合提示需要医生优先查看的疑似息肉区域。",
    },
    "MEDIUM_PRIORITY_POLYP": {
        "label": "中优先级疑似息肉",
        "risk": "建议复核",
        "summary": "模型提示存在疑似息肉区域，建议医生结合原始内镜复核。",
    },
    "POLYP_REVIEW": {
        "label": "低可信息肉复核",
        "risk": "快速复核",
        "summary": "存在低可信或单模型疑似息肉提示，主要用于减少漏检。",
    },
    "LIKELY_FALSE_POSITIVE": {
        "label": "疑似假阳性/干扰区域",
        "risk": "低优先级复核",
        "summary": "疑似区域更像反光、残渣、皱襞或边缘干扰，不作为明确息肉结论。",
    },
    "RESIDUE_HIGH": {
        "label": "残渣/泡沫/遮挡明显",
        "risk": "清洁度重点复核",
        "summary": "模型提示清洁度或遮挡可能影响病灶观察。",
    },
    "CLEANLINESS_REVIEW": {
        "label": "清洁度复核",
        "risk": "清洁度复核",
        "summary": "存在低可信残渣、泡沫或遮挡提示，建议医生快速确认图像质量。",
    },
    "NO_CLEAR_FINDING": {
        "label": "未发现明确息肉/残渣提示",
        "risk": "常规复核",
        "summary": "当前单张图片未发现明确疑似息肉或明显残渣遮挡。",
    },
}

FINDING_LABELS = {
    "polyp": "疑似息肉",
    "residue": "残渣/泡沫/遮挡",
}

LEVEL_LABELS = {
    "high": "高可信",
    "medium": "中可信",
    "review_only": "专科模型补充复核",
    "low_review": "低可信复核",
    "likely_false_positive": "疑似假阳性",
}


def app_root() -> Path:
    return Path(__file__).resolve().parents[1]


def script_path() -> Path:
    return app_root() / "scripts" / "endoscopy_v24_ensemble_runtime.py"


def input_root() -> Path:
    path = app_root() / "input_images" / "v24_ensemble"
    path.mkdir(parents=True, exist_ok=True)
    return path


def output_root() -> Path:
    path = app_root() / "outputs" / "v24_ensemble_runtime"
    path.mkdir(parents=True, exist_ok=True)
    return path


def v25_report_package_path() -> Path:
    return app_root() / "review_reports" / "v25_doctor_review_package"


def model_paths() -> dict[str, Path]:
    return {name: app_root() / rel for name, rel in MODEL_FILES.items()}


def missing_model_paths() -> list[Path]:
    return [path for path in model_paths().values() if not path.exists()]


def _safe_stem(name: str) -> str:
    stem = Path(name).stem or "内镜图片"
    stem = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", stem, flags=re.UNICODE).strip("._")
    return stem[:80] or "内镜图片"


def _runtime_module():
    root = app_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from scripts import endoscopy_v24_ensemble_runtime as runtime

    runtime.BASE = root
    runtime.MODEL_CURRENT = root / MODEL_FILES["主模型：基础息肉/残渣检测"]
    runtime.MODEL_POLYP_SPECIALIST = root / MODEL_FILES["息肉专用副模型：提高息肉复核可靠性"]
    runtime.MODEL_RESIDUE_SPECIALIST = root / MODEL_FILES["残渣/遮挡副模型：辅助清洁度判断"]
    runtime.OUT_ROOT = output_root()
    os.environ.setdefault("YOLO_CONFIG_DIR", str(app_root() / "runtime" / "ultralytics"))
    os.environ.setdefault("ULTRALYTICS_SKIP_REQUIREMENTS_CHECKS", "1")
    (app_root() / "runtime" / "ultralytics").mkdir(parents=True, exist_ok=True)
    return runtime


def choose_device_for_display(force_cpu: bool = False) -> str:
    if force_cpu:
        return "cpu"
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def _device_for_ultralytics(force_cpu: bool = False) -> str | int:
    if force_cpu:
        return "cpu"
    try:
        import torch

        return 0 if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


@lru_cache(maxsize=2)
def _load_models_once(force_cpu: bool = False) -> dict[str, Any]:
    runtime = _runtime_module()
    missing = missing_model_paths()
    if missing:
        raise FileNotFoundError("缺少V24模型文件：" + "；".join(str(path) for path in missing))
    return {
        "runtime": runtime,
        "current": runtime.load_model(runtime.MODEL_CURRENT, required=True),
        "polyp_specialist": runtime.load_model(runtime.MODEL_POLYP_SPECIALIST, required=True),
        "residue_specialist": runtime.load_model(runtime.MODEL_RESIDUE_SPECIALIST, required=True),
        "device": _device_for_ultralytics(force_cpu),
        "device_label": choose_device_for_display(force_cpu),
    }


@lru_cache(maxsize=1)
def detector_readiness() -> dict[str, Any]:
    paths = model_paths()
    missing = [str(path) for path in paths.values() if not path.exists()]
    script_exists = script_path().exists()
    if missing or not script_exists:
        return {
            "available": False,
            "reason": "；".join((["缺少V24推理脚本"] if not script_exists else []) + [f"缺少模型：{p}" for p in missing]),
            "models": {name: str(path) for name, path in paths.items()},
            "script": str(script_path()),
            "device": "cpu",
        }
    try:
        import cv2  # noqa: F401
        import torch  # noqa: F401
        from ultralytics import YOLO  # noqa: F401
    except Exception as exc:
        return {
            "available": False,
            "reason": f"V24依赖暂不可用：{exc}",
            "models": {name: str(path) for name, path in paths.items()},
            "script": str(script_path()),
            "device": "cpu",
        }
    return {
        "available": True,
        "reason": "",
        "models": {name: str(path) for name, path in paths.items()},
        "script": str(script_path()),
        "device": choose_device_for_display(),
    }


def unavailable_result(reason: str, image_name: str = "") -> dict[str, Any]:
    return {
        "available": False,
        "engine": "V24三模型融合",
        "reason": reason,
        "image": image_name,
        "mode": "V24三模型融合",
        "device": "cpu",
        "status": "UNAVAILABLE",
        "status_label": "V24融合检测暂不可用",
        "analysis_level": "需检查环境",
        "findings": [],
        "advice": ["请确认三份模型文件、V24推理脚本和依赖组件已随软件安装。", NOTICE],
        "message": "V24三模型融合检测暂不可用，已保留OCR/规则/医生复核流程。",
        "notice": NOTICE,
    }


def _status_info(status: str) -> dict[str, str]:
    return STATUS_LABELS.get(status, STATUS_LABELS["NO_CLEAR_FINDING"])


def _pixel_box(runtime: Any, item: dict[str, Any], image_shape: tuple[int, int, int] | tuple[int, int]) -> list[int]:
    h, w = image_shape[:2]
    try:
        return [int(v) for v in runtime.box_to_pixel(item["box"], w, h)]
    except Exception:
        return []


def _finding_from_item(runtime: Any, item: dict[str, Any], image_shape: tuple[int, int, int] | tuple[int, int]) -> dict[str, Any]:
    class_name = str(item.get("class_name", ""))
    level = str(item.get("confidence_level", ""))
    confidence = round(float(item.get("final_conf", 0.0)), 4)
    return {
        "label": FINDING_LABELS.get(class_name, class_name or "疑似区域"),
        "class_name": class_name,
        "confidence": confidence,
        "risk_level": LEVEL_LABELS.get(level, level or "待复核"),
        "confidence_level": level,
        "box": _pixel_box(runtime, item, image_shape),
        "normalized_box": item.get("box", {}),
        "evidence_models": item.get("evidence_models", []),
        "reason": item.get("reason", ""),
        "fp_penalty": item.get("fp_penalty"),
        "fp_filter_reasons": item.get("fp_filter_reasons", []),
        "notice": NOTICE,
    }


def _write_text_report(payload: dict[str, Any]) -> str:
    lines = [
        "# 新疆消化内镜AI工作站 - V24三模型融合检测报告",
        "",
        f"- 图片：{payload.get('image', '')}",
        f"- 分析引擎：{payload.get('engine', 'V24三模型融合')}",
        f"- 分析等级：{payload.get('status_label', '')}",
        f"- 复核优先级：{payload.get('analysis_level', '')}",
        f"- 运行设备：{payload.get('device', 'cpu')}",
        f"- 生成时间：{payload.get('created_at', '')}",
        "",
        f"> {NOTICE}",
        "",
        "## 医生复核建议",
    ]
    for item in payload.get("advice", []):
        lines.append(f"- {item}")
    lines.extend(["", "## 融合检测结果"])
    findings = payload.get("findings", [])
    if not findings:
        lines.append("- 未发现明显疑似息肉或残渣/遮挡区域，建议结合完整内镜过程和医生复核。")
    else:
        for idx, item in enumerate(findings, 1):
            models = "、".join(str(x) for x in item.get("evidence_models", [])) or "未记录"
            lines.append(
                f"- {idx}. {item.get('label', '疑似区域')} | "
                f"{float(item.get('confidence', 0.0)) * 100:.1f}% | "
                f"{item.get('risk_level', '待复核')} | 模型依据：{models} | "
                f"位置：{item.get('box', [])}"
            )
            if item.get("reason"):
                lines.append(f"  依据：{item['reason']}")
            if item.get("fp_filter_reasons"):
                lines.append("  干扰过滤提示：" + "、".join(str(x) for x in item["fp_filter_reasons"]))
    lines.extend(
        [
            "",
            "## 输出文件",
            f"- 标注图：{payload.get('result_image', '')}",
            f"- JSON：{payload.get('json', '')}",
            f"- CSV：{payload.get('csv', '')}",
            f"- HTML：{payload.get('html', '')}",
            "",
            "## 免责声明",
            NOTICE,
        ]
    )
    return "\n".join(lines)


def detect_v24_ensemble(
    image_bytes: bytes,
    image_name: str,
    *,
    imgsz: int = DEFAULT_IMGSZ,
    force_cpu: bool = False,
) -> dict[str, Any]:
    """Run V24 current+polyp-specialist+residue-specialist inference."""
    readiness = detector_readiness()
    if not readiness["available"]:
        return unavailable_result(str(readiness.get("reason", "V24检测组件不可用")), image_name)

    try:
        Image.open(BytesIO(image_bytes)).convert("RGB")
    except Exception as exc:
        return unavailable_result(f"图片无法解析：{exc}", image_name)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:21]
    stem = _safe_stem(image_name)
    suffix = Path(image_name).suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".bmp", ".webp"}:
        suffix = ".jpg"
    input_path = input_root() / f"{stem}_{timestamp}{suffix}"
    input_path.write_bytes(image_bytes)

    try:
        bundle = _load_models_once(force_cpu)
        runtime = bundle["runtime"]
        import cv2

        img = cv2.imread(str(input_path))
        if img is None:
            return unavailable_result("OpenCV无法读取该图片，请另存为JPG/PNG后重试。", image_name)

        pred_current = runtime.predict_one(bundle["current"], "current_best", input_path, bundle["device"], imgsz)
        pred_v23 = runtime.predict_one(
            bundle["polyp_specialist"],
            "polyp_specialist_v23",
            input_path,
            bundle["device"],
            imgsz,
        )
        pred_v15 = runtime.predict_one(
            bundle["residue_specialist"],
            "v15_residue_specialist",
            input_path,
            bundle["device"],
            imgsz,
        )
        fused = runtime.fuse_results(img, pred_current, pred_v23, pred_v15)
        status = runtime.case_status(fused)
        advice = runtime.build_advice(status, fused)
        status_info = _status_info(status)

        run_dir = output_root() / f"run_{timestamp}_{stem}"
        ann_dir = run_dir / "annotated"
        json_dir = run_dir / "json"
        reports_dir = run_dir / "reports"
        ann_dir.mkdir(parents=True, exist_ok=True)
        json_dir.mkdir(parents=True, exist_ok=True)
        reports_dir.mkdir(parents=True, exist_ok=True)
        out_img = ann_dir / f"{stem}_V24_{status}.jpg"
        out_json = json_dir / f"{stem}_V24_result.json"
        out_report = reports_dir / f"{stem}_V24_report.md"
        csv_path = run_dir / "summary_v24.csv"

        draw_ok = runtime.draw_results(input_path, fused, status, out_img)
        findings = [_finding_from_item(runtime, item, img.shape) for item in fused]
        max_conf = max([float(item.get("confidence", 0.0)) for item in findings], default=0.0)
        row = {
            "index": 1,
            "image": str(input_path),
            "status": status,
            "max_conf": round(max_conf, 4),
            "fused_count": len(fused),
            "advice": "；".join(str(item) for item in advice),
            "annotated_image": str(out_img),
            "json": str(out_json),
            "draw_ok": draw_ok,
        }
        with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["index", "image", "status", "max_conf", "fused_count", "advice", "annotated_image", "json", "draw_ok"],
            )
            writer.writeheader()
            writer.writerow(row)
        html_path = runtime.write_html(run_dir, [row])

        payload: dict[str, Any] = {
            "available": True,
            "engine": "V24三模型融合",
            "image": image_name,
            "input_image": str(input_path),
            "mode": "V24三模型融合",
            "device": bundle["device_label"],
            "imgsz": int(imgsz),
            "status": status,
            "status_label": status_info["label"],
            "analysis_level": status_info["risk"],
            "summary": status_info["summary"],
            "models": readiness["models"],
            "raw_predictions": {
                "current_best": pred_current,
                "polyp_specialist_v23": pred_v23,
                "v15_residue_specialist": pred_v15,
            },
            "fused_results": fused,
            "findings": findings,
            "advice": advice,
            "result_image": str(out_img) if draw_ok else "",
            "annotated_image": str(out_img) if draw_ok else "",
            "json": str(out_json),
            "csv": str(csv_path),
            "html": str(html_path),
            "report": str(out_report),
            "run_dir": str(run_dir),
            "notice": NOTICE,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        if not findings:
            payload["message"] = "未发现明显疑似息肉或残渣/遮挡区域，建议结合医生复核。"
        report_text = _write_text_report(payload)
        payload["report_text"] = report_text
        out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        out_report.write_text(report_text, encoding="utf-8")
        return payload
    except Exception as exc:
        return unavailable_result(f"V24三模型融合检测失败：{exc}", image_name)
