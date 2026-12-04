"""Check whether the packaged YOLO lesion model can run end-to-end."""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
import sys
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_IMAGE = ROOT / "demo_data" / "reference_images" / "image-1.png"
DEFAULT_OUTPUT = ROOT / "outputs" / "yolo_model_check"


def _exists(path_value: Any) -> bool:
    if not path_value:
        return False
    try:
        return Path(str(path_value)).exists()
    except Exception:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="检查 YOLO 内镜息肉检测模型是否已正确接入")
    parser.add_argument("--image", default=str(DEFAULT_IMAGE), help="用于测试推理的内镜图片")
    parser.add_argument("--mode", default="默认模式", choices=["敏感模式", "默认模式", "保守模式"])
    parser.add_argument("--out", default=str(DEFAULT_OUTPUT), help="检查结果输出目录")
    args = parser.parse_args()

    out_dir = Path(args.out) / datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)

    from src.yolo_detector import detector_readiness, detect_endoscopy_lesions, model_path

    readiness = detector_readiness()
    image_path = Path(args.image)
    payload: dict[str, Any] = {
        "passed": False,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "model_path": str(model_path()),
        "image": str(image_path),
        "mode": args.mode,
        "readiness": readiness,
        "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
    }

    if not image_path.exists():
        payload["reason"] = f"测试图片不存在：{image_path}"
    elif not readiness.get("available"):
        payload["reason"] = str(readiness.get("reason") or "YOLO模型未就绪")
    else:
        result = detect_endoscopy_lesions(image_path.read_bytes(), image_path.name, args.mode)
        payload["result"] = result
        artifacts_ok = all(_exists(result.get(key)) for key in ("result_image", "json", "report"))
        payload["passed"] = bool(result.get("available")) and artifacts_ok
        payload["reason"] = "通过" if payload["passed"] else "推理完成但输出文件不完整或模型不可用"

    summary_path = out_dir / "yolo_model_check.json"
    summary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"passed": payload["passed"], "output": str(summary_path), "reason": payload["reason"]}, ensure_ascii=False, indent=2))
    return 0 if payload["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
