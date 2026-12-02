"""Paths and defaults. The web UI stores LM Studio settings in SQLite after the first save."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_LM_BASE_URL = "http://localhost:1234/v1"
DEFAULT_LM_MODEL = "qwen/qwen3-vl-8b"
# Seeded before the user's PC reported the loaded id. Migrated once on startup.
PREVIOUS_DEFAULT_LM_MODEL = "qwen/qwen3-vl"
# Official OpenAI-compat examples send this when "Require Authentication" is off.
# https://lmstudio.ai/docs/developer/core/authentication
DEFAULT_LM_API_KEY_PLACEHOLDER = "lm-studio"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_env_file(path: Path) -> None:
    """KEY=VALUE lines. Existing environment variables win. Same idea as phase0/lmstudio."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int
    frontend_dist: Path
    lm_studio_base_url: str
    lm_studio_api_key: str
    open_browser: bool


def load_settings() -> Settings:
    root = repo_root()
    load_env_file(root / ".env")
    host = os.environ.get("CINEMATIC_HOST", DEFAULT_HOST).strip() or DEFAULT_HOST
    if host not in LOOPBACK_HOSTS and os.environ.get("CINEMATIC_ALLOW_REMOTE") != "1":
        raise UserFacingConfigError(
            "이 프로그램은 이 PC 안에서만 엽니다. "
            f"CINEMATIC_HOST 는 127.0.0.1, localhost, ::1 만 쓸 수 있습니다. 지금 값: {host}"
        )
    port_raw = os.environ.get("CINEMATIC_PORT", str(DEFAULT_PORT)).strip()
    try:
        port = int(port_raw)
    except ValueError as exc:
        raise UserFacingConfigError(f"CINEMATIC_PORT 가 숫자가 아닙니다: {port_raw}") from exc
    if not (1 <= port <= 65535):
        raise UserFacingConfigError(f"CINEMATIC_PORT 범위가 아닙니다: {port}")
    data_dir = Path(os.environ.get("CINEMATIC_DATA_DIR", str(root / "data"))).expanduser()
    frontend = Path(os.environ.get("CINEMATIC_FRONTEND_DIST", str(root / "frontend" / "dist")))
    return Settings(
        data_dir=data_dir,
        host=host,
        port=port,
        frontend_dist=frontend,
        lm_studio_base_url=os.environ.get("LM_STUDIO_BASE_URL", DEFAULT_LM_BASE_URL).strip()
        or DEFAULT_LM_BASE_URL,
        lm_studio_api_key=os.environ.get("LM_STUDIO_API_KEY", ""),
        open_browser=os.environ.get("CINEMATIC_OPEN_BROWSER") == "1",
    )


class UserFacingConfigError(Exception):
    pass
