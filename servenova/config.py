"""Runtime configuration for ServeNova.

Configuration is intentionally small and environment-driven so the standard
library deployment path remains predictable in containers and simple hosts.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    """Validated runtime settings used by the HTTP entrypoint."""

    host: str
    port: int
    database_path: Path
    max_request_bytes: int
    cors_origin: str | None
    debug_errors: bool

    @classmethod
    def from_env(cls) -> "AppConfig":
        return cls(
            host=os.environ.get("SERVENOVA_HOST", "127.0.0.1"),
            port=_int_env("SERVENOVA_PORT", 8000),
            database_path=Path(os.environ.get("SERVENOVA_DB", "servenova.sqlite3")),
            max_request_bytes=_int_env("SERVENOVA_MAX_REQUEST_BYTES", 1_000_000),
            cors_origin=os.environ.get("SERVENOVA_CORS_ORIGIN") or None,
            debug_errors=os.environ.get("SERVENOVA_DEBUG_ERRORS", "").lower() in {"1", "true", "yes"},
        )


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value
