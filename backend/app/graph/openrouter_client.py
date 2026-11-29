"""
OpenRouter Multi-LLM Client
============================
Single entry point for all LLM calls in the graph pipeline.
Routes to the right free model based on role.

Transport is provider-agnostic (LLM_PROVIDER=openrouter|grok) via
backend.app.graph.llm_client. OpenRouter streams through @openrouter/sdk.
Grok uses the xAI chat completions API. Call sites keep passing messages.

Model assignments (verified available 2026-05-23):
  MACRO node      → nvidia/nemotron-3-super-120b-a12b:free  (120B MoE, strong reasoning)
  FLOW node       → nvidia/nemotron-3-super-120b-a12b:free  (120B — structured data)
  REGIME node     → nvidia/nemotron-3-super-120b-a12b:free  (fast classification)
  SYNTHESIS node  → nvidia/nemotron-3-super-120b-a12b:free  (MoE synthesis)
  QUICK / EXPLAIN → nvidia/nemotron-3-super-120b-a12b:free  (fast, free)
"""
import os
import json
import logging
import hashlib
import time
import re
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1/chat/completions"

# Primary model — NVIDIA Nemotron 3 Super 120B (free tier, OpenRouter)
NEMOTRON_MODEL = "nvidia/nemotron-3-super-120b-a12b:free"

# Model role registry — all roles route to Nemotron (free, 120B, strong reasoning)
MODEL_REGISTRY = {
    "macro":     NEMOTRON_MODEL,
    "flow":      NEMOTRON_MODEL,
    "regime":    NEMOTRON_MODEL,
    "synthesis": NEMOTRON_MODEL,
    "quick":     NEMOTRON_MODEL,
    "explain":   NEMOTRON_MODEL,
}

# In-memory response cache (prompt_hash → {content, expires})
_cache: Dict[str, Any] = {}
_CACHE_TTL = 600  # 10 minutes


def _cache_key(model: str, prompt: str) -> str:
    from backend.app.graph.llm_client import active_provider

    return hashlib.md5(f"{active_provider()}:{model}:{prompt}".encode()).hexdigest()


def _dispatch_llm(
    messages: list,
    model: str,
    max_tokens: int,
    timeout: float,
    response_format: Optional[Dict] = None,
) -> Optional[str]:
    """Provider switch. Returns content string or None on failure."""
    from backend.app.graph.llm_client import complete_chat, provider_configured, active_provider

    if not provider_configured():
        logger.warning("%s API key not set — LLM call skipped", active_provider())
        return None
    result = complete_chat(
        messages=messages,
        model=model,
        max_tokens=max_tokens,
        timeout=timeout,
        response_format=response_format,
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
) -> Optional[str]:
    """
    LLM completion for sync callers (oracle agents, explainer, savage LLM).
    Vendor comes from LLM_PROVIDER, not from this function name.
    """
    return _dispatch_llm(messages, model, max_tokens, timeout, response_format)


async def _openrouter_post_async(
    messages: list,
    model: str,
    max_tokens: int,
    timeout: float,
    response_format: Optional[Dict] = None,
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
    )


def call_openrouter(
    prompt: str,
    role: str = "quick",
    model: Optional[str] = None,
    system: Optional[str] = None,
    max_tokens: int = 600,
    timeout: int = 15,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """
    Call OpenRouter with automatic model selection by role.
    All roles route to nvidia/nemotron-3-super-120b-a12b:free.
    Returns: {"content": str, "model": str, "source": "openrouter"|"cache"|"error"}
    """
    resolved_model = model or MODEL_REGISTRY.get(role, NEMOTRON_MODEL)

    # Cache check
    if use_cache:
        key = _cache_key(resolved_model, prompt)
        cached = _cache.get(key)
        if cached and cached["expires"] > time.time():
            logger.debug(f"Cache hit for {resolved_model}")
            return {**cached["data"], "source": "cache"}

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    content = _openrouter_post(messages, resolved_model, max_tokens, timeout)
    if content:
        from backend.app.graph.llm_client import last_completion

        meta = last_completion()
        result = {
            "content": content,
            "model": meta.get("model") or resolved_model,
            "source": meta.get("provider") or "openrouter",
            "provider": meta.get("provider") or "openrouter",
            "reasoning_tokens": meta.get("reasoning_tokens"),
        }
        if use_cache:
            _cache[_cache_key(resolved_model, prompt)] = {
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
