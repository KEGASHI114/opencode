#!/usr/bin/env python3
"""Entrypoint for running qj-ich-hub via uvicorn (binds strictly to QJ_HUB_HOST, default 127.0.0.1)."""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn

from qj_ich_hub.app import create_app
from qj_ich_hub.config import HubSettings


def _load_dotenv(env_file: Path) -> None:
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def main() -> int:
    env_hint = os.environ.get("QJ_HUB_ENV_FILE", "").strip()
    if env_hint:
        _load_dotenv(Path(env_hint))
    settings = HubSettings.from_env()
    app = create_app(settings)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info", access_log=False, proxy_headers=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
