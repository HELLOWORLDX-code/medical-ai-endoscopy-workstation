from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
import os
from pathlib import Path
import re
import sys
import traceback
from typing import Any


DISCLAIMER = "AI结果仅供医生复核参考，不作为独立诊断结论。"
INTERNAL_VALIDATION_NOTICE = "当前结果为内部验证，不代表临床注册验证。"
VALID_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
MAX_LOG_BYTES = 5 * 1024 * 1024

_FORBIDDEN_REPLACEMENTS = {
    "确诊息肉": "疑似息肉复核提示",
    "确诊癌症": "疑似高风险线索",
    "确诊肿瘤": "疑似高风险线索",
    "自动诊断": "AI辅助复核",
    "替代医生": "供医生复核参考",
}

_TASK_DATA_ROOT: ContextVar[Path | None] = ContextVar("endoscopy_task_data_root", default=None)


def app_root() -> Path:
    # The Tauri onedir backend supplies this explicit preserved-business root.
    # Existing PyQt and script launches do not set it and retain their legacy
    # source/frozen resolution below.
    override = os.environ.get("ENDOSCOPY_AI_APP_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def persistent_data_root() -> Path:
    override = os.environ.get("ENDOSCOPY_AI_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return base / "新疆消化内镜AI工作站"
    return app_root()


def data_root() -> Path:
    """Return a task-local workspace when the backend explicitly scopes one."""

    task_root = _TASK_DATA_ROOT.get()
    return task_root if task_root is not None else persistent_data_root()


@contextmanager
def scoped_data_root(path: str | Path):
    """Isolate legacy file writes for one background task without global env changes."""

    root = Path(path).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    token = _TASK_DATA_ROOT.set(root)
    try:
        yield root
    finally:
        _TASK_DATA_ROOT.reset(token)


def redact_local_paths(value: object) -> str:
    """Keep local diagnostic logs useful without retaining file-system paths."""

    text = str(value or "")
    text = re.sub(r"(?i)(?:[a-z]:[\\/]|\\\\)[^\r\n\"']+", "<local-path>", text)
    return text


def log_path() -> Path:
    path = data_root() / "logs" / "app.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _rotate_log_if_needed(path: Path, max_bytes: int = MAX_LOG_BYTES) -> None:
    if not path.exists() or path.stat().st_size < max_bytes:
        return
    archive = path.with_suffix(path.suffix + ".1")
    archive.unlink(missing_ok=True)
    path.replace(archive)


def log_message(message: str) -> None:
    path = log_path()
    _rotate_log_if_needed(path)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(f"[{datetime.now().isoformat(timespec='seconds')}] {redact_local_paths(message)}\n")


def log_exception(exc: BaseException, context: str = "") -> None:
    path = log_path()
    _rotate_log_if_needed(path)
    with path.open("a", encoding="utf-8") as stream:
        stream.write("\n===== ERROR =====\n")
        stream.write(f"time={datetime.now().isoformat(timespec='seconds')}\n")
        if context:
            stream.write(f"context={redact_local_paths(context)}\n")
        stream.write(redact_local_paths("".join(traceback.format_exception(type(exc), exc, exc.__traceback__))))
        stream.write("\n")


def sanitize_medical_text(text: str) -> str:
    value = str(text or "")
    for source, replacement in _FORBIDDEN_REPLACEMENTS.items():
        value = value.replace(source, replacement)
    return value


def ensure_disclaimer(text: str) -> str:
    value = sanitize_medical_text(text).strip()
    if DISCLAIMER not in value:
        value = f"{value}\n\n{DISCLAIMER}".strip()
    return value


def validate_image_path(path: str | Path) -> tuple[bool, str]:
    image = Path(path)
    if not image.exists():
        return False, f"图片不存在：{image}"
    if not image.is_file():
        return False, f"所选路径不是图片文件：{image}"
    if image.suffix.lower() not in VALID_IMAGE_EXTS:
        return False, "仅支持 JPG、PNG、BMP、WEBP、TIFF 等常见图片格式。"
    try:
        from PIL import Image

        with Image.open(image) as opened:
            opened.verify()
    except Exception as exc:
        return False, f"图片无法读取，建议重新导出清晰 JPG/PNG：{exc}"
    return True, ""


def assess_image_quality(path: str | Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "is_usable": True,
        "level": "sufficient",
        "method": "基础启发式质量门控（非训练质量模型）",
        "issues": [],
        "severe_issues": [],
        "blur_score": None,
        "brightness": None,
        "mean_saturation": None,
        "white_ratio": None,
        "paper_like_ratio": None,
        "document_component_density": None,
        "document_line_ratio": None,
        "input_kind": "unknown",
        "width": None,
        "height": None,
    }
    try:
        import cv2

        image = cv2.imread(str(path))
        if image is None:
            result["is_usable"] = False
            result["level"] = "insufficient"
            result["issues"].append("图片无法读取")
            result["severe_issues"].append("图片无法读取")
            return result
        height, width = image.shape[:2]
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        brightness = float(gray.mean())
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        mean_saturation = float(hsv[:, :, 1].mean())
        white_ratio = float(((gray > 235) & (hsv[:, :, 1] < 30)).mean())
        paper_like_ratio = float(((gray > 190) & (hsv[:, :, 1] < 60)).mean())

        # Reports photographed under colored light can have little pure white area.
        # Detect the page layout itself: portrait sheet, dense small text-like
        # components and long table/baseline strokes. This runs on a reduced copy.
        scale = min(1.0, 1000.0 / max(height, width))
        layout_gray = (
            cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            if scale < 1.0
            else gray
        )
        layout_height, layout_width = layout_gray.shape
        ink = cv2.adaptiveThreshold(
            layout_gray,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY_INV,
            31,
            15,
        )
        _, _, component_stats, _ = cv2.connectedComponentsWithStats(ink, 8)
        text_like_components = sum(
            1
            for _, _, component_width, component_height, area in component_stats[1:]
            if 3 <= area <= 180
            and 1 <= component_width <= 35
            and 2 <= component_height <= 35
            and component_width / max(component_height, 1) <= 8
        )
        layout_megapixels = max(layout_height * layout_width / 1_000_000.0, 0.01)
        component_density = text_like_components / layout_megapixels
        horizontal = cv2.morphologyEx(
            ink,
            cv2.MORPH_OPEN,
            cv2.getStructuringElement(
                cv2.MORPH_RECT, (max(15, layout_width // 18), 1)
            ),
        )
        vertical = cv2.morphologyEx(
            ink,
            cv2.MORPH_OPEN,
            cv2.getStructuringElement(
                cv2.MORPH_RECT, (1, max(15, layout_height // 18))
            ),
        )
        document_line_ratio = float(
            ((horizontal > 0) | (vertical > 0)).mean()
        )
        portrait_document_layout = bool(
            height / max(width, 1) >= 1.15
            and component_density >= 600
            and document_line_ratio >= 0.012
        )
        result.update(
            width=int(width),
            height=int(height),
            blur_score=round(blur_score, 2),
            brightness=round(brightness, 2),
            mean_saturation=round(mean_saturation, 2),
            white_ratio=round(white_ratio, 4),
            paper_like_ratio=round(paper_like_ratio, 4),
            document_component_density=round(component_density, 2),
            document_line_ratio=round(document_line_ratio, 4),
        )
        if min(width, height) < 128:
            result["severe_issues"].append("分辨率严重不足")
        elif min(width, height) < 256:
            result["issues"].append("分辨率偏低")
        if blur_score < 5:
            result["severe_issues"].append("图像严重模糊")
        elif blur_score < 18:
            result["issues"].append("图像可能模糊")
        if brightness < 5:
            result["severe_issues"].append("图像严重过暗")
        elif brightness < 15:
            result["issues"].append("图像过暗")
        if (
            paper_like_ratio > 0.45
            or (white_ratio > 0.60 and mean_saturation < 35)
            or portrait_document_layout
        ):
            result["severe_issues"].append("疑似报告单或非内镜白底图片")
            result["input_kind"] = "report_document"
        elif not result["severe_issues"]:
            result["input_kind"] = "candidate_endoscopy"
        result["issues"].extend(result["severe_issues"])
        if result["severe_issues"]:
            result["level"] = "insufficient"
            result["is_usable"] = False
        elif result["issues"]:
            result["level"] = "caution"
    except Exception as exc:
        log_exception(exc, f"assess_image_quality path={path}")
        result["is_usable"] = False
        result["level"] = "insufficient"
        result["input_kind"] = "unknown"
        result["issues"].append("质量评估组件不可用")
        result["severe_issues"].append("质量评估组件不可用")
    return result


def safe_error_result(image: str | Path, reason: str, status: str = "ERROR") -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "image": str(image),
        "status": status,
        "status_title": "无法分析",
        "risk_level": "无法分层",
        "max_conf": 0.0,
        "fused_results": [],
        "findings": [],
        "raw_predictions": {},
        "advice": ["当前图片无法完成AI分析，请重新上传清晰内镜图像。", DISCLAIMER],
        "annotated_image": "",
        "json_path": "",
        "report_path": "",
        "run_dir": "",
        "quality": {"is_usable": False, "issues": [reason]},
        "disclaimer": DISCLAIMER,
        "error": str(reason),
    }


def reviewability(result: Any) -> tuple[bool, str]:
    if not isinstance(result, dict) or not result:
        return False, "结果内容为空或格式无效。"
    status = str(result.get("status") or result.get("presentation_status") or "").strip()
    if status == "QUALITY_INSUFFICIENT":
        return False, "图像质量不足，模型结果不可用于医生病灶复核。"
    if status.startswith("ERROR") or result.get("error"):
        return False, "分析未成功完成，错误结果不可进入医生复核。"
    model_execution = result.get("model_execution")
    if isinstance(model_execution, dict) and model_execution.get("attempted") is False:
        return False, "模型未运行，本次结果不可进入医生复核。"
    if not status:
        return False, "结果缺少分析状态，不可进入医生复核。"
    return True, ""


def is_reviewable_result(result: Any) -> bool:
    return reviewability(result)[0]
