"""GET /signals and /signals/master aggregate routes."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, Query

from backend.app.core.dependencies import get_monitor_bridge
from backend.app.integrations.unified_monitor_bridge import MonitorBridge
from backend.app.signals.kill_chain import compute_kill_chain
from backend.app.signals.canonical_state import (
    _confidence_is_master,
    load_latest_kill_chain_for_inject,
    load_recent_oracle_signals,
    oracle_signal_cache_bump,
)
from backend.app.signals.sources.morning_brief_source import fetch_morning_brief_signals
from backend.app.signals.sources.synthesis_source import (
    fetch_synthesis_master,
    prepend_synthesis,
)

from backend.app.graph.signal_deliberation import gate_signals_through_brutal_graph

from .router import router
from .common import (
    KC_TIMEOUT,
    REGIME_TIMEOUT,
    SIGNALS_CACHE_TTL,
    _cache_lock,
    _finalize_signals_payload,
    _inject_kill_chain,
    _parallel_fetch_sources,
    _safe_fetch,
    _safe_fetch_value,
    _signals_cache,
)

logger = logging.getLogger(__name__)

@router.get("/signals")
def get_signals(
    master_only: bool = Query(False, description="Only return master signals (75%+ confidence)"),
    symbol: Optional[str] = Query(None, description="Filter by symbol"),
    signal_type: Optional[str] = Query(None, description="Filter by signal type"),
    monitor_bridge: MonitorBridge = Depends(get_monitor_bridge),
):
    """Aggregate signals from all live sources. No hardcoded signals."""
    try:
        # ── Cache check ───────────────────────────────────────────────
        cache_key = f"{symbol}:{signal_type}:{master_only}:{oracle_signal_cache_bump()}"
        with _cache_lock:
            entry = _signals_cache.get(cache_key)
            if entry and time.time() < entry["expires"]:
                logger.debug(f"signals cache HIT ({cache_key})")
                data = entry["data"]
                _finalize_signals_payload(data)
                return data

        all_signals: List[dict] = []

        # LAYER 0 — REGIME GATE (runs BEFORE any source; time-boxed)
        def _regime_gate():
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
            return StockgridClient(cache_ttl=300).get_volatility_regime()

        regime = _safe_fetch_value(
            "RegimeGate",
            _regime_gate,
            timeout=REGIME_TIMEOUT,
            default={"current_regime": 1},
        )
        regime_tier = int((regime or {}).get("current_regime", 1))

        if regime_tier >= 4:
            veto_out = {
                "signals": [],
                "count": 0,
                "master_count": 0,
                "regime_tier": regime_tier,
                "regime_veto": True,
                "reason": "REGIME VETO: Tier 4 extreme volatility — all signals suppressed",
                "timestamp": datetime.utcnow().isoformat(),
            }
            _finalize_signals_payload(veto_out)
            return veto_out

        allowed_directions = ["LONG", "SHORT", "WATCH", "AVOID"]
        if regime_tier >= 3:
            allowed_directions = ["SHORT", "WATCH", "AVOID"]

        # Sources 1–3 in parallel (same total budget ≈ max of three, not sum)
        monitor = monitor_bridge.monitor if monitor_bridge else None
        all_signals += _parallel_fetch_sources(
            monitor, symbol, signal_type, master_only, regime_tier
        )

        # Source 4: Morning Brief fallback (only when the other sources are dry)
        if not all_signals:
            all_signals += _safe_fetch("MorningBrief", lambda: fetch_morning_brief_signals(symbol=symbol))

        # REGIME ENFORCEMENT — suppress disallowed directions
        for sig in all_signals:
            sig["regime_tier"] = regime_tier
            if sig.get("action") not in allowed_directions:
                original = sig["action"]
                sig["action"] = "WATCH"
                if "warnings" not in sig or not isinstance(sig["warnings"], list):
                    sig["warnings"] = []
                sig["warnings"].append(
                    f"⚠️ Tier {regime_tier} regime suppressed {original} → WATCH"
                )
            # Tier 3 confidence gate: LONGs require confidence >= 60
            if regime_tier >= 3 and sig.get("action") == "LONG" and sig.get("confidence", 0) < 60:
                sig["action"] = "WATCH"
                sig.setdefault("warnings", []).append(
                    f"⚠️ Tier {regime_tier}: LONG requires confidence ≥ 60, got {sig.get('confidence')}"
                )

        try:
            oracle_sigs = load_recent_oracle_signals(max_age_hours=4)
            if symbol:
                sym_u = symbol.strip().upper()
                oracle_sigs = [
                    o for o in oracle_sigs if o.get("symbol", "SPY").upper() == sym_u
                ]
            all_signals.extend(oracle_sigs)
        except Exception as exc:
            logger.warning("Oracle signal bridge failed: %s", exc)

        # Kill Chain: confidence modifier + direction annotation (no new signals)
        kc = _safe_fetch_value(
            "KillChain",
            lambda: compute_kill_chain(),
            timeout=KC_TIMEOUT,
            default=None,
        )
        if not kc:
            kc = load_latest_kill_chain_for_inject(max_age_sec=120.0)
            if kc:
                logger.warning("Kill chain live compute unavailable — using canonical SQLite snapshot")
        if kc:
            all_signals = _inject_kill_chain(all_signals, kc)
            if os.getenv("KILL_CHAIN_SCORE_DEBUG"):
                # Must match PRE_INJECT_SCORE from compute_kill_chain (same kc object) — Bug 4 seal
                logger.info(
                    "POST_INJECT_SCORE: %s %s",
                    kc.get("score"),
                    kc.get("verdict"),
                )
        else:
            logger.warning("Kill chain returned None/timed out — signals pass without KC modifier")

        # After KC inject (may cap confidence), re-derive master flags.
        # ORACLE: use Groq/raw scale via confidence_raw — not post-inject display confidence.
        for sig in all_signals:
            c_disp = sig.get("confidence")
            try:
                c_int = int(c_disp) if c_disp is not None else 0
            except (TypeError, ValueError):
                c_int = 0
            if str(sig.get("source") or "").upper() == "ORACLE":
                try:
                    raw_f = float(sig.get("confidence_raw", c_disp) or 0)
                except (TypeError, ValueError):
                    raw_f = 0.0
                sig["is_master"] = _confidence_is_master(raw_f)
            else:
                sig["is_master"] = bool(c_int >= 75)
            sig["is_primary"] = sig["is_master"]

        # Signal Brain from the FULL stack BEFORE master_only filter.
        # Master-only used to drop price-bearing rows → synthesis.present=false on /signals/master.
        synth_row = None
        sym_u = (symbol or "").strip().upper()
        if not sym_u or sym_u in {"SPY", "QQQ"}:
            synth_row = _safe_fetch_value(
                "SignalBrain",
                lambda: fetch_synthesis_master(list(all_signals)),
                timeout=8,
                default=None,
            )

        if master_only:
            all_signals = [s for s in all_signals if s.get("is_master")]

        all_signals.sort(key=lambda x: x.get("confidence", 0), reverse=True)
        # Deduplicate repeated AlertDB rows per (symbol, action, type) so a single ticker never floods the feed
        deduped_signals: List[dict] = []
        seen_sig_keys: set = set()
        for s in all_signals:
            s_key = (
                str(s.get("symbol") or "").upper(),
                str(s.get("action") or "WATCH").upper(),
                str(s.get("type") or s.get("source") or "").upper(),
            )
            if s_key in seen_sig_keys:
                continue
            seen_sig_keys.add(s_key)
            deduped_signals.append(s)
        all_signals = deduped_signals

        # ONE Signal Brain row on top (always when synthesis succeeded — even on master_only).
        all_signals = prepend_synthesis(all_signals, synth_row if isinstance(synth_row, dict) else None)

        # ── Brutal LangGraph pre-fire deliberation gate (fail-closed) ────
        # No directional or is_master=True signal may pass without surviving
        # the cyclic adversarial deliberation graph.
        graph_gate_summary: Dict[str, Any] = {}
        try:
            all_signals, graph_gate_summary = gate_signals_through_brutal_graph(
                all_signals,
                allow_llm=bool(os.getenv("SIGNAL_GRAPH_ALLOW_LLM", "").lower() in ("1", "true")),
                drop_killed=True,
            )
        except Exception as gate_exc:
            logger.error(f"brutal graph gate failure; fail-closed downgrade: {gate_exc}", exc_info=True)
            graph_gate_summary = {"fail_closed": True, "gate_error": str(gate_exc)[:200]}
            for s in all_signals:
                if str(s.get("action") or "").upper() in ("LONG", "SHORT"):
                    s["action"] = "WATCH"
                    s["is_master"] = False
                    s["is_primary"] = False

        master_count = sum(1 for s in all_signals if s.get("is_master"))

        # Post-gate SignalBrain row (a vetoed SHORT SPY now reports WATCH / is_master False)
        post_gate_synth = next(
            (s for s in all_signals if str(s.get("source") or "") == "SignalBrain"), None
        )
        result = {
            "signals": all_signals,
            "count": len(all_signals),
            "master_count": master_count,
            "regime_tier": regime_tier,
            "synthesis": {
                "present": post_gate_synth is not None,
                "action": post_gate_synth.get("action") if post_gate_synth else None,
                "confidence": post_gate_synth.get("confidence") if post_gate_synth else None,
                "symbol": post_gate_synth.get("symbol") if post_gate_synth else None,
                "is_master": bool(post_gate_synth.get("is_master")) if post_gate_synth else False,
                "graph_deliberation": post_gate_synth.get("graph_deliberation") if post_gate_synth else None,
            },
            "graph_deliberation_summary": graph_gate_summary,
            "timestamp": datetime.utcnow().isoformat(),
        }
        _finalize_signals_payload(result)

        # ── Cache store ───────────────────────────────────────────────
        # Phase 1 fix 1.3 — The Leak Killers:
        # Evict expired entries on every write, then enforce hard cap at 50.
        # Prevents ~78MB/day growth from unique oracle_signal_cache_bump() keys.
        with _cache_lock:
            _now = time.time()
            # Step 1: evict expired entries
            expired_keys = [k for k, v in _signals_cache.items() if _now >= v["expires"]]
            for _k in expired_keys:
                del _signals_cache[_k]
            # Step 2: hard cap — if still over 50, nuke the whole cache
            # (bump keys are unique per cycle; a full clear is safe and fast)
            if len(_signals_cache) > 50:
                _signals_cache.clear()
                logger.warning(
                    "signals cache hard cap hit (>50 entries after eviction) — cache cleared"
                )
            _signals_cache[cache_key] = {
                "data": result,
                "expires": _now + SIGNALS_CACHE_TTL,
            }
            logger.debug(
                f"signals cache STORED ({cache_key}) size={len(_signals_cache)}"
            )

        return result

    except Exception as exc:
        logger.error(f"get_signals error: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/signals/master")
def get_master_signals(
    symbol: Optional[str] = Query(None),
    monitor_bridge: MonitorBridge = Depends(get_monitor_bridge),
):
    """Only signals with confidence >= 75%."""
    return get_signals(master_only=True, symbol=symbol, monitor_bridge=monitor_bridge)

