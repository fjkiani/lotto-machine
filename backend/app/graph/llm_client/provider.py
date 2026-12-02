"""Provider/tier resolution and key presence checks."""
from __future__ import annotations

import os
from typing import List, Optional

from .constants import (
    GEMINI_DECISION_MODEL,
    GEMINI_GEMMA_MODEL,
    GEMINI_MID_MODEL,
    GEMINI_TOP_MODEL,
    GROK_MODEL,
    OPENROUTER_FREE_MODELS,
    OPENROUTER_MODEL,
)
from .env import _load_env


def _canon_provider(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    provider = value.strip().lower()
    if not provider:
        return None
    if provider in ("grok", "xai", "x.ai"):
        return "grok"
    if provider in ("gemini", "google", "google-gemini", "google_genai"):
        return "gemini"
    if provider in ("openrouter", "or"):
        return "openrouter"
    return None


def _canon_tier(value: Optional[str]) -> str:
    tier = (value or "mid").strip().lower()
    if tier in ("decision", "decide", "fast", "gate", "t0", "tier0"):
        return "decision"
    if tier in ("cascade", "auto", "routed", "router", "edge"):
        return "cascade"
    if tier in ("top", "high", "hydrogen", "high-stakes", "t2", "tier2"):
        return "top"
    if tier in ("gemma", "backup", "google-backup"):
        return "gemma"
    return "mid"


def active_provider(override: Optional[str] = None) -> str:
    _load_env()
    if override is not None and str(override).strip():
        return _canon_provider(str(override)) or "gemini"
    return _canon_provider(os.getenv("LLM_PROVIDER")) or "gemini"


def _strip_model(name: str) -> str:
    short = (name or "").strip()
    if short.startswith("models/"):
        short = short[len("models/") :]
    if ":" in short:
        short = short.split(":", 1)[0]
    return short


def _resource_model(name: str) -> str:
    short = _strip_model(name)
    if not short:
        return ""
    if short.startswith("models/"):
        return short
    return "models/" + short


def _is_gemini_model(name: Optional[str]) -> bool:
    short = _strip_model(name or "").lower()
    return (
        short.startswith("gemini-")
        or short.startswith("gemma-")
        or "hydrogen" in short
        or "decision" in short
    )


def _gemini_api_key() -> str:
    _load_env()
    return (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()


def resolve_gemma_model() -> str:
    """Gemma backup on the same Generative Language API (env override wins)."""
    _load_env()
    override = (
        os.getenv("GEMINI_MODEL_GEMMA") or os.getenv("GOOGLE_GEMMA_MODEL") or ""
    ).strip()
    return _resource_model(override or GEMINI_GEMMA_MODEL)


def _parse_openrouter_free_models_env() -> List[str]:
    """CSV env OPENROUTER_FREE_MODELS overrides the baked free pool (empty → default list)."""
    raw = (os.getenv("OPENROUTER_FREE_MODELS") or "").strip()
    if not raw:
        return list(OPENROUTER_FREE_MODELS)
    out: List[str] = []
    seen: set = set()
    for part in raw.split(","):
        mid = part.strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        out.append(mid)
    return out or list(OPENROUTER_FREE_MODELS)


def resolve_openrouter_model(requested: Optional[str] = None) -> str:
    """Preferred OpenRouter id: caller model (non-legacy) → OPENROUTER_MODEL env → constant."""
    if requested and "/" in requested and requested != "nvidia/nemotron-3-super-120b-a12b:free":
        return requested.strip()
    return (os.getenv("OPENROUTER_MODEL") or OPENROUTER_MODEL).strip() or OPENROUTER_MODEL


def openrouter_model_pool(requested: Optional[str] = None) -> List[str]:
    """Ordered unique free models: preferred first, then OPENROUTER_FREE_MODELS (env CSV ok)."""
    preferred = resolve_openrouter_model(requested)
    pool = _parse_openrouter_free_models_env()
    ordered: List[str] = []
    seen: set = set()
    for mid in [preferred, *pool]:
        name = (mid or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        ordered.append(name)
    return ordered or [OPENROUTER_MODEL]


def resolve_model(
    requested: Optional[str] = None,
    provider: Optional[str] = None,
    tier: Optional[str] = None,
) -> str:
    """Provider default wins. A caller model is used only when it belongs to the active provider."""
    chosen = active_provider(provider)
    if chosen == "gemini":
        chosen_tier = _canon_tier(tier) if tier else None
        if chosen_tier == "decision":
            override = (os.getenv("GEMINI_MODEL_DECISION") or "").strip()
            return _resource_model(override or GEMINI_DECISION_MODEL)
        if chosen_tier == "top":
            override = (os.getenv("GEMINI_MODEL_TOP") or "").strip()
            return _resource_model(override or GEMINI_TOP_MODEL)
        if chosen_tier in ("gemma", "backup"):
            return resolve_gemma_model()
        if chosen_tier == "mid":
            override = (os.getenv("GEMINI_MODEL_MID") or "").strip()
            return _resource_model(override or GEMINI_MID_MODEL)
        if requested and _is_gemini_model(requested):
            return _resource_model(requested)
        override = (os.getenv("GEMINI_MODEL_MID") or "").strip()
        return _resource_model(override or GEMINI_MID_MODEL)
    if chosen == "grok":
        if requested and requested.startswith("grok-"):
            return requested
        return os.getenv("GROK_MODEL") or GROK_MODEL
    return resolve_openrouter_model(requested)


def provider_configured(override: Optional[str] = None) -> bool:
    _load_env()
    chosen = active_provider(override)
    if chosen == "grok":
        return bool(os.getenv("GROK_API_KEY") or os.getenv("XAI_API_KEY"))
    if chosen == "gemini":
        return bool(_gemini_api_key())
    return bool(os.getenv("OPENROUTER_API_KEY"))
