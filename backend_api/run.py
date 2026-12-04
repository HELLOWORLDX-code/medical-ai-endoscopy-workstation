from __future__ import annotations

import os
import json
from pathlib import Path

import uvicorn

from .app import create_app


LOCAL_BACKEND_HOST = "127.0.0.1"


def configure_isolated_ai_runtime() -> Path:
    """Keep third-party AI settings inside the workstation data boundary."""
    configured = os.environ.get("YOLO_CONFIG_DIR")
    if configured:
        config_root = Path(configured).expanduser()
    else:
        data_root = Path(os.environ.get("ENDOSCOPY_AI_DATA_DIR", Path.cwd() / ".runtime"))
        config_root = data_root.expanduser() / "ultralytics"
        os.environ["YOLO_CONFIG_DIR"] = str(config_root)
    config_root.mkdir(parents=True, exist_ok=True)
    return config_root


class ReadyServer(uvicorn.Server):
    """Publish the actual ephemeral loopback port only after Uvicorn binds it."""

    def __init__(self, config: uvicorn.Config, ready_file: Path | None, ready_nonce: str | None) -> None:
        super().__init__(config)
        self._ready_file = ready_file
        self._ready_nonce = ready_nonce

    async def startup(self, sockets: list[object] | None = None) -> None:
        await super().startup(sockets=sockets)  # type: ignore[arg-type]
        if not self.started or not self._ready_file or not self._ready_nonce:
            return
        port = _bound_port(self)
        # The desktop shell verifies this PID against the Windows TCP listener
        # table before it ever sends its per-launch access token.
        payload = {"port": port, "pid": os.getpid()}
        temporary = self._ready_file.with_suffix(self._ready_file.suffix + ".tmp")
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temporary, self._ready_file)


def _bound_port(server: uvicorn.Server) -> int:
    for transport in getattr(server, "servers", []) or []:
        for socket in getattr(transport, "sockets", []) or []:
            address = socket.getsockname()
            if isinstance(address, tuple) and len(address) > 1:
                return int(address[1])
    raise RuntimeError("本地 API 已启动但无法获取回环监听端口。")


def build_server_config(app: object, port: int) -> uvicorn.Config:
    """Create the only supported listener configuration for the desktop sidecar."""

    return uvicorn.Config(app, host=LOCAL_BACKEND_HOST, port=port, log_level="info")


def main() -> None:
    # Tauri will provide a fresh token through the child-process environment.
    configure_isolated_ai_runtime()
    token = os.environ.get("WORKSTATION_API_TOKEN")
    ready_nonce = os.environ.get("WORKSTATION_API_READY_NONCE")
    app = create_app(api_token=token, instance_nonce=ready_nonce)
    ready_path = os.environ.get("WORKSTATION_API_READY_FILE")
    config = build_server_config(app, int(os.environ.get("WORKSTATION_API_PORT", "8765")))
    ReadyServer(
        config,
        Path(ready_path).expanduser() if ready_path else None,
        ready_nonce,
    ).run()


if __name__ == "__main__":
    main()
