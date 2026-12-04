from __future__ import annotations

from functools import lru_cache
import importlib.util
import os
from pathlib import Path
import tempfile
import threading
from types import ModuleType
from typing import Any

from .safety_guard import app_root, log_exception


MODEL_SPECS = {
    "current_best": {
        "filename": "endoscopy_multiclass_current_best.pt",
        "version": "current_best",
        "role": "主检测模型",
    },
    "polyp_specialist_v23": {
        "filename": "endoscopy_polyp_specialist_v23.pt",
        "version": "polyp_specialist_v23",
        "role": "息肉专用复核模型",
    },
    "v15_residue_specialist": {
        "filename": "endoscopy_multiclass_v15_recovered_candidate.pt",
        "version": "v15_residue_specialist",
        "role": "残渣/遮挡复核模型",
    },
}
_MODEL_LOAD_LOCK = threading.Lock()
_MODEL_BUNDLE: dict[str, Any] | None = None


def _ultralytics_config_dir() -> Path:
    """Keep Ultralytics' worker/config path ASCII-safe on Windows."""
    configured = os.environ.get("YOLO_CONFIG_DIR")
    if configured:
        explicit = Path(configured).expanduser()
        explicit.mkdir(parents=True, exist_ok=True)
        return explicit

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        preferred = Path(local_app_data) / "Xinjiang_Endoscopy_AI" / "ultralytics"
    else:
        preferred = Path.home() / ".xinjiang_endoscopy_ai" / "ultralytics"
    # Frozen Ultralytics workers can stall when their config lives under
    # LocalAppData on some managed Windows systems. This cache contains no
    # clinical data, so prefer the proven process-local temporary location.
    temporary = Path(tempfile.gettempdir()) / "Xinjiang_Endoscopy_AI" / "ultralytics"
    candidates = [temporary, preferred]
    if os.name == "nt":
        public = Path(os.environ.get("PUBLIC", r"C:\Users\Public"))
        candidates.append(public / "Documents" / "Xinjiang_Endoscopy_AI" / "ultralytics")

    last_error: Exception | None = None
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            if candidate.as_posix().isascii():
                return candidate
            if os.name == "nt":
                import ctypes

                buffer = ctypes.create_unicode_buffer(32768)
                length = ctypes.windll.kernel32.GetShortPathNameW(
                    str(candidate), buffer, len(buffer)
                )
                if 0 < length < len(buffer) and buffer.value.isascii():
                    return Path(buffer.value)
        except Exception as exc:
            last_error = exc
    raise RuntimeError("无法创建 Ultralytics 运行配置目录。") from last_error


def model_paths() -> dict[str, Path]:
    root = app_root() / "models"
    return {key: root / value["filename"] for key, value in MODEL_SPECS.items()}


def check_models() -> dict[str, Any]:
    rows: dict[str, Any] = {}
    for key, path in model_paths().items():
        rows[key] = {
            **MODEL_SPECS[key],
            "path": str(path),
            "exists": path.is_file(),
            "size_mb": round(path.stat().st_size / 1024 / 1024, 2) if path.is_file() else 0.0,
        }
    return {
        "ready": all(item["exists"] for item in rows.values()),
        "models": rows,
        "missing": [item["path"] for item in rows.values() if not item["exists"]],
    }


def cuda_status() -> dict[str, Any]:
    try:
        import torch

        available = bool(torch.cuda.is_available())
        name = torch.cuda.get_device_name(0) if available else "未检测到可用 CUDA，使用 CPU"
        return {"available": available, "name": name, "torch_version": str(torch.__version__)}
    except Exception as exc:
        return {"available": False, "name": f"PyTorch 不可用：{exc}", "torch_version": ""}


def dependency_status() -> dict[str, Any]:
    modules = {
        "torch": "PyTorch",
        "cv2": "OpenCV",
        "ultralytics": "Ultralytics",
        "PyQt5": "PyQt5",
    }
    values = {
        module: bool(importlib.util.find_spec(module))
        for module in modules
    }
    return {
        "ready": all(values.values()),
        "modules": values,
        "missing": [label for module, label in modules.items() if not values[module]],
    }


def select_device(use_gpu: bool = True) -> str | int:
    status = cuda_status()
    return 0 if use_gpu and status["available"] else "cpu"


@lru_cache(maxsize=1)
def load_v24_runtime() -> ModuleType:
    script = app_root() / "scripts" / "endoscopy_v24_ensemble_runtime.py"
    if not script.is_file():
        raise FileNotFoundError(f"找不到 V24 推理脚本：{script}")
    config_dir = _ultralytics_config_dir()
    os.environ.setdefault("YOLO_CONFIG_DIR", str(config_dir))
    os.environ.setdefault("YOLO_AUTOINSTALL", "false")
    os.environ.setdefault("YOLO_VERBOSE", "false")
    spec = importlib.util.spec_from_file_location("endoscopy_v24_runtime_preserved", script)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 V24 推理脚本：{script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_models_once() -> dict[str, Any]:
    global _MODEL_BUNDLE
    if _MODEL_BUNDLE is not None:
        return _MODEL_BUNDLE
    with _MODEL_LOAD_LOCK:
        if _MODEL_BUNDLE is not None:
            return _MODEL_BUNDLE
        state = check_models()
        if not state["ready"]:
            raise FileNotFoundError("缺少模型文件：\n" + "\n".join(state["missing"]))
        try:
            runtime = load_v24_runtime()
            paths = model_paths()
            _MODEL_BUNDLE = {
                "runtime": runtime,
                "current_best": runtime.load_model(paths["current_best"], required=True),
                "polyp_specialist_v23": runtime.load_model(
                    paths["polyp_specialist_v23"], required=True
                ),
                "v15_residue_specialist": runtime.load_model(
                    paths["v15_residue_specialist"], required=True
                ),
            }
            return _MODEL_BUNDLE
        except Exception as exc:
            log_exception(exc, "load_models_once")
            raise


def runtime_status() -> dict[str, Any]:
    state = check_models()
    state["cuda"] = cuda_status()
    state["dependencies"] = dependency_status()
    state["runtime_script"] = str(app_root() / "scripts" / "endoscopy_v24_ensemble_runtime.py")
    state["runtime_exists"] = Path(state["runtime_script"]).is_file()
    state["models_loaded"] = _MODEL_BUNDLE is not None
    return state
