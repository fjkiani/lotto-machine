"""
OpenRouter Multi-LLM Client
============================
Single entry point for all LLM calls in the graph pipeline.
Routes every role to the working OpenRouter model.

Transport is provider-agnostic (LLM_PROVIDER=gemini|openrouter|grok) via
backend.app.graph.llm_client. Gemini is the default and calls the
Generative Language API. OpenRouter still streams through @openrouter/sdk.
Grok still uses the xAI chat completions API. Call sites keep passing messages.
A per-call provider override and optional Gemini tier are forwarded to
llm_client.complete_chat.

Preferred free model: baidu/ernie-5.5-flash-preview:free
complete_chat rotates OPENROUTER_FREE_MODELS on 429/empty/5xx.
A legacy nvidia/nemotron-3-super-120b-a12b:free id is remapped there by resolve_model.
"""
import os
import json
import logging
import hashlib
import time
import re
from typing import Optional, Dict, Any

from backend.app.graph.llm_client import OPENROUTER_MODEL, OPENROUTER_FREE_MODELS

logger = logging.getLogger(__name__)

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1/chat/completions"

# Legacy id. llm_client.resolve_model remaps this exact string to OPENROUTER_MODEL.
NEMOTRON_MODEL = "nvidia/nemotron-3-super-120b-a12b:free"

# Re-export pool for callers that import from this module.
FREE_MODEL_POOL = OPENROUTER_FREE_MODELS

# Model role registry — OpenRouter fallback ids; Gemini routes by ROLE_TIER_REGISTRY.
MODEL_REGISTRY = {
    "macro":     OPENROUTER_MODEL,
    "flow":      OPENROUTER_MODEL,
    "regime":    OPENROUTER_MODEL,
    "synthesis": OPENROUTER_MODEL,
    "quick":     OPENROUTER_MODEL,
    "explain":   OPENROUTER_MODEL,
}

# Gemini tier routing by role: mid -> gemini-3.8-flash, top -> gemini-4-hydrogen.
ROLE_TIER_REGISTRY = {
    "macro":     "mid",
    "flow":      "mid",
    "regime":    "mid",
    "quick":     "mid",
    "explain":   "mid",
    "synthesis": "top",
    "top":       "top",
}

# In-memory response cache (prompt_hash → {content, expires})
_cache: Dict[str, Any] = {}
_CACHE_TTL = 600  # 10 minutes


def _cache_key(model: str, prompt: str, tier: Optional[str] = None) -> str:
    from backend.app.graph.llm_client import active_provider

    return hashlib.md5(f"{active_provider()}:{tier or 'mid'}:{model}:{prompt}".encode()).hexdigest()


def _dispatch_llm(
    messages: list,
    model: str,
    max_tokens: int,
    timeout: float,
    response_format: Optional[Dict] = None,
    provider: Optional[str] = None,
    tier: Optional[str] = None,
) -> Optional[str]:
    """Provider switch. Returns content string or None on failure."""
    from backend.app.graph.llm_client import complete_chat, provider_configured, active_provider

    if not provider_configured(provider):
        logger.warning("%s API key not set — LLM call skipped", active_provider(provider))
        return None
    result = complete_chat(
        messages=messages,
        model=model,
        max_tokens=max_tokens,
        timeout=timeout,
        response_format=response_format,
        provider=provider,
        tier=tier,
    )
    content = (result.get("content") or "").strip()
    if content and not result.get("error"):
        return content
    return None


def _openrouter_post(
    messages: list,
    model: str,
    max_tokens: int,
    timeout: int,
    response_format: Optional[Dict] = None,
    provider: Optional[str] = None,
    tier: Optional[str] = None,
) -> Optional[str]:
    """
    LLM completion for sync callers (oracle agents, explainer, savage LLM).
    Vendor comes from LLM_PROVIDER or the per-call provider override.
    """
    return _dispatch_llm(messages, model, max_tokens, timeout, response_format, provider, tier)


async def _openrouter_post_async(
    messages: list,
    model: str,
    max_tokens: int,
    timeout: float,
    response_format: Optional[Dict] = None,
    provider: Optional[str] = None,
    tier: Optional[str] = None,
) -> Optional[str]:
    """Async wrapper for FastAPI oracle / kill-chain briefing endpoints."""
    import asyncio

    return await asyncio.to_thread(
        _dispatch_llm,
        messages,
        model,
        max_tokens,
        timeout,
        response_format,
        provider,
        tier,
    )


def call_openrouter(
    prompt: str,
    role: str = "quick",
    model: Optional[str] = None,
    system: Optional[str] = None,
    max_tokens: int = 600,
    timeout: int = 15,
    use_cache: bool = True,
    provider: Optional[str] = None,
    tier: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Call the active LLM with automatic tier routing by role:
      - synthesis/top -> gemini-4-hydrogen (top-level reasoning)
      - macro/flow/regime/quick/explain -> gemini-3.8-flash (mid-level reasoning)
    Returns: {"content": str, "model": str, "tier": str, "source": str}
    """
    resolved_model = model or MODEL_REGISTRY.get(role, OPENROUTER_MODEL)
    resolved_tier = tier or ROLE_TIER_REGISTRY.get(role, "mid")

    # Cache check
    if use_cache:
        key = _cache_key(resolved_model, prompt, resolved_tier)
        cached = _cache.get(key)
        if cached and cached["expires"] > time.time():
            logger.debug(f"Cache hit for {resolved_model} ({resolved_tier})")
            return {**cached["data"], "source": "cache"}

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    content = _openrouter_post(
        messages,
        resolved_model,
        max_tokens,
        timeout,
        provider=provider,
        tier=resolved_tier,
    )
    if content:
        from backend.app.graph.llm_client import last_completion

        meta = last_completion()
        result = {
            "content": content,
            "model": meta.get("model") or resolved_model,
            "tier": meta.get("tier") or resolved_tier,
            "source": meta.get("provider") or "openrouter",
            "provider": meta.get("provider") or "openrouter",
            "reasoning_tokens": meta.get("reasoning_tokens"),
        }
        if use_cache:
            _cache[_cache_key(resolved_model, prompt, resolved_tier)] = {
                "data": result,
                "expires": time.time() + _CACHE_TTL,
            }
        return result

    from backend.app.graph.llm_client import last_completion

    meta = last_completion()
    return {
        "content": "",
        "model": meta.get("model") or "none",
        "source": "error",
        "provider": meta.get("provider"),
        "error": meta.get("error") or "LLM call failed",
    }


def extract_json(content: str) -> Optional[Dict]:
    """Extract JSON from LLM response, handling markdown code blocks."""
    content = re.sub(r"```(?:json)?\n?", "", content).strip()
    content = content.rstrip("`").strip()
    try:
        return json.loads(content)
    except Exception:
        match = re.search(r'\{.*\}', content, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except Exception:
                pass
    logger.warning("extract_json: could not parse JSON from LLM response")
    return None
