"""OpenRouter / Grok node-client completions + free-pool rotation."""
from __future__ import annotations

import json
import logging
import os
import subprocess
from typing import Any, Dict, List, Optional

from .constants import OPENROUTER_MODEL, _NODE_CLIENT
from .env import redact
from .provider import openrouter_model_pool

logger = logging.getLogger(__name__)


def _node_complete_once(
    messages: List[Dict[str, Any]],
    model: str,
    max_tokens: int,
    timeout: float,
    temperature: float,
    response_format: Optional[Dict[str, Any]],
    provider: str,
) -> Dict[str, Any]:
    """One llm/client.mjs completion (OpenRouter or Grok). No free-pool rotation."""
    payload = {
        "messages": messages,
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "timeout_ms": int(max(5, timeout) * 1000),
        "response_format": response_format,
        # Keep reasoning small so the visible answer is not starved by reasoning tokens.
        "reasoning_effort": "low",
    }
    if not _NODE_CLIENT.is_file():
        return {
            "content": "",
            "provider": provider,
            "model": model,
            "reasoning_tokens": None,
            "status": None,
            "error": f"LLM client missing at {_NODE_CLIENT}",
            "streamed": False,
        }

    try:
        proc = subprocess.run(
            ["node", str(_NODE_CLIENT)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=float(timeout) + 20,
            cwd=str(_NODE_CLIENT.parent),
            env={**os.environ, "LLM_PROVIDER": provider},
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.error("LLM client timed out provider=%s model=%s", provider, model)
        return {
            "content": "",
            "provider": provider,
            "model": model,
            "reasoning_tokens": None,
            "status": None,
            "error": "LLM client timed out",
            "streamed": False,
        }
    except Exception as exc:
        err = redact(str(exc))
        logger.error("LLM client failed to start: %s", err)
        return {
            "content": "",
            "provider": provider,
            "model": model,
            "reasoning_tokens": None,
            "status": None,
            "error": err,
            "streamed": False,
        }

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
        logger.error("LLM client returned non-JSON: %s", err)
        return {
            "content": "",
            "provider": provider,
            "model": model,
            "reasoning_tokens": None,
            "status": None,
            "error": err,
            "streamed": False,
        }

    parsed["error"] = redact(parsed.get("error")) if parsed.get("error") else None
    parsed["provider"] = parsed.get("provider") or provider
    parsed["model"] = parsed.get("model") or model
    return parsed


def _openrouter_result_ok(result: Dict[str, Any]) -> bool:
    content = (result.get("content") or "").strip()
    if not content:
        return False
    if result.get("error"):
        return False
    status = result.get("status")
    if status is not None and int(status) >= 400:
        return False
    return True


def _openrouter_should_rotate(result: Dict[str, Any]) -> bool:
    """Rotate on 429/empty/5xx/no usable text. Stop on auth (401/403) — pool won't help."""
    if _openrouter_result_ok(result):
        return False
    status = result.get("status")
    try:
        code = int(status) if status is not None else None
    except (TypeError, ValueError):
        code = None
    if code in (401, 403):
        return False
    err = str(result.get("error") or "").lower()
    if "api key" in err and ("not set" in err or "not configured" in err):
        return False
    content = (result.get("content") or "").strip()
    if not content:
        return True
    if code in (429, 402) or (code is not None and code >= 500):
        return True
    if result.get("error"):
        return True
    return False


def _openrouter_complete_with_pool(
    messages: List[Dict[str, Any]],
    model: Optional[str],
    max_tokens: int,
    timeout: float,
    temperature: float,
    response_format: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Try preferred OpenRouter model then rotate through free pool on soft failures."""
    pool = openrouter_model_pool(model)
    attempts: List[Dict[str, Any]] = []
    last: Dict[str, Any] = {
        "content": "",
        "provider": "openrouter",
        "model": pool[0] if pool else OPENROUTER_MODEL,
        "reasoning_tokens": None,
        "status": None,
        "error": "No OpenRouter free models to try",
        "streamed": False,
        "fallback_attempts": attempts,
    }
    n = len(pool)
    per_timeout = float(timeout)
    if n > 1 and timeout > 30:
        per_timeout = max(15.0, float(timeout) / min(n, 4))

    for mid in pool:
        result = _node_complete_once(
            messages,
            mid,
            max_tokens,
            per_timeout,
            temperature,
            response_format,
            "openrouter",
        )
        ok = _openrouter_result_ok(result)
        attempts.append(
            {
                "model": result.get("model") or mid,
                "status": result.get("status"),
                "error": redact(str(result.get("error") or ""))[:240] or None,
                "content_chars": len((result.get("content") or "").strip()),
                "ok": ok,
            }
        )
        result["fallback_attempts"] = list(attempts)
        result["fallback_used"] = mid != pool[0]
        result["openrouter_pool"] = list(pool)
        last = result
        if ok:
            if result.get("fallback_used"):
                logger.info(
                    "LLM openrouter fallback OK model=%s after %s attempt(s)",
                    result.get("model"),
                    len(attempts),
                )
            return result
        if not _openrouter_should_rotate(result):
            logger.error(
                "LLM openrouter hard-fail model=%s status=%s — not rotating: %s",
                result.get("model"),
                result.get("status"),
                result.get("error"),
            )
            return result
        logger.warning(
            "LLM openrouter miss model=%s status=%s; trying next free model",
            result.get("model"),
            result.get("status"),
        )

    last["fallback_attempts"] = list(attempts)
    last["fallback_used"] = len(attempts) > 1
    last["openrouter_pool"] = list(pool)
    if not last.get("error"):
        last["error"] = "OpenRouter free pool exhausted with no usable content"
    return last
