"""Env loading and secret redaction."""
from __future__ import annotations

import os
from typing import Optional

from .constants import _REPO_ROOT, _SECRET_RE


def _load_env() -> None:
    """Fill missing process env from the repo .env. Never overrides, never prints values."""
    try:
        from dotenv import load_dotenv

        load_dotenv(_REPO_ROOT / ".env", override=False)
    except ImportError:
        env_path = _REPO_ROOT / ".env"
        if not env_path.is_file():
            return
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            if not key or key in os.environ:
                continue
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            os.environ[key] = val


def redact(text: Optional[str]) -> str:
    out = text or ""
    for name in (
        "OPENROUTER_API_KEY",
        "GROK_API_KEY",
        "XAI_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
    ):
        secret = os.environ.get(name) or ""
        if len(secret) > 8:
            out = out.replace(secret, "[REDACTED]")
    return _SECRET_RE.sub("[REDACTED]", out)
