"""Provider-agnostic LLM client package.

One switch: LLM_PROVIDER=gemini|openrouter|grok (default gemini).
A call can override that with provider="gemini", "openrouter", or "grok".

Gemini calls the official Generative Language API
(generativelanguage.googleapis.com) with the x-goog-api-key header.
AQ. authorization keys are never sent as Authorization: Bearer.
Tiers + Google backup:
  decision -> gemini-decision-1  (POST /v1beta/decisions, calibrated buy/sell & routing, 0 output tokens)
  mid      -> gemini-3.8-flash   (mid-level reasoning)
  top      -> gemini-4-hydrogen  (top-level synthesis & high-stakes reasoning)
  gemma    -> gemma-4-31b-it    (same API root / x-goog-api-key; last Google generateContent backup)
  cascade  -> decision-1 -> flash 3.8 -> hydrogen 4 escalation router
Google generateContent fallback (inside provider=gemini, before OpenRouter/Grok):
  requested tier model -> other Gemini tiers -> Gemma -> then abandon Google.
OpenRouter still streams through llm/client.mjs (@openrouter/sdk).
Grok still uses that module against https://api.x.ai/v1 chat completions.

Agent leash: Gemini mid (+ Gemma backup via complete_chat), then OpenRouter free pool:
  python -m backend.app.graph.llm_client leash
  stdin is the claim. stdout is one JSON object with verdict PASS or FAIL.
OpenRouter free rotation: OPENROUTER_MODEL preferred, then OPENROUTER_FREE_MODELS
(env CSV override) on 429 / empty content / 5xx before giving up.
"""

from __future__ import annotations

from .constants import (
    GEMINI_API_ROOT,
    GEMINI_DECISION_MODEL,
    GEMINI_DECISIONS_URL,
    GEMINI_GEMMA_MODEL,
    GEMINI_MID_MODEL,
    GEMINI_TOP_MODEL,
    GROK_MODEL,
    OPENROUTER_FREE_MODELS,
    OPENROUTER_MODEL,
    _NODE_CLIENT,
    _REPO_ROOT,
    _SECRET_RE,
)
from .env import _load_env, redact
from .provider import (
    _canon_provider,
    _canon_tier,
    _gemini_api_key,
    _is_gemini_model,
    _parse_openrouter_free_models_env,
    _resource_model,
    _strip_model,
    active_provider,
    openrouter_model_pool,
    provider_configured,
    resolve_gemma_model,
    resolve_model,
    resolve_openrouter_model,
)
from . import state as _state
from .state import (
    _google_billing_short_circuit,
    _is_google_billing_error,
    _last,
    _remember,
    clear_google_billing_dead,
    google_billing_dead,
    last_completion,
    mark_google_billing_dead,
)
from .gemini import (
    _DEFAULT_TRADE_QUESTIONS,
    _gemini_complete,
    _gemini_complete_with_fallback,
    _gemini_result_ok,
    _google_generate_fallback_chain,
    gemini_decide,
)
from .openrouter_pool import (
    _node_complete_once,
    _openrouter_complete_with_pool,
    _openrouter_result_ok,
    _openrouter_should_rotate,
)
from .decide import _DECISION_SYSTEM, _parse_decision, decide_buy_sell
from .complete import complete_chat
from .leash import _LEASH_SYSTEM, _parse_leash_verdict, agent_leash

__all__ = [
    "OPENROUTER_MODEL",
    "OPENROUTER_FREE_MODELS",
    "GROK_MODEL",
    "GEMINI_DECISION_MODEL",
    "GEMINI_MID_MODEL",
    "GEMINI_TOP_MODEL",
    "GEMINI_GEMMA_MODEL",
    "GEMINI_API_ROOT",
    "GEMINI_DECISIONS_URL",
    "google_billing_dead",
    "mark_google_billing_dead",
    "clear_google_billing_dead",
    "redact",
    "active_provider",
    "resolve_gemma_model",
    "resolve_openrouter_model",
    "openrouter_model_pool",
    "resolve_model",
    "provider_configured",
    "last_completion",
    "gemini_decide",
    "decide_buy_sell",
    "complete_chat",
    "agent_leash",
    "_DECISION_SYSTEM",
    "_parse_decision",
    "_gemini_complete",
    "_gemini_complete_with_fallback",
    "_load_env",
    "_remember",
]


def __getattr__(name: str):
    """Forward mutable tripwire scalars so `llm_client._google_billing_dead` stays live."""
    if name in ("_google_billing_dead", "_google_billing_dead_reason"):
        return getattr(_state, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
