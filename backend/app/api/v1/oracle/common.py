"""Shared oracle helpers: LLM meta, cache, regime gate."""
import os
import logging
from typing import Optional

from backend.app.graph.llm_client import active_provider, last_completion
from .models import OracleRequest

logger = logging.getLogger(__name__)

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")

def _llm_fields() -> dict:
    """Provider proof attached to oracle responses. Values come from the last completion."""
    meta = last_completion()
    return {
        "provider": meta.get("provider") or active_provider(),
        "model": meta.get("model"),
        "tier": meta.get("tier"),
    }


# ── In-memory oracle cache (hash → {result, cached_until}) ────────────────────
_oracle_cache: dict = {}
CACHE_TTL_SECONDS = 600  # 10 minutes max age
_event_oracle_cache: dict = {}

def _kill_count_from_request(req: OracleRequest) -> int:
    kc = int(req.regime_kill_count or 0)
    if kc > 0:
        return kc
    snap = req.kill_chain_snapshot
    if snap and snap.verdict in ("WAR_VETO", "SOFT_VETO", "VETO"):
        return max(kc, 3)
    return kc


def _apply_regime_gate_to_oracle_response(
    payload: dict,
    symbol: str,
    action: str,
    kill_count: int = 0,
) -> dict:
    """Attach regime_gate; downgrade LONG/SHORT to WATCH on veto or triple_kill."""
    action_up = (action or "").strip().upper()
    if action_up not in ("LONG", "SHORT"):
        return payload

    try:
        from backend.app.signals.high_vix_regime_engine import vet_proposed_trade

        vet = vet_proposed_trade(
            symbol=(symbol or "SPY").upper(),
            proposed_action=action_up,
            kill_count=kill_count,
            include_gemini_decision=False,
        )
    except Exception as exc:
        logger.warning("regime gate unavailable: %s", exc)
        payload["regime_gate"] = {
            "approved": False,
            "veto": None,
            "sizing": None,
            "active_signals": [],
            "evidence_tier": "UNKNOWN",
            "error": str(exc),
        }
        return payload

    veto = vet.get("veto")
    sizing = vet.get("sizing") or {}
    payload["regime_gate"] = {
        "approved": bool(vet.get("approved")),
        "veto": veto,
        "sizing": sizing,
        "active_signals": vet.get("active_signals") or [],
        "evidence_tier": vet.get("evidence_tier") or "VALIDATED_LEAD_OOS_PENDING",
    }

    regime_veto_types = ("CRASH_SHORT_VETO", "H2_SHORT_RIP_KILLED_ROUND4")
    vetoed = (
        not vet.get("approved")
        or sizing.get("triple_kill")
        or (veto or {}).get("veto_type") in regime_veto_types
    )
    if vetoed:
        payload["vetoed_original_action"] = action_up
        payload["action"] = "WATCH"
        if isinstance(payload.get("decision"), dict):
            payload["decision"]["action"] = "WATCH"
    return payload

