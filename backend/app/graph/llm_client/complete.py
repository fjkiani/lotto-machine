"""Provider-agnostic complete_chat entrypoint."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from .env import _load_env
from .provider import _canon_tier, active_provider, resolve_model
from .state import _remember

logger = logging.getLogger(__name__)


def complete_chat(
    messages: List[Dict[str, Any]],
    model: Optional[str] = None,
    max_tokens: int = 600,
    timeout: float = 60,
    temperature: float = 0.3,
    response_format: Optional[Dict[str, Any]] = None,
    provider: Optional[str] = None,
    tier: Optional[str] = None,
) -> Dict[str, Any]:
    """Run one completion. Gemini uses the Generative Language API. Other providers use llm/client.mjs.

    For provider=gemini: requested tier -> other Gemini tiers -> Gemma (same API), then return
    failure so callers (ZO analyze / agent_leash) can fall through to OpenRouter/Grok.
    For provider=openrouter: preferred model then OPENROUTER_FREE_MODELS rotation on 429/empty/5xx.
    """
    # Late-bind Google/OpenRouter helpers so package-level monkeypatches stick.
    from backend.app.graph import llm_client as _pkg

    _load_env()
    provider = active_provider(provider)
    resolved = resolve_model(model, provider=provider, tier=tier if provider == "gemini" else None)
    if provider == "gemini":
        gem_tier = _canon_tier(tier) if tier else "mid"
        result = _pkg._gemini_complete_with_fallback(
            messages,
            resolved,
            max_tokens,
            timeout,
            temperature,
            response_format,
            tier=gem_tier,
        )
        result["tier"] = gem_tier
        _remember(result)
        if result.get("error"):
            logger.error(
                "LLM gemini %s failed status=%s after %s Google attempt(s): %s",
                result.get("model"),
                result.get("status"),
                len(result.get("fallback_attempts") or []),
                result.get("error"),
            )
        else:
            logger.info(
                "LLM gemini %s OK (%s chars, fallback_used=%s)",
                result.get("model"),
                len(result.get("content") or ""),
                result.get("fallback_used"),
            )
        return result

    if provider == "openrouter":
        result = _pkg._openrouter_complete_with_pool(
            messages,
            model,
            max_tokens,
            timeout,
            temperature,
            response_format,
        )
        _remember(result)
        if result.get("error") and not (result.get("content") or "").strip():
            logger.error(
                "LLM openrouter %s failed status=%s after %s pool attempt(s): %s",
                result.get("model"),
                result.get("status"),
                len(result.get("fallback_attempts") or []),
                result.get("error"),
            )
        else:
            logger.info(
                "LLM openrouter %s OK (%s chars, fallback_used=%s, pool_tries=%s)",
                result.get("model"),
                len(result.get("content") or ""),
                result.get("fallback_used"),
                len(result.get("fallback_attempts") or []),
            )
        return result

    # Grok (and any other node-backed provider): single shot, no free pool.
    result = _pkg._node_complete_once(
        messages,
        resolved,
        max_tokens,
        timeout,
        temperature,
        response_format,
        provider,
    )
    _remember(result)
    if result.get("error"):
        logger.error(
            "LLM %s %s failed status=%s: %s",
            result.get("provider"),
            result.get("model"),
            result.get("status"),
            result.get("error"),
        )
    else:
        logger.info(
            "LLM %s %s OK (%s chars, streamed=%s)",
            result.get("provider"),
            result.get("model"),
            len(result.get("content") or ""),
            result.get("streamed"),
        )
    return result
