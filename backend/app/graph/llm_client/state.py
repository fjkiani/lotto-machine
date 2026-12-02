"""Last-completion memory + Google billing tripwire."""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from .constants import GEMINI_GEMMA_MODEL
from .env import redact
from .provider import active_provider

logger = logging.getLogger(__name__)

_last: Dict[str, Any] = {
    "provider": None,
    "model": None,
    "tier": None,
    "reasoning_tokens": None,
    "status": None,
    "error": None,
    "streamed": False,
}

# Process-level Google billing tripwire. One 402 (or billing-hard-fail) → skip mid/top/Gemma
# cascade for the rest of the process so analyze/decide don't burn tens of seconds.
_google_billing_dead: bool = False
_google_billing_dead_reason: Optional[str] = None


def google_billing_dead() -> bool:
    return bool(_google_billing_dead)


def mark_google_billing_dead(reason: Optional[str] = None, status: Optional[int] = None) -> None:
    global _google_billing_dead, _google_billing_dead_reason
    _google_billing_dead = True
    bit = reason or (f"HTTP {status}" if status else "billing depleted")
    _google_billing_dead_reason = redact(str(bit))[:240]
    logger.warning(
        "Google LLM billing-dead tripwire ON (status=%s) — skipping further Gemini/Gemma attempts this process",
        status,
    )


def clear_google_billing_dead() -> None:
    """Test/ops hook only — do not call from request paths."""
    global _google_billing_dead, _google_billing_dead_reason
    _google_billing_dead = False
    _google_billing_dead_reason = None


def _is_google_billing_error(status: Optional[int], error: Optional[str] = None) -> bool:
    if status == 402:
        return True
    err = (error or "").lower()
    if not err:
        return False
    return any(
        tok in err
        for tok in (
            "resource_exhausted",
            "billing",
            "quota exceeded",
            "payment required",
            "insufficient_credits",
            "consume generative language api prepaid tokens",
        )
    )


def _google_billing_short_circuit(model: Optional[str] = None) -> Dict[str, Any]:
    return {
        "content": "",
        "provider": "gemini",
        "model": model or GEMINI_GEMMA_MODEL,
        "reasoning_tokens": None,
        "status": 402,
        "error": _google_billing_dead_reason
        or "Google billing-dead tripwire — skipped Gemini/Gemma cascade",
        "streamed": False,
        "fallback_attempts": [],
        "fallback_used": False,
        "billing_short_circuit": True,
    }


def last_completion() -> Dict[str, Any]:
    return dict(_last)


def _remember(result: Dict[str, Any]) -> None:
    _last.clear()
    _last.update(
        {
            "provider": result.get("provider") or active_provider(),
            "model": result.get("model"),
            "tier": result.get("tier"),
            "reasoning_tokens": result.get("reasoning_tokens"),
            "status": result.get("status"),
            "error": redact(result.get("error")) if result.get("error") else None,
            "streamed": bool(result.get("streamed")),
        }
    )
