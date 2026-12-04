from __future__ import annotations

from datetime import datetime
from functools import lru_cache
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from typing import Any

from .report_generator import write_json
from .rule_engine import parse_report_text
from .safety_guard import DISCLAIMER, app_root, data_root, log_exception, persistent_data_root


SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
SUPPORTED_REPORT_EXTS = SUPPORTED_IMAGE_EXTS | {".pdf"}
OCR_REQUIRED_VERSIONS = {
    "paddleocr": "3.1.0",
    "paddlepaddle": "3.0.0",
    "paddlex": "3.1.3",
    "opencv-python": "4.10.0.84",
    "opencv-contrib-python": "4.10.0.84",
}
OCR_REQUIRED_MODULES = {
    "paddleocr": "paddleocr",
    "paddlepaddle": "paddle",
    "paddlex": "paddlex",
    "opencv-python": "cv2",
    "opencv-contrib-python": "cv2",
}
OCR_MODEL_SPECS = {
    "PP-OCRv5_mobile_det": (
        "config.json",
        "inference.json",
        "inference.pdiparams",
        "inference.yml",
    ),
    "PP-OCRv5_mobile_rec": (
        "config.json",
        "inference.json",
        "inference.pdiparams",
        "inference.yml",
    ),
}
OCR_MODEL_MANIFEST = "ocr_model_manifest.json"
OCR_PYTHON_SERIES = (3, 10)


class OCRRuntimeError(RuntimeError):
    def __init__(
        self,
        code: str,
        stage: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.message = message
        self.details = details or {}


def _status(
    ok: bool,
    code: str,
    stage: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "ok": ok,
        "code": code,
        "stage": stage,
        "message": message,
        "details": details or {},
    }


def _python_runtime() -> tuple[tuple[int, int, int], str]:
    version = sys.version_info
    return (version.major, version.minor, version.micro), sys.version.split()[0]


def _installed_version(distribution: str) -> str | None:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _model_runtime_status(model_root: Path | None = None) -> dict[str, Any]:
    model_root = model_root or (app_root() / "ocr_models")
    model_details: dict[str, Any] = {"root": str(model_root), "models": {}}
    manifest_path = model_root / OCR_MODEL_MANIFEST
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest_models = manifest.get("models") if isinstance(manifest, dict) else None
    except (OSError, UnicodeError, json.JSONDecodeError):
        manifest_models = None
    if not isinstance(manifest_models, dict):
        return _status(
            False,
            "OCR_MODEL_MANIFEST_INVALID",
            "models",
            "OCR 模型完整性清单缺失或无效，请重新安装 OCR 组件。",
            model_details,
        )
    for model_name, required_files in OCR_MODEL_SPECS.items():
        model_dir = model_root / model_name
        file_details: dict[str, int] = {}
        model_details["models"][model_name] = {
            "path": str(model_dir),
            "files": file_details,
        }
        if not model_dir.is_dir():
            return _status(
                False,
                "OCR_MODEL_MISSING",
                "models",
                f"OCR 本地模型目录缺失：{model_name}。",
                model_details,
            )
        for filename in required_files:
            model_file = model_dir / filename
            try:
                size = model_file.stat().st_size
            except OSError:
                size = 0
            file_details[filename] = size
            if size <= 0:
                return _status(
                    False,
                    "OCR_MODEL_FILE_MISSING",
                    "models",
                    f"OCR 模型文件缺失或为空：{model_name}/{filename}。",
                    model_details,
                )
            expected_hash = str(
                (manifest_models.get(model_name) or {}).get(filename) or ""
            ).lower()
            if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                return _status(
                    False,
                    "OCR_MODEL_MANIFEST_ENTRY_MISSING",
                    "models",
                    f"OCR 模型完整性清单缺少：{model_name}/{filename}。",
                    model_details,
                )
            try:
                actual_hash = _file_sha256(model_file)
            except OSError:
                actual_hash = ""
            file_details[filename] = {"size": size, "sha256": actual_hash}
            if actual_hash.lower() != expected_hash:
                return _status(
                    False,
                    "OCR_MODEL_HASH_MISMATCH",
                    "models",
                    f"OCR 模型文件校验失败：{model_name}/{filename}。",
                    model_details,
                )
        for filename in ("config.json", "inference.json"):
            config_file = model_dir / filename
            try:
                payload = json.loads(config_file.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                return _status(
                    False,
                    "OCR_MODEL_CONFIG_INVALID",
                    "models",
                    f"OCR 模型配置不是有效 JSON：{model_name}/{filename}。",
                    model_details,
                )
            if not isinstance(payload, dict) or not payload:
                return _status(
                    False,
                    "OCR_MODEL_CONFIG_EMPTY",
                    "models",
                    f"OCR 模型配置为空：{model_name}/{filename}。",
                    model_details,
                )
        config = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
        configured_name = str((config.get("Global") or {}).get("model_name") or "")
        if configured_name and configured_name != model_name:
            model_details["models"][model_name]["configured_name"] = configured_name
            return _status(
                False,
                "OCR_MODEL_NAME_MISMATCH",
                "models",
                f"OCR 模型名称与目录不一致：{model_name}。",
                model_details,
            )
    return _status(
        True,
        "OCR_MODELS_READY",
        "models",
        "OCR 本地模型配置检查通过。",
        model_details,
    )


def _contains_non_ascii(path: Path) -> bool:
    try:
        str(path).encode("ascii")
    except UnicodeEncodeError:
        return True
    return False


def _ascii_model_cache_root() -> Path:
    program_data = os.environ.get("PROGRAMDATA")
    if not program_data:
        system_drive = os.environ.get("SystemDrive", "C:")
        program_data = str(Path(system_drive + os.sep) / "ProgramData")
    root = Path(program_data).expanduser().resolve() / "MedicalAIWorkstation" / "ocr-model-cache"
    if _contains_non_ascii(root):
        raise OCRRuntimeError(
            "OCR_ASCII_CACHE_PATH_INVALID",
            "models",
            "OCR 运行缓存路径必须只包含英文字符，请联系管理员检查 ProgramData 配置。",
        )
    return root


def _runtime_ocr_model_root(source_root: Path | None = None) -> Path:
    """Return a Paddle-safe model path without modifying bundled models."""

    source = (source_root or (app_root() / "ocr_models")).resolve()
    source_status = _model_runtime_status(source)
    if not source_status["ok"]:
        raise OCRRuntimeError(
            source_status["code"],
            source_status["stage"],
            source_status["message"],
            source_status["details"],
        )
    if os.name != "nt" or not _contains_non_ascii(source):
        return source

    manifest_path = source / OCR_MODEL_MANIFEST
    cache_key = _file_sha256(manifest_path)
    cache_base = _ascii_model_cache_root()
    target = cache_base / cache_key

    if target.exists():
        cached_status = _model_runtime_status(target)
        if cached_status["ok"]:
            return target
        raise OCRRuntimeError(
            "OCR_ASCII_CACHE_INTEGRITY_FAILED",
            "models",
            "OCR 运行缓存校验失败，请重新安装软件后重试。",
            cached_status["details"],
        )

    cache_base.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f"{cache_key[:12]}-", dir=cache_base))
    try:
        shutil.copy2(manifest_path, staging / OCR_MODEL_MANIFEST)
        for model_name in OCR_MODEL_SPECS:
            shutil.copytree(source / model_name, staging / model_name)
        staged_status = _model_runtime_status(staging)
        if not staged_status["ok"]:
            raise OCRRuntimeError(
                staged_status["code"],
                staged_status["stage"],
                staged_status["message"],
                staged_status["details"],
            )
        try:
            staging.rename(target)
        except FileExistsError:
            concurrent_status = _model_runtime_status(target)
            if not concurrent_status["ok"]:
                raise OCRRuntimeError(
                    "OCR_ASCII_CACHE_INTEGRITY_FAILED",
                    "models",
                    "OCR 运行缓存校验失败，请重新安装软件后重试。",
                    concurrent_status["details"],
                )
        return target
    except OCRRuntimeError:
        raise
    except OSError as exc:
        raise OCRRuntimeError(
            "OCR_ASCII_CACHE_UNAVAILABLE",
            "models",
            "OCR 无法准备兼容 Windows 的本地模型缓存，请检查磁盘空间和目录权限。",
            {"exception_type": type(exc).__name__},
        ) from exc
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def ocr_runtime_status() -> dict[str, Any]:
    """检查发布基线、可导入依赖和随包模型，不触发模型下载或推理。"""
    python_tuple, python_text = _python_runtime()
    details: dict[str, Any] = {
        "python": python_text,
        "expected_python": "3.10.x（官方 Windows 打包验证基线为 3.10.18）",
        "dependencies": {},
    }
    if python_tuple[:2] != OCR_PYTHON_SERIES:
        return _status(
            False,
            "OCR_PYTHON_VERSION_MISMATCH",
            "dependencies",
            "OCR 发布运行时需要 Python 3.10.x。",
            details,
        )

    missing: list[str] = []
    mismatched: list[str] = []
    missing_modules: list[str] = []
    for distribution, expected in OCR_REQUIRED_VERSIONS.items():
        actual = _installed_version(distribution)
        details["dependencies"][distribution] = {
            "expected": expected,
            "actual": actual or "未安装",
        }
        if actual is None:
            missing.append(distribution)
        elif actual != expected:
            mismatched.append(f"{distribution}={actual}（需要 {expected}）")
        module_name = OCR_REQUIRED_MODULES[distribution]
        if importlib.util.find_spec(module_name) is None:
            missing_modules.append(module_name)
    if missing or missing_modules:
        details["missing_distributions"] = missing
        details["missing_modules"] = sorted(set(missing_modules))
        return _status(
            False,
            "OCR_DEPENDENCY_MISSING",
            "dependencies",
            "OCR 依赖不完整，请按 requirements.txt 重建发布环境。",
            details,
        )
    if mismatched:
        details["version_mismatches"] = mismatched
        return _status(
            False,
            "OCR_DEPENDENCY_VERSION_MISMATCH",
            "dependencies",
            "OCR 依赖版本不符合 Windows 发布基线，请重建环境。",
            details,
        )

    model_status = _model_runtime_status()
    details["models"] = model_status["details"]
    if not model_status["ok"]:
        return _status(
            False,
            model_status["code"],
            model_status["stage"],
            model_status["message"],
            details,
        )
    return _status(
        True,
        "OCR_RUNTIME_READY",
        "ready",
        "OCR 依赖与本地模型配置检查通过。",
        details,
    )


def _failure_from_exception(exc: BaseException, stage: str = "inference") -> dict[str, Any]:
    if isinstance(exc, OCRRuntimeError):
        details = dict(exc.details)
        details.setdefault("exception_type", type(exc).__name__)
        return _status(
            False,
            exc.code,
            exc.stage,
            exc.message,
            details,
        )
    technical_detail = " ".join(str(exc).split())[:240]
    lowered = technical_detail.lower()
    details = {
        "exception_type": type(exc).__name__,
        "technical_detail": technical_detail,
    }
    if "json" in lowered and ("empty input" in lowered or "parse_error" in lowered):
        return _status(
            False,
            "OCR_PREDICTOR_JSON_EMPTY",
            "inference",
            "OCR 推理器读取到空的模型配置，当前结果不可用。",
            details,
        )
    if any(term in lowered for term in ("convertpirattribute", "onednn", "mkldnn", "pir")):
        return _status(
            False,
            "OCR_INFERENCE_BACKEND_INCOMPATIBLE",
            "inference",
            "OCR 推理后端与当前 Paddle 运行时不兼容。",
            details,
        )
    return _status(
        False,
        "OCR_INFERENCE_FAILED",
        stage,
        "OCR 运行失败，未生成可用于风险分层的文字结果。",
        details,
    )


def _configure_ocr_environment(runtime_model_root: Path) -> None:
    # OCR model caches must persist across task cleanup. Result files still use
    # task-local ``data_root`` when called by the desktop backend.
    cache_root = persistent_data_root() / "ocr_cache"
    if os.name == "nt" and _contains_non_ascii(cache_root):
        cache_root = runtime_model_root.parent / "library-cache"
    cache_root.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(cache_root / "paddlex"))
    os.environ.setdefault("HF_HOME", str(cache_root / "huggingface"))
    os.environ.setdefault("MODELSCOPE_CACHE", str(cache_root / "modelscope"))
    os.environ.setdefault("MPLCONFIGDIR", str(cache_root / "matplotlib"))
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    os.environ.setdefault("PADDLE_PDX_MODEL_SOURCE", "BOS")
    os.environ.setdefault("FLAGS_use_mkldnn", "0")


@lru_cache(maxsize=1)
def _load_paddle_ocr() -> Any:
    runtime = ocr_runtime_status()
    if not runtime["ok"]:
        raise OCRRuntimeError(
            runtime["code"],
            runtime["stage"],
            runtime["message"],
            runtime["details"],
        )
    runtime_model_root = _runtime_ocr_model_root()
    _configure_ocr_environment(runtime_model_root)
    try:
        from paddleocr import PaddleOCR

        return PaddleOCR(
            device="cpu",
            lang="ch",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            text_detection_model_name="PP-OCRv5_mobile_det",
            text_detection_model_dir=str(runtime_model_root / "PP-OCRv5_mobile_det"),
            text_recognition_model_name="PP-OCRv5_mobile_rec",
            text_recognition_model_dir=str(runtime_model_root / "PP-OCRv5_mobile_rec"),
            enable_mkldnn=False,
            cpu_threads=2,
            text_det_limit_type="max",
            text_det_limit_side_len=1280,
        )
    except Exception as exc:
        failure = _failure_from_exception(exc, "initialization")
        raise OCRRuntimeError(
            failure["code"],
            failure["stage"],
            failure["message"],
            failure["details"],
        ) from exc


def _strings_from_result(value: Any) -> list[str]:
    lines: list[str] = []
    if value is None:
        return lines
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, dict):
        for key in ("rec_texts", "text", "texts"):
            item = value.get(key)
            if isinstance(item, list):
                lines.extend(str(text).strip() for text in item if str(text).strip())
            elif isinstance(item, str) and item.strip():
                lines.append(item.strip())
        if not lines:
            for item in value.values():
                lines.extend(_strings_from_result(item))
        return lines
    if isinstance(value, (list, tuple)):
        if len(value) >= 2 and isinstance(value[1], (list, tuple)) and value[1]:
            candidate = value[1][0]
            if isinstance(candidate, str):
                lines.append(candidate.strip())
                return lines
        for item in value:
            lines.extend(_strings_from_result(item))
    if hasattr(value, "json"):
        try:
            json_value = value.json() if callable(value.json) else value.json
            lines.extend(_strings_from_result(json_value))
        except Exception:
            pass
    return [line for line in lines if line]


def _ocr_line_evidence(value: Any) -> list[dict[str, Any]]:
    """Extract text, confidence and geometry without relying on one Paddle shape."""

    def first_value(payload: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            if key in payload and payload[key] is not None:
                return payload[key]
        return None

    def as_list(candidate: Any) -> list[Any]:
        if isinstance(candidate, list):
            return candidate
        if isinstance(candidate, tuple):
            return list(candidate)
        converter = getattr(candidate, "tolist", None)
        if callable(converter):
            try:
                converted = converter()
            except Exception:
                return []
            if isinstance(converted, list):
                return converted
            if isinstance(converted, tuple):
                return list(converted)
        return []

    payloads: list[dict[str, Any]] = []
    if isinstance(value, dict):
        payloads.append(value)
        payloads.extend(item for item in value.values() if isinstance(item, dict))
    elif isinstance(value, (list, tuple)):
        return [line for item in value for line in _ocr_line_evidence(item)]
    elif hasattr(value, "json"):
        try:
            serialized = value.json() if callable(value.json) else value.json
            return _ocr_line_evidence(serialized)
        except Exception:
            return []

    lines: list[dict[str, Any]] = []
    for payload in payloads:
        texts = as_list(first_value(payload, "rec_texts", "texts"))
        if not texts:
            continue
        scores = as_list(first_value(payload, "rec_scores", "scores"))
        boxes = as_list(first_value(payload, "rec_boxes", "rec_polys", "dt_polys", "boxes"))
        for index, raw_text in enumerate(texts):
            text = str(raw_text).strip()
            if not text:
                continue
            confidence: float | None = None
            if index < len(scores):
                try:
                    candidate = float(scores[index])
                    if 0.0 <= candidate <= 1.0:
                        confidence = candidate
                except (TypeError, ValueError):
                    pass
            box: list[float] = []
            if index < len(boxes):
                raw_box = as_list(boxes[index])
                if raw_box:
                    try:
                        box = [float(item) for item in raw_box if isinstance(item, (int, float))]
                    except (TypeError, ValueError):
                        box = []
            lines.append({"text": text, "confidence": confidence, "box": box})
    return lines


def _prepare_ocr_input(path: Path) -> tuple[Path, dict[str, Any], tempfile.TemporaryDirectory[str] | None]:
    """Apply safe local contrast normalization while retaining the original file."""

    if path.suffix.lower() not in SUPPORTED_IMAGE_EXTS:
        return path, {"applied": False, "steps": []}, None
    try:
        import cv2

        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None or image.size == 0:
            return path, {"applied": False, "steps": ["无法读取图像，使用原文件"]}, None
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        normalized = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
        workspace = tempfile.TemporaryDirectory(prefix="endoscopy_ocr_preprocessed_")
        output = Path(workspace.name) / f"{path.stem}_normalized.png"
        if not cv2.imwrite(str(output), normalized):
            workspace.cleanup()
            return path, {"applied": False, "steps": ["增强图像写入失败，使用原文件"]}, None
        return output, {
            "applied": True,
            "steps": ["灰度转换", "局部对比度增强"],
            "source_width": int(image.shape[1]),
            "source_height": int(image.shape[0]),
        }, workspace
    except Exception:
        return path, {"applied": False, "steps": ["预处理不可用，使用原文件"]}, None


def _ocr_image_evidence(path: Path) -> dict[str, Any]:
    prepared_path, preprocessing, workspace = _prepare_ocr_input(path)
    try:
        engine = _load_paddle_ocr()
        try:
            result = list(engine.predict(input=str(prepared_path)))
        except Exception as exc:
            failure = _failure_from_exception(exc)
            raise OCRRuntimeError(
                failure["code"],
                failure["stage"],
                failure["message"],
                failure["details"],
            ) from exc
        lines = _ocr_line_evidence(result)
        if not lines:
            lines = [{"text": line, "confidence": None, "box": []} for line in _strings_from_result(result)]
        deduplicated: list[dict[str, Any]] = []
        seen: set[str] = set()
        for line in lines:
            text = str(line.get("text") or "").strip()
            if not text or text in seen:
                continue
            seen.add(text)
            deduplicated.append(line)
        confidences = [line["confidence"] for line in deduplicated if isinstance(line.get("confidence"), float)]
        return {
            "text": "\n".join(str(line["text"]) for line in deduplicated),
            "lines": deduplicated,
            "text_confidence": round(sum(confidences) / len(confidences), 4) if confidences else None,
            "preprocessing": preprocessing,
        }
    finally:
        if workspace is not None:
            workspace.cleanup()


def _ocr_image(path: Path) -> str:
    return str(_ocr_image_evidence(path)["text"])


def self_test(sample_path: str | Path | None = None) -> dict[str, Any]:
    """执行依赖、模型和一次 CPU OCR 推理；始终返回短小的结构化结果。"""
    runtime = ocr_runtime_status()
    if not runtime["ok"]:
        return runtime
    try:
        if sample_path:
            source_path = Path(sample_path).expanduser().resolve()
            if not source_path.is_file() or source_path.suffix.lower() not in SUPPORTED_REPORT_EXTS:
                raise OCRRuntimeError(
                    "OCR_SELF_TEST_SOURCE_INVALID",
                    "inference",
                    "OCR 自检资料不存在或格式不受支持。",
                )
            text = (
                _read_pdf(source_path, force_ocr=True)
                if source_path.suffix.lower() == ".pdf"
                else _ocr_image(source_path)
            )
            sample_name = str(source_path)
        else:
            from PIL import Image, ImageDraw, ImageFont

            with tempfile.TemporaryDirectory(prefix="endoscopy_ocr_self_test_") as temp:
                image_path = Path(temp) / "ocr_self_test.png"
                font_candidates = (
                    Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc",
                    Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "simhei.ttf",
                )
                font_path = next((path for path in font_candidates if path.is_file()), None)
                if font_path is None:
                    raise OCRRuntimeError(
                        "OCR_SELF_TEST_FONT_MISSING",
                        "inference",
                        "OCR 中文自检缺少可用的系统中文字体。",
                    )
                font = ImageFont.truetype(str(font_path), 42)
                image = Image.new("RGB", (900, 230), "white")
                drawer = ImageDraw.Draw(image)
                drawer.text((32, 28), "检查所见：胃窦黏膜光滑", font=font, fill="black")
                drawer.text((32, 118), "诊断意见：胃窦息肉复核", font=font, fill="black")
                image.save(image_path)
                text = _ocr_image(image_path)
            sample_name = "generated:fixed-chinese-report-image"
        if not text.strip():
            raise OCRRuntimeError(
                "OCR_SELF_TEST_EMPTY_TEXT",
                "inference",
                "OCR 自检未识别到任何文字，当前组件不可用于发布。",
                {"sample": sample_name, "recognized_text_length": 0},
            )
        chinese_count = len(re.findall(r"[\u4e00-\u9fff]", text))
        normalized_text = re.sub(r"\s+", "", text)
        expected_terms = ("检查", "所见", "诊断", "意见", "胃窦")
        matched_terms = [term for term in expected_terms if term in normalized_text]
        minimum_matches = 2 if sample_path else 4
        if chinese_count < 8 or len(matched_terms) < minimum_matches:
            raise OCRRuntimeError(
                "OCR_SELF_TEST_CHINESE_VALIDATION_FAILED",
                "inference",
                "OCR 自检未达到中文医疗报告识别要求，当前组件不可用于发布。",
                {
                    "sample": sample_name,
                    "recognized_text_length": len(text),
                    "chinese_character_count": chinese_count,
                    "matched_terms": matched_terms,
                    "required_term_matches": minimum_matches,
                },
            )
        details = dict(runtime["details"])
        details.update(
            sample=sample_name,
            recognized_text_length=len(text),
            chinese_character_count=chinese_count,
            matched_terms=matched_terms,
        )
        return _status(
            True,
            "OCR_SELF_TEST_OK",
            "inference",
            "OCR 运行时真实自检通过。",
            details,
        )
    except Exception as exc:
        log_exception(exc, "ocr_self_test")
        failure = _failure_from_exception(exc)
        failure["details"].setdefault("runtime", runtime["details"])
        return failure


def _read_pdf_evidence(path: Path, *, force_ocr: bool = False) -> dict[str, Any]:
    try:
        import fitz
    except ImportError as exc:
        raise RuntimeError("PDF 支持需要安装 PyMuPDF：pip install pymupdf") from exc
    document = fitz.open(path)
    try:
        if document.page_count < 1 or document.page_count > 20:
            raise OCRRuntimeError("OCR_PDF_PAGE_LIMIT", "input", "PDF 页数必须在 1 到 20 页之间。")
        deadline = time.monotonic() + 60
        maximum_text_characters = 120_000
        direct_pages: list[str] = []
        direct_text_length = 0
        for page in document:
            if time.monotonic() >= deadline:
                raise OCRRuntimeError("OCR_PDF_TIMEOUT", "input", "PDF 文字提取超过 60 秒，已停止本次识别。")
            page_text = page.get_text("text")
            direct_text_length += len(page_text)
            if direct_text_length > maximum_text_characters:
                raise OCRRuntimeError("OCR_PDF_TEXT_LIMIT", "input", "PDF 可提取文字超过 12 万字符，已停止本次识别。")
            direct_pages.append(page_text)
        pages_requiring_ocr = [
            index
            for index, page_text in enumerate(direct_pages)
            if force_ocr or not page_text.strip()
        ]
        pages: list[dict[str, Any]] = [
            {
                "page_number": index + 1,
                "source": "text_layer",
                "text": page_text.strip(),
                "lines": [
                    {"text": line.strip(), "confidence": None, "box": []}
                    for line in page_text.splitlines()
                    if line.strip()
                ],
                "preprocessing": {"applied": False, "steps": ["PDF文字层提取"]},
            }
            for index, page_text in enumerate(direct_pages)
        ]
        if not pages_requiring_ocr:
            return {"text": "\n".join(direct_pages).strip(), "pages": pages, "text_confidence": None}
        texts = list(direct_pages)
        with tempfile.TemporaryDirectory(prefix="endoscopy_ocr_") as temp_dir:
            for index in pages_requiring_ocr:
                if time.monotonic() >= deadline:
                    raise OCRRuntimeError("OCR_PDF_TIMEOUT", "inference", "PDF 图像识别超过 60 秒，已停止本次识别。")
                page = document.load_page(index)
                pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                page_image = Path(temp_dir) / f"page_{index + 1}.png"
                pixmap.save(page_image)
                image_evidence = _ocr_image_evidence(page_image)
                page_text = str(image_evidence["text"])
                if time.monotonic() >= deadline:
                    raise OCRRuntimeError("OCR_PDF_TIMEOUT", "inference", "PDF 图像识别超过 60 秒，已停止本次识别。")
                projected_length = sum(len(text) for text in texts) - len(texts[index]) + len(page_text)
                if projected_length > maximum_text_characters:
                    raise OCRRuntimeError("OCR_PDF_TEXT_LIMIT", "inference", "PDF OCR 文字超过 12 万字符，已停止本次识别。")
                texts[index] = page_text
                pages[index] = {
                    "page_number": index + 1,
                    "source": "paddleocr",
                    "text": page_text,
                    "lines": image_evidence["lines"],
                    "preprocessing": image_evidence["preprocessing"],
                }
        confidences = [
            line["confidence"]
            for page in pages
            for line in page["lines"]
            if isinstance(line.get("confidence"), float)
        ]
        return {
            "text": "\n".join(text for text in texts if text.strip()),
            "pages": pages,
            "text_confidence": round(sum(confidences) / len(confidences), 4) if confidences else None,
        }
    finally:
        document.close()


def _read_pdf(path: Path, *, force_ocr: bool = False) -> str:
    """Compatibility helper for callers that only need the combined PDF text."""

    return str(_read_pdf_evidence(path, force_ocr=force_ocr)["text"])


def _failed_report_result(source: Path, failure: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "raw_text": "",
        "fields": {
            "姓名": "",
            "年龄": "",
            "检查项目": "",
            "检查所见": "",
            "诊断意见": "",
            "病理结果": "",
            "HP结果": "",
            "原始建议": "",
        },
        "disease_scene": "OCR 未完成",
        "risk_level": "无法分层",
        "extracted_terms": {},
        "negated_terms": {},
        "report_suggestion": [
            "OCR 未生成有效文字，不能据此给出风险等级；请改用人工校正文字。",
            DISCLAIMER,
        ],
        "source": str(source),
        "ocr_success": False,
        "manual_corrected": False,
        "ocr_confidence_available": False,
        "text_confidence": None,
        "field_confidence": {},
        "ocr_pages": [],
        "confidence_gate": {"applied": False, "reason": "OCR未完成"},
        "error": failure["message"],
        "error_code": failure["code"],
        "error_stage": failure["stage"],
        "error_details": failure["details"],
        "disclaimer": DISCLAIMER,
    }


def _field_confidence(fields: dict[str, Any], lines: list[dict[str, Any]]) -> dict[str, float | None]:
    values: dict[str, float | None] = {}
    for field_name, raw_value in fields.items():
        value = re.sub(r"\s+", "", str(raw_value or ""))
        if not value:
            values[str(field_name)] = None
            continue
        matched: list[float] = []
        for line in lines:
            line_text = re.sub(r"\s+", "", str(line.get("text") or ""))
            confidence = line.get("confidence")
            if value and value in line_text and isinstance(confidence, float):
                matched.append(confidence)
        values[str(field_name)] = round(min(matched), 4) if matched else None
    return values


def _apply_ocr_confidence_gate(result: dict[str, Any], field_confidence: dict[str, float | None]) -> dict[str, Any]:
    """Do not let weak OCR evidence independently escalate a report to high risk."""

    critical_fields = ("检查所见", "诊断意见", "病理结果")
    low_fields = [
        field_name
        for field_name in critical_fields
        if isinstance(field_confidence.get(field_name), float) and field_confidence[field_name] < 0.65
    ]
    original_risk = str(result.get("risk_level") or "")
    applied = bool(low_fields and "高" in original_risk)
    gate = {
        "applied": applied,
        "threshold": 0.65,
        "low_confidence_fields": low_fields,
        "original_risk_level": original_risk,
        "reason": "关键OCR字段置信度不足，不能仅据此自动形成高风险提示。" if applied else "",
    }
    if applied:
        result["risk_level"] = "需人工复核"
        suggestions = list(result.get("report_suggestion") or [])
        notice = "关键OCR字段置信度不足，请核对原始报告或人工修正文字后重新分析。"
        if notice not in suggestions:
            result["report_suggestion"] = [notice, *suggestions]
    result["confidence_gate"] = gate
    return result


def analyze_report(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    try:
        if not source.is_file():
            raise FileNotFoundError(f"文件不存在：{source}")
        ocr_pages: list[dict[str, Any]] = []
        text_confidence: float | None = None
        field_confidence: dict[str, float | None] = {}
        if source.suffix.lower() == ".pdf":
            pdf_evidence = _read_pdf_evidence(source)
            raw_text = str(pdf_evidence["text"])
            ocr_pages = list(pdf_evidence["pages"])
            text_confidence = pdf_evidence["text_confidence"]
        elif source.suffix.lower() in SUPPORTED_IMAGE_EXTS:
            evidence = _ocr_image_evidence(source)
            raw_text = str(evidence["text"])
            text_confidence = evidence["text_confidence"]
            ocr_pages = [{
                "page_number": 1,
                "source": "paddleocr",
                "text": raw_text,
                "lines": evidence["lines"],
                "preprocessing": evidence["preprocessing"],
            }]
        else:
            raise ValueError("仅支持报告图片或 PDF 文件。")
        if not raw_text.strip():
            raise OCRRuntimeError(
                "OCR_NO_TEXT",
                "inference",
                "OCR 未识别到有效文字，不能生成风险等级。",
            )
        result = parse_report_text(raw_text)
        field_confidence = _field_confidence(dict(result.get("fields") or {}), ocr_pages[0]["lines"] if ocr_pages else [])
        _apply_ocr_confidence_gate(result, field_confidence)
        result.update(
            source=str(source),
            ocr_success=True,
            manual_corrected=False,
            ocr_confidence_available=text_confidence is not None,
            text_confidence=text_confidence,
            field_confidence=field_confidence,
            ocr_pages=ocr_pages,
            error="",
            error_code="",
            error_stage="",
            error_details={},
        )
    except Exception as exc:
        log_exception(exc, f"analyze_report source={source}")
        result = _failed_report_result(source, _failure_from_exception(exc))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    output = (
        data_root()
        / "outputs"
        / "ocr"
        / f"run_{stamp}"
        / f"{source.stem}_structured.json"
    )
    result["json_path"] = str(output)
    result["disclaimer"] = DISCLAIMER
    write_json(result, output)
    return result


def reanalyze_text(text: str, source: str = "人工校正文本") -> dict[str, Any]:
    result = parse_report_text(text)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    output = data_root() / "outputs" / "ocr" / f"run_{stamp}" / "manual_corrected.json"
    result.update(
        source=source,
        ocr_success=bool(str(text).strip()),
        manual_corrected=True,
        ocr_confidence_available=False,
        text_confidence=None,
        field_confidence={},
        ocr_pages=[],
        confidence_gate={"applied": False, "reason": "人工校正文本不使用OCR置信度门控"},
        error="",
        error_code="",
        error_stage="",
        error_details={},
        json_path=str(output),
    )
    write_json(result, output)
    return result
