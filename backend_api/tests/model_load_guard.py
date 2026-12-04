"""Import-time guard for tests that must remain independent of AI model loading."""

from __future__ import annotations

import builtins
import importlib
import importlib.util
import sys
from collections.abc import Iterable


_BLOCKED_ROOTS = {"torch", "ultralytics", "paddle", "paddleocr"}
_BLOCKED_MODULES = {"core.inference_engine", "core.ocr_engine", "core.model_manager"}
_INSTALLED = False


def _absolute_name(name: str, package: str | None = None, level: int = 0) -> str:
    if level:
        if not package:
            return name.lstrip(".")
        return importlib.util.resolve_name("." * level + name, package)
    if name.startswith("."):
        if not package:
            return name.lstrip(".")
        return importlib.util.resolve_name(name, package)
    return name


def _is_blocked(name: str, fromlist: Iterable[str] = (), package: str | None = None, level: int = 0) -> bool:
    normalized = _absolute_name(name, package, level)
    requested = {normalized}
    if normalized == "core":
        requested.update(f"core.{child}" for child in fromlist)
    return any(
        candidate in _BLOCKED_MODULES or candidate.split(".")[0] in _BLOCKED_ROOTS
        for candidate in requested
    )


def install_model_load_guard() -> None:
    """Block regular and importlib-based loading of model/OCR modules in this process."""

    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True
    original_import = builtins.__import__
    original_import_module = importlib.import_module

    def guarded_import(name: str, globals=None, locals=None, fromlist=(), level: int = 0):
        package = globals.get("__package__") if isinstance(globals, dict) else None
        if _is_blocked(name, fromlist, package, level):
            raise RuntimeError(f"model-free contract imported blocked module: {name}")
        return original_import(name, globals, locals, fromlist, level)

    def guarded_import_module(name: str, package: str | None = None):
        if _is_blocked(name, package=package):
            raise RuntimeError(f"model-free contract imported blocked module: {name}")
        return original_import_module(name, package)

    builtins.__import__ = guarded_import
    importlib.import_module = guarded_import_module


def assert_no_model_modules_loaded() -> None:
    loaded = [name for name in sys.modules if _is_blocked(name)]
    if loaded:
        raise AssertionError(f"model-free contract loaded forbidden modules: {', '.join(sorted(loaded))}")
