"""Small, dependency-free sanitizers for errors returned by the local API."""

from __future__ import annotations

import re


_LOCAL_PATH = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\[^\\/]+[\\/])[^\r\n\"']+",
)


def redact_local_paths(value: object, *, limit: int = 20000) -> str:
    """Keep user-visible text while replacing Windows paths and line controls."""

    text = _LOCAL_PATH.sub("<local-path>", str(value or "")).replace("\r", " ").replace("\n", " ").strip()
    return text[:limit]


def public_message(value: object, fallback: str = "本地服务处理失败，请查看本机日志后重试。") -> str:
    """Remove Windows paths and control characters before an error reaches UI/logs."""

    text = redact_local_paths(value, limit=500)
    return text[:500] if text else fallback
