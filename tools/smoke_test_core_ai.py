"""Run a real end-to-end smoke test for the AI core.

This script is intentionally stricter than the unit tests. It should fail when
YOLO/PyTorch/PaddleOCR/PDF dependencies or the YOLO model are missing, because
that means the delivered Windows package cannot prove the core AI workflow.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DEFAULT_IMAGE = ROOT / "demo_data" / "reference_images" / "image-1.png"
SAMPLE_REPORT_TEXT = """
姓名：测试患者 年龄：56岁
检查项目：电子胃镜
检查所见：胃窦散在糜烂，黏膜充血，未见明显活动性出血。
诊断意见：糜烂性胃炎。
建议：消化科门诊复核，结合幽门螺杆菌检测。
"""


def _write_failure(out_dir: Path, payload: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "smoke_failure.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="真实验收 YOLO + OCR规则建议核心链路")
    parser.add_argument("--image", default=str(DEFAULT_IMAGE), help="用于YOLO真实推理的内镜图片")
    parser.add_argument("--out", default=str(ROOT / "outputs" / "acceptance_smoke"), help="验收输出目录")
    parser.add_argument("--mode", default="默认模式", choices=["敏感模式", "默认模式", "保守模式"])
    args = parser.parse_args()

    out_dir = Path(args.out) / datetime.now().strftime("%Y%m%d_%H%M%S")
    from src.preflight import summarize_runtime_components

    runtime = summarize_runtime_components(ROOT)
    if not runtime["ok"]:
        payload = {
            "passed": False,
            "reason": "核心AI组件未就绪，不能证明真实YOLO/OCR/PDF能力。",
            "missing_core": runtime["missing_core"],
            "summary": runtime["summary"],
        }
        _write_failure(out_dir, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1

    image_path = Path(args.image)
    if not image_path.exists():
        payload = {"passed": False, "reason": f"验收图片不存在：{image_path}"}
        _write_failure(out_dir, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1

    from src.ocr_report import analyze_report_text
    from src.multiclass_detector import classify_endoscopy_image
    from src.yolo_detector import detect_endoscopy_lesions

    image_bytes = image_path.read_bytes()
    yolo_result = detect_endoscopy_lesions(image_bytes, image_path.name, args.mode)
    multiclass_result = classify_endoscopy_image(image_bytes, image_path.name)
    text_result = analyze_report_text(SAMPLE_REPORT_TEXT)
    passed = (
        bool(yolo_result.get("available"))
        and text_result.get("scene", {}).get("id") == "erosive_gastritis"
        and bool(multiclass_result.get("available", True))
    )
    payload = {
        "passed": passed,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "image": str(image_path),
        "mode": args.mode,
        "yolo": yolo_result,
        "multiclass": multiclass_result,
        "report_text_scene": text_result.get("scene", {}),
        "report_text_risk_level": text_result.get("risk_level"),
        "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "smoke_summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "smoke_report.md").write_text(
        "\n".join(
            [
                "# 核心AI真实验收报告",
                "",
                f"- 验收结论：{'通过' if passed else '不通过'}",
                f"- YOLO可用：{bool(yolo_result.get('available'))}",
                f"- YOLO疑似区域数：{len(yolo_result.get('findings', []))}",
                f"- YOLO输出图：{yolo_result.get('result_image', '')}",
                f"- 多病种分类可用：{bool(multiclass_result.get('available'))}",
                f"- 多病种分类结果：{multiclass_result.get('label', '')} ({float(multiclass_result.get('confidence', 0.0)) * 100:.1f}%)",
                f"- 多病种模型范围：{'试验版' if multiclass_result.get('is_pilot_model') else '完整标签体系'}",
                f"- 报告文字场景：{text_result.get('scene', {}).get('name', '')}",
                f"- 报告文字风险：{text_result.get('risk_level', '')}",
                "",
                "AI结果仅供医生复核参考，不作为独立诊断结论。",
            ]
        ),
        encoding="utf-8",
    )
    print(json.dumps({"passed": passed, "output": str(out_dir)}, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
