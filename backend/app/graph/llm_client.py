"""Provider-agnostic LLM client.

One switch: LLM_PROVIDER=openrouter|grok (default openrouter).

OpenRouter calls go through llm/client.mjs, which streams with @openrouter/sdk.
Grok calls go through the same module to https://api.x.ai/v1 chat completions.
Call sites pass messages; this module picks the vendor and the model.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_NODE_CLIENT = _REPO_ROOT / "llm" / "client.mjs"

OPENROUTER_MODEL = "baidu/ernie-5.5-flash-preview:free"
GROK_MODEL = "grok-4"

_SECRET_RE = re.compile(
    r"(sk-or-v1-[A-Za-z0-9]+|grok_[A-Za-z0-9_]+|Bearer\s+\S+)",
    re.IGNORECASE,
)

_last: Dict[str, Any] = {
    "provider": None,
    "model": None,
    "reasoning_tokens": None,
    "status": None,
    "error": None,
    "streamed": False,
}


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
    for name in ("OPENROUTER_API_KEY", "GROK_API_KEY", "XAI_API_KEY"):
        secret = os.environ.get(name) or ""
        if len(secret) > 8:
            out = out.replace(secret, "[REDACTED]")
    return _SECRET_RE.sub("[REDACTED]", out)


def active_provider() -> str:
    _load_env()
    provider = (os.getenv("LLM_PROVIDER") or "openrouter").strip().lower()
    if provider in ("grok", "xai", "x.ai"):
        return "grok"
    return "openrouter"


def resolve_model(requested: Optional[str] = None) -> str:
    """Provider default wins. A caller model is used only when it belongs to the active provider."""
    provider = active_provider()
    if provider == "grok":
        if requested and requested.startswith("grok-"):
            return requested
        return os.getenv("GROK_MODEL") or GROK_MODEL
    if requested and "/" in requested and requested != "nvidia/nemotron-3-super-120b-a12b:free":
        return requested
    return os.getenv("OPENROUTER_MODEL") or OPENROUTER_MODEL


def provider_configured() -> bool:
    _load_env()
    if active_provider() == "grok":
        return bool(os.getenv("GROK_API_KEY") or os.getenv("XAI_API_KEY"))
    return bool(os.getenv("OPENROUTER_API_KEY"))


def last_completion() -> Dict[str, Any]:
    return dict(_last)


def _remember(result: Dict[str, Any]) -> None:
    _last.clear()
    _last.update(
        {
            "provider": result.get("provider") or active_provider(),
            "model": result.get("model"),
            "reasoning_tokens": result.get("reasoning_tokens"),
            "status": result.get("status"),
            "error": redact(result.get("error")) if result.get("error") else None,
            "streamed": bool(result.get("streamed")),
        }
    )


def complete_chat(
    messages: List[Dict[str, Any]],
    model: Optional[str] = None,
    max_tokens: int = 600,
    timeout: float = 60,
    temperature: float = 0.3,
    response_format: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run one completion through llm/client.mjs. Returns content plus provider metadata."""
    _load_env()
    provider = active_provider()
    resolved = resolve_model(model)
    payload = {
        "messages": messages,
        "model": resolved,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "timeout_ms": int(max(5, timeout) * 1000),
        "response_format": response_format,
        # Keep reasoning small so the visible answer is not starved by reasoning tokens.
        "reasoning_effort": "low",
    }
    if not _NODE_CLIENT.is_file():
        result = {
            "content": "",
            "provider": provider,
            "model": resolved,
            "reasoning_tokens": None,
            "status": None,
            "error": f"LLM client missing at {_NODE_CLIENT}",
            "streamed": False,
        }
        _remember(result)
        return result

    try:
        proc = subprocess.run(
            ["node", str(_NODE_CLIENT)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=float(timeout) + 20,
            cwd=str(_NODE_CLIENT.parent),
            env=os.environ.copy(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        result = {
            "content": "",
            "provider": provider,
            "model": resolved,
            "reasoning_tokens": None,
            "status": None,
            "error": "LLM client timed out",
            "streamed": False,
        }
        _remember(result)
        logger.error("LLM client timed out provider=%s model=%s", provider, resolved)
        return result
    except Exception as exc:
        result = {
            "content": "",
            "provider": provider,
            "model": resolved,
            "reasoning_tokens": None,
            "status": None,
            "error": redact(str(exc)),
            "streamed": False,
        }
        _remember(result)
        logger.error("LLM client failed to start: %s", result["error"])
        return result

    stdout = (proc.stdout or "").strip()
    parsed: Optional[Dict[str, Any]] = None
    if stdout:
        try:
            parsed = json.loads(stdout)
        except json.JSONDecodeError:
            for line in reversed(stdout.splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    try:
                        parsed = json.loads(line)
                        break
                    except json.JSONDecodeError:
                        continue
    if not isinstance(parsed, dict):
        err = redact((proc.stderr or stdout or f"node exit {proc.returncode}")[:800])
        result = {
            "content": "",
            "provider": provider,
            "model": resolved,
            "reasoning_tokens": None,
            "status": None,
            "error": err,
            "streamed": False,
        }
        _remember(result)
        logger.error("LLM client returned non-JSON: %s", err)
        return result

    parsed["error"] = redact(parsed.get("error")) if parsed.get("error") else None
    parsed["provider"] = parsed.get("provider") or provider
    _remember(parsed)
    if parsed.get("error"):
        logger.error(
            "LLM %s %s failed status=%s: %s",
            parsed.get("provider"),
            parsed.get("model"),
            parsed.get("status"),
            parsed.get("error"),
        )
    else:
        logger.info(
            "LLM %s %s OK (%s chars, streamed=%s)",
            parsed.get("provider"),
            parsed.get("model"),
            len(parsed.get("content") or ""),
            parsed.get("streamed"),
        )
    return parsed
