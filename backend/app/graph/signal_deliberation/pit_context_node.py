"""PIT context hydration + hard short-circuit kills for the deliberation graph."""

from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, List, Optional

from backend.app.graph.signal_deliberation.state import (  # noqa: F401
    DIRECTIONAL_ACTIONS,
    PASSTHROUGH_ACTIONS,
    VERDICT_KILLED,
    SignalDeliberationState,
)

PAYWALL_TOKEN = "PAYWALL_FALLBACK"
MAX_STALE_AGE_SECONDS = 14400.0
MACRO_TAINT_ENV_KEYS = ("MANUAL_OIL_PRICE", "HORMUZ_BLOCKED", "MACRO_GEOPOLITICAL_HIGH")
HYDRATION_BUDGET_SECONDS = 1.5
# Bound to id/slug tokens only — never prose title/description substrings.
SMOKE_ID_RE = re.compile(r"(?:^|[^a-z0-9])(smoke|test|dummy|fake|mock)-")


def _as_float(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _candidate_text_fields(candidate: Dict[str, Any]) -> List[str]:
    fields: List[str] = []
    for key in ("id", "slug", "title", "description"):
        val = candidate.get(key)
        if isinstance(val, str):
            fields.append(val)
    warnings = candidate.get("warnings")
    if isinstance(warnings, (list, tuple)):
        fields.extend(str(w) for w in warnings)
    elif isinstance(warnings, str):
        fields.append(warnings)
    return fields


def _is_smoke_candidate(candidate: Dict[str, Any]) -> bool:
    """Match smoke/test prefixes on id/slug only; SMOKE_TEST token in warnings."""
    for key in ("id", "slug"):
        val = candidate.get(key)
        if isinstance(val, str) and SMOKE_ID_RE.search(val.lower()):
            return True
    warnings = candidate.get("warnings")
    warn_items: List[str] = []
    if isinstance(warnings, (list, tuple)):
        warn_items = [str(w) for w in warnings]
    elif isinstance(warnings, str):
        warn_items = [warnings]
    for w in warn_items:
        if "SMOKE_TEST" in w.upper().replace(" ", "_"):
            return True
        tokens = re.split(r"[^A-Za-z0-9_]+", w.upper())
        if "SMOKE_TEST" in tokens:
            return True
    return False


def _is_paywall_fallback(candidate: Dict[str, Any]) -> bool:
    for text in _candidate_text_fields(candidate):
        if PAYWALL_TOKEN in text.upper():
            return True
    return False


def _is_stale_directional(candidate: Dict[str, Any]) -> bool:
    if candidate.get("action") not in DIRECTIONAL_ACTIONS:
        return False
    age = candidate.get("signal_age_seconds")
    try:
        age_val = float(age) if age is not None else None
    except (TypeError, ValueError):
        age_val = None
    return bool(candidate.get("stale") is True and age_val is not None and age_val > MAX_STALE_AGE_SECONDS)


def _hydrate_pit_context(candidate: Dict[str, Any]) -> Dict[str, Any]:
    """Best-effort parallel hydration, <=1.5s total, never crashes offline."""
    symbol = str(candidate.get("symbol") or "SPY").upper()
    ctx: Dict[str, Any] = {"symbol": symbol}

    def _walls() -> None:
        try:
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient

            client = StockgridClient(cache_ttl=300)
            wall = client.get_option_walls_today(symbol)
            if wall is not None:
                ctx["call_wall"] = getattr(wall, "call_wall", None)
                ctx["put_wall"] = getattr(wall, "put_wall", None)
                spot = getattr(wall, "current_price", None) or getattr(wall, "underlying_price", None)
                if spot is not None:
                    ctx.setdefault("spot_price", spot)
        except Exception:
            pass

    def _vol() -> None:
        try:
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient

            client = StockgridClient(cache_ttl=300)
            regime = client.get_volatility_regime()
            if isinstance(regime, dict):
                for key in ("vix", "vix3m", "vix_backwardation", "gex_regime", "wall_status"):
                    if key in regime:
                        ctx[key] = regime[key]
        except Exception:
            pass

    def _kill_chain() -> None:
        try:
            from backend.app.signals.canonical_state import load_latest_kill_chain_for_inject

            inject = load_latest_kill_chain_for_inject(max_age_sec=300.0)
            if isinstance(inject, dict):
                ctx.setdefault("kill_chain", inject)
                if "kill_chain_confluence" in inject:
                    ctx["kill_chain_confluence"] = inject["kill_chain_confluence"]
        except Exception:
            pass

    def _macro() -> None:
        try:
            from backend.app.signals.credit_cascade_monitor import compute_credit_cascade_telemetry

            snap = compute_credit_cascade_telemetry(allow_network=False)
            if isinstance(snap, dict):
                for key in ("c059_macro_gate_pass", "ret1_pct", "vix", "vix3m", "as_of_day"):
                    if key in snap:
                        ctx.setdefault(key, snap[key])
        except Exception:
            pass

    import threading

    threads = [threading.Thread(target=fn, daemon=True) for fn in (_walls, _vol, _kill_chain, _macro)]
    deadline = time.monotonic() + HYDRATION_BUDGET_SECONDS
    # True parallel: start ALL workers before any join.
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=max(0.05, deadline - time.monotonic()))
    return ctx


def _heal_wall_invariant(ctx: Dict[str, Any]) -> None:
    call_wall = ctx.get("call_wall")
    put_wall = ctx.get("put_wall")
    if call_wall is None or put_wall is None:
        return
    try:
        call_val, put_val = float(call_wall), float(put_wall)
    except (TypeError, ValueError):
        return
    if call_val < put_val:
        ctx["call_wall"], ctx["put_wall"] = put_val, call_val
        ctx["walls_healed"] = True
    spot = ctx.get("spot_price")
    if spot is not None:
        try:
            spot_val = float(spot)
        except (TypeError, ValueError):
            return
        ctx["pts_above_call_wall"] = spot_val - float(ctx.get("call_wall") or 0.0)
        ctx["pts_below_put_wall"] = float(ctx.get("put_wall") or 0.0) - spot_val


def _ensure_spot_from_candidate(candidate: Dict[str, Any], ctx: Dict[str, Any]) -> None:
    """Fallback spot_price from candidate prices so wall-break logic still fires."""
    if ctx.get("spot_price") is not None:
        return
    for key in ("current_price", "spot_price", "entry_price"):
        val = _as_float(candidate.get(key))
        if val is not None and val > 0:
            ctx["spot_price"] = val
            return


def _synthesize_oracle_levels(candidate: Dict[str, Any], ctx: Dict[str, Any]) -> None:
    """Oracle-only wall-bounded reference brackets when order-ticket levels are missing.

    Non-Oracle sources keep strict FATAL_GEOMETRY_INVALID_LEVELS when levels are absent.
    """
    source = str(candidate.get("source") or "").lower()
    if source != "oracle":
        return
    entry = _as_float(candidate.get("entry_price"))
    stop = _as_float(candidate.get("stop_price"))
    target = _as_float(candidate.get("target_price"))
    if entry is not None and stop is not None and target is not None:
        return
    spot = _as_float(ctx.get("spot_price"))
    if spot is None or spot <= 0:
        return
    action = str(candidate.get("action") or "").upper()
    call_wall = _as_float(ctx.get("call_wall"))
    put_wall = _as_float(ctx.get("put_wall"))

    if action == "LONG":
        synth_entry = spot if entry is None else entry
        if stop is None:
            if put_wall is not None and (spot * 0.985 <= put_wall < spot * 0.999):
                synth_stop = put_wall
            else:
                synth_stop = round(spot * 0.995, 4)
        else:
            synth_stop = stop
        if target is None:
            if call_wall is not None and call_wall > spot * 1.002:
                synth_target = call_wall
            else:
                synth_target = round(spot * 1.009, 4)
        else:
            synth_target = target
    elif action == "SHORT":
        synth_entry = spot if entry is None else entry
        if stop is None:
            if call_wall is not None and (spot * 1.001 < call_wall <= spot * 1.015):
                synth_stop = call_wall
            else:
                synth_stop = round(spot * 1.005, 4)
        else:
            synth_stop = stop
        if target is None:
            if put_wall is not None and put_wall < spot * 0.998:
                synth_target = put_wall
            else:
                synth_target = round(spot * 0.991, 4)
        else:
            synth_target = target
    else:
        return

    candidate["entry_price"] = float(synth_entry)
    candidate["stop_price"] = float(synth_stop)
    candidate["target_price"] = float(synth_target)
    candidate["levels_synthesized_from_walls"] = True


def _normalize_candidate(candidate: Dict[str, Any]) -> Dict[str, Any]:
    norm = dict(candidate or {})
    action = str(norm.get("action") or norm.get("type") or "").upper()
    norm["action"] = action
    conf = norm.get("confidence")
    try:
        conf_val = float(conf)
    except (TypeError, ValueError):
        conf_val = 0.0
    if 0.0 < conf_val <= 1.0:
        conf_val *= 100.0
    norm["confidence"] = max(0.0, min(100.0, conf_val))
    norm["symbol"] = str(norm.get("symbol") or norm.get("ticker") or "").upper()
    for key in ("entry_price", "stop_price", "target_price"):
        try:
            norm[key] = float(norm[key]) if norm.get(key) is not None else None
        except (TypeError, ValueError):
            norm[key] = None
    return norm


def pit_context_node(state: SignalDeliberationState) -> Dict[str, Any]:
    """Normalize the candidate, apply hard kills, and hydrate PIT context."""
    started = time.monotonic()
    candidate = _normalize_candidate(state.get("candidate") or {})
    action = candidate.get("action")
    audit: List[Dict[str, Any]] = [
        {"node": "pit_context", "ts": time.time(), "action": action, "symbol": candidate.get("symbol")}
    ]
    updates: Dict[str, Any] = {"candidate": candidate, "audit_trail": audit}
    kill_reasons: List[str] = []

    if action in PASSTHROUGH_ACTIONS:
        updates["short_circuit_verdict"] = "DOWNGRADE_WATCH"
        updates["pit_context"] = dict(state.get("pit_context") or {})
        updates["node_timings_ms"] = {"pit_context": (time.monotonic() - started) * 1000.0}
        return updates

    if _is_smoke_candidate(candidate):
        kill_reasons.append("SMOKE_TEST_SLUG")
    if _is_paywall_fallback(candidate):
        kill_reasons.append("PAYWALL_FALLBACK")
    if _is_stale_directional(candidate):
        kill_reasons.append("STALE_SIGNAL_AGE")

    override = state.get("pit_context")
    ctx: Dict[str, Any] = dict(override) if isinstance(override, dict) and override else _hydrate_pit_context(candidate)
    _ensure_spot_from_candidate(candidate, ctx)
    _heal_wall_invariant(ctx)
    _synthesize_oracle_levels(candidate, ctx)
    updates["candidate"] = candidate
    ctx["manual_macro_env_tainted"] = any(os.getenv(k) for k in MACRO_TAINT_ENV_KEYS)
    updates["pit_context"] = ctx

    if kill_reasons:
        updates["kill_reasons"] = kill_reasons
        updates["short_circuit_verdict"] = VERDICT_KILLED
        audit.append({"node": "pit_context", "short_circuit": VERDICT_KILLED, "reasons": kill_reasons})
    updates["node_timings_ms"] = {"pit_context": (time.monotonic() - started) * 1000.0}
    return updates
