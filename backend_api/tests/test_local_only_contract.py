from __future__ import annotations

import subprocess
import sys
import os
import tempfile
from pathlib import Path

from fastapi.middleware.cors import CORSMiddleware
from unittest.mock import patch

from backend_api.app import create_app
from backend_api import legacy_bridge
from backend_api.run import LOCAL_BACKEND_HOST, build_server_config, configure_isolated_ai_runtime


ROOT = Path(__file__).resolve().parents[2]
LOCAL_ORIGINS = ("http://127.0.0.1:1420", "http://tauri.localhost", "https://tauri.localhost")


def read_source(relative_path: str) -> str:
    return (ROOT / relative_path).read_text(encoding="utf-8")


def test_backend_listens_only_on_loopback_and_disables_public_api_metadata() -> None:
    run_source = read_source("backend_api/run.py")
    entry_source = read_source("backend_api/desktop_server_entry.py")
    app = create_app(api_token="contract-token", instance_nonce="contract-nonce")

    assert LOCAL_BACKEND_HOST == "127.0.0.1"
    assert "def build_server_config" in run_source
    assert "config = build_server_config" in run_source
    assert 'host="0.0.0.0"' not in run_source
    assert "from backend_api.run import main" in entry_source
    assert "multiprocessing.freeze_support()" in entry_source
    assert app.openapi_url is None
    assert app.docs_url is None
    assert app.redoc_url is None


def test_server_config_factory_has_no_non_loopback_override() -> None:
    app = create_app(api_token="contract-token", instance_nonce="contract-nonce")
    config = build_server_config(app, 8765)

    assert config.host == LOCAL_BACKEND_HOST
    assert config.port == 8765


def test_creating_the_local_app_does_not_load_model_or_ocr_engines() -> None:
    def unexpected_engine_load(name: str) -> object:
        raise AssertionError(f"create_app must not import lazy engine: {name}")

    with patch.object(legacy_bridge, "_module", side_effect=unexpected_engine_load):
        app = create_app(api_token="contract-token", instance_nonce="contract-nonce")

    assert app.state.tasks is not None


def test_ai_runtime_settings_default_to_the_workstation_data_directory() -> None:
    previous = os.environ.pop("YOLO_CONFIG_DIR", None)
    try:
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {"ENDOSCOPY_AI_DATA_DIR": temporary}, clear=False):
                config_root = configure_isolated_ai_runtime()

                assert config_root == Path(temporary) / "ultralytics"
                assert config_root.is_dir()
                assert os.environ["YOLO_CONFIG_DIR"] == str(config_root)
    finally:
        os.environ.pop("YOLO_CONFIG_DIR", None)
        if previous is not None:
            os.environ["YOLO_CONFIG_DIR"] = previous


def test_cold_import_and_app_creation_do_not_touch_model_or_ocr_modules() -> None:
    cold_start_probe = """
import builtins
import importlib
import sys

blocked_roots = {"torch", "ultralytics", "paddle", "paddleocr"}
blocked_modules = {"core.inference_engine", "core.ocr_engine"}
original_import = builtins.__import__
original_import_module = importlib.import_module
sys.path.insert(0, __WORKSPACE_ROOT__)

def blocked(name, fromlist=()):
    normalized = name.lstrip(".")
    requested = {normalized}
    if normalized == "core":
        requested.update("core." + child for child in fromlist)
    return any(
        candidate in blocked_modules
        or candidate.split(".")[0] in blocked_roots
        for candidate in requested
    )

def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if blocked(name, fromlist):
        raise RuntimeError("cold start imported blocked module: " + name)
    return original_import(name, globals, locals, fromlist, level)

def guarded_import_module(name, package=None):
    if blocked(name):
        raise RuntimeError("cold start imported blocked module: " + name)
    return original_import_module(name, package)

builtins.__import__ = guarded_import
importlib.import_module = guarded_import_module
from backend_api.app import create_app
app = create_app(api_token="contract-token", instance_nonce="contract-nonce")
assert app.openapi_url is None
assert not [name for name in sys.modules if blocked(name)]
"""
    cold_start_probe = cold_start_probe.replace("__WORKSPACE_ROOT__", repr(str(ROOT)))
    result = subprocess.run(
        [sys.executable, "-I", "-c", cold_start_probe],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr or result.stdout


def test_backend_cors_is_limited_to_the_local_workstation_surfaces() -> None:
    app = create_app(api_token="contract-token", instance_nonce="contract-nonce")
    middleware = [item for item in app.user_middleware if item.cls is CORSMiddleware]

    assert len(middleware) == 1
    options = middleware[0].kwargs
    assert tuple(options["allow_origins"]) == LOCAL_ORIGINS
    assert options["allow_credentials"] is False
    assert tuple(options["allow_methods"]) == ("GET", "POST", "PUT", "DELETE")
    assert tuple(options["allow_headers"]) == ("X-Workstation-Token", "Content-Type")
    assert options.get("allow_origin_regex") is None


def test_local_adapter_and_frontend_do_not_add_external_transport_clients() -> None:
    source = "\n".join(
        (
            read_source("backend_api/app.py"),
            read_source("backend_api/legacy_bridge.py"),
            read_source("backend_api/media_grants.py"),
            read_source("workstation-desktop/src/lib/local-api.ts"),
        )
    ).lower()

    forbidden = (
        "import requests",
        "from requests",
        "import httpx",
        "from httpx",
        "import aiohttp",
        "from aiohttp",
        "import urllib.request",
        "from urllib.request",
        "import websockets",
        "from websockets",
        "import openai",
        "from openai",
        "import deepseek",
        "from deepseek",
        "api.openai.com",
        "api.deepseek.com",
    )
    assert not [needle for needle in forbidden if needle in source]


def test_frontend_uses_fixed_relative_local_api_routes_and_native_tauri_commands() -> None:
    api_source = read_source("workstation-desktop/src/lib/local-api.ts")
    picker_source = read_source("workstation-desktop/src/lib/native-file-picker.ts")

    assert 'const LOCAL_API_BASE = "/api/v1"' in api_source
    assert "baseUrl?:" not in api_source
    assert "baseUrl.replace" not in api_source
    assert "private readonly baseUrl" not in api_source
    assert "this.baseUrl" not in api_source
    assert "https://" not in api_source
    assert "http://" not in api_source
    assert "@tauri-apps/api/core" in api_source
    assert "grant_selected_media" in picker_source


def main() -> None:
    for test in (
        test_backend_listens_only_on_loopback_and_disables_public_api_metadata,
        test_server_config_factory_has_no_non_loopback_override,
        test_creating_the_local_app_does_not_load_model_or_ocr_engines,
        test_ai_runtime_settings_default_to_the_workstation_data_directory,
        test_cold_import_and_app_creation_do_not_touch_model_or_ocr_modules,
        test_backend_cors_is_limited_to_the_local_workstation_surfaces,
        test_local_adapter_and_frontend_do_not_add_external_transport_clients,
        test_frontend_uses_fixed_relative_local_api_routes_and_native_tauri_commands,
    ):
        test()


if __name__ == "__main__":
    main()
