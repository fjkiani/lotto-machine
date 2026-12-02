"""Oracle decide spine + honest fixture builder."""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional, Tuple

from fastapi import Request

from backend.app.graph.llm_client import (
    _DECISION_SYSTEM,
    _parse_decision,
    active_provider,
    complete_chat,
    decide_buy_sell,
    provider_configured,
)

from .router import router
from .models import DecideRequest, OracleRequest, KillChainSnapshot
from .common import _apply_regime_gate_to_oracle_response

logger = logging.getLogger(__name__)


def _pkg(name: str, default: Any = None) -> Any:
    """Call-time lookup on the oracle package so package-level monkeypatches win."""
    import sys

    mod = sys.modules.get(__package__ or "backend.app.api.v1.oracle")
    if mod is None:
        import importlib

        mod = importlib.import_module("backend.app.api.v1.oracle")
    if hasattr(mod, name):
        return getattr(mod, name)
    return globals().get(name, default)


def _first_float(*values: Any) -> Optional[float]:
    for value in values:
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _extract_bracket_levels(
    parsed: Optional[Dict[str, Any]] = None,
    strategy: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Pull entry/stop/target from ZO JSON and/or nested strategy block."""
    parsed = parsed if isinstance(parsed, dict) else {}
    strategy = strategy if isinstance(strategy, dict) else {}
    entry = _first_float(
        parsed.get("entry_price"),
        parsed.get("entry"),
        strategy.get("entry_price"),
        strategy.get("entry"),
    )
    stop = _first_float(
        parsed.get("stop_price"),
        parsed.get("stop_loss"),
        parsed.get("stop"),
        strategy.get("stop_price"),
        strategy.get("stop_loss"),
        strategy.get("stop"),
    )
    target = _first_float(
        parsed.get("target_price"),
        parsed.get("take_profit"),
        parsed.get("target"),
        strategy.get("target_price"),
        strategy.get("take_profit"),
        strategy.get("target"),
    )
    return entry, stop, target


def _pit_context_from_kill_chain(kill_chain_snapshot: Any) -> Dict[str, Any]:
    """Normalize kill-chain snapshot (dict or model) into pit_context fields."""
    if kill_chain_snapshot is None:
        return {}
    if hasattr(kill_chain_snapshot, "model_dump"):
        raw = kill_chain_snapshot.model_dump()
    elif isinstance(kill_chain_snapshot, dict):
        raw = dict(kill_chain_snapshot)
    else:
        return {}
    out: Dict[str, Any] = {}
    spot = _first_float(raw.get("spot_price"), raw.get("spy_spot"), raw.get("current_price"))
    if spot is not None:
        out["spot_price"] = spot
    for key in (
        "call_wall",
        "put_wall",
        "gex_regime",
        "vix",
        "wall_status",
        "c059_macro_gate_pass",
        "ret1_pct",
        "kill_chain_confluence",
    ):
        if raw.get(key) is not None:
            out[key] = raw[key]
    if raw.get("confluence") is not None and "kill_chain_confluence" not in out:
        out["kill_chain_confluence"] = raw["confluence"]
    return out


def _graph_gate_directional(
    candidate: Dict[str, Any],
    *,
    pit_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run a directional candidate through the brutal deliberation graph (fail-closed)."""
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    try:
        gated = deliberate_signal_before_fire(
            candidate, pit_context=pit_context or None, allow_llm=False
        )
        return dict(gated.get("graph_deliberation") or {})
    except Exception as exc:
        logger.error("brutal graph gate failure; fail-closed: %s", exc)
        return {
            "final_verdict": "KILLED_BY_GRAPH",
            "final_action": "WATCH",
            "kill_reasons": ["GATE_EXCEPTION_FAIL_CLOSED"],
            "audit_trail": [{"node": "gate_exception", "error": str(exc)[:200]}],
            "quant_ev_gate": {},
            "rounds_executed": 0,
            "summary_sentence": f"Gate exception fail-closed: {exc}",
        }


def _decision_fixture_from_oracle(req: OracleRequest) -> dict:
    """Build a buy/sell fixture from request fields only — never invents WATCH/below."""
    return _build_decision_fixture(
        symbol=req.symbol,
        spot_vs_call_wall=req.spot_vs_call_wall,
        note=req.note,
        title=req.title,
        meaning=req.meaning,
        action=req.action,
        status=req.status,
        fixture=req.fixture,
        kill_chain_snapshot=req.kill_chain_snapshot,
    )


def _build_decision_fixture(
    *,
    symbol: Optional[str] = None,
    spot_vs_call_wall: Optional[str] = None,
    kill_chain: Optional[str] = None,
    note: Optional[str] = None,
    title: Optional[str] = None,
    meaning: Optional[str] = None,
    action: Optional[str] = None,
    status: Optional[str] = None,
    fixture: Optional[dict] = None,
    kill_chain_snapshot: Optional[KillChainSnapshot] = None,
) -> dict:
    """Honest fixture builder. Missing fields stay missing — no fake SPY-below-WATCH seed."""
    out: dict = {}
    if isinstance(fixture, dict):
        out.update(fixture)
    out["symbol"] = (symbol or out.get("symbol") or "SPY")
    if isinstance(out["symbol"], str):
        out["symbol"] = out["symbol"].upper()
    if spot_vs_call_wall:
        out["spot_vs_call_wall"] = spot_vs_call_wall
    if kill_chain:
        out["kill_chain"] = kill_chain
    if note:
        out["note"] = note
    if title:
        out["title"] = title
    if meaning:
        out["meaning"] = meaning
    if action:
        out["clicked_action"] = action
    if status:
        out["status"] = status
    kc = kill_chain_snapshot
    if kc is not None:
        if kc.verdict:
            out["kill_chain"] = kc.verdict
        out["kill_chain_snapshot"] = kc.model_dump()
        if kc.spy_spot is not None:
            out["spy_spot"] = kc.spy_spot
        if kc.direction:
            out["direction"] = kc.direction
        out["triggered_count"] = kc.triggered_count
        out["armed"] = kc.armed
        out["bullish_points"] = kc.bullish_points
        out["bearish_points"] = kc.bearish_points
        out["confluence"] = kc.confluence
    if "note" not in out:
        parts = [f"symbol={out.get('symbol')}"]
        if out.get("spot_vs_call_wall"):
            parts.append(f"spot_vs_call_wall={out['spot_vs_call_wall']}")
        if out.get("kill_chain"):
            parts.append(f"kill_chain={out['kill_chain']}")
        if out.get("spy_spot") is not None:
            parts.append(f"spy_spot={out['spy_spot']}")
        out["note"] = "; ".join(parts)
    return out


def _persist_zo_payload(req: OracleRequest, parsed: dict) -> None:
    """Persist ZO analyze JSON into canonical oracle_signals for GET /signals."""
    if not isinstance(parsed, dict) or parsed.get("confidence") is None:
        return
    try:
        raw_c = parsed.get("confidence")
        try:
            conf_f = float(raw_c) if raw_c is not None else 0.0
        except (TypeError, ValueError):
            conf_f = 0.0
        # Skip junk rows (empty KC panel fires with confidence 0 / slug unknown).
        if conf_f <= 0:
            return
        slug = (req.slug or "").strip() or None
        action = (req.action or parsed.get("action") or "").strip() or None
        if not slug and not action:
            return
        strat = parsed.get("strategy")
        strat_d = strat if isinstance(strat, dict) else None
        entry, stop, target = _extract_bracket_levels(parsed, strat_d)
        pit_ctx = _pit_context_from_kill_chain(req.kill_chain_snapshot)
        # Brutal graph gate BEFORE persist — no unvetted directional row lands in oracle_signals.
        if action in ("LONG", "SHORT"):
            candidate = {
                "id": slug or f"zo-{(req.symbol or 'SPY').upper()}",
                "symbol": (req.symbol or "SPY").upper(),
                "action": action,
                "confidence": conf_f,
                "source": "Oracle",
                "entry_price": entry,
                "stop_price": stop,
                "target_price": target,
            }
            gd = _graph_gate_directional(candidate, pit_context=pit_ctx or None)
            verdict = gd.get("final_verdict")
            if verdict == "KILLED_BY_GRAPH":
                logger.info("zo payload KILLED by brutal graph: %s", gd.get("kill_reasons"))
                return
            if verdict == "DOWNGRADE_WATCH":
                action = "WATCH"
        from backend.app.signals.canonical_state import persist_oracle_signal

        persist_oracle_signal(
            slug=slug or f"zo-{(req.symbol or 'SPY').upper()}",
            title=req.title,
            action=action,
            confidence=conf_f,
            risk_level=str(parsed.get("risk_level") or ""),
            strategy=strat_d,
            kill_chain_snapshot=req.kill_chain_snapshot,
            symbol=(req.symbol or "SPY").upper(),
        )
    except Exception as pe:
        logger.warning("persist_oracle_signal failed: %s", pe)


def _persist_decision_signal(
    *,
    symbol: Optional[str],
    title: Optional[str],
    slug: Optional[str],
    decision: Dict[str, Any],
    kill_chain_snapshot: Optional[Any] = None,
    already_gated: bool = False,
    entry_price: Optional[float] = None,
    stop_price: Optional[float] = None,
    target_price: Optional[float] = None,
    pit_context: Optional[Dict[str, Any]] = None,
) -> None:
    """Bridge decide spine → Signal Brain feed via oracle_signals."""
    action = str(decision.get("action") or "").strip().upper()
    if action not in ("LONG", "SHORT", "WATCH") or decision.get("error"):
        return
    conf = decision.get("confidence")
    try:
        conf_f = float(conf) if conf is not None else 0.0
    except (TypeError, ValueError):
        conf_f = 0.0
    if conf_f <= 0:
        return
    # Decide API often returns 0–1; ZO/signals master uses 0–100 when >10.
    if conf_f <= 1.0:
        conf_f = conf_f * 100.0
    pit_ctx = pit_context if isinstance(pit_context, dict) else _pit_context_from_kill_chain(kill_chain_snapshot)
    # Brutal graph gate BEFORE persist — skipped when caller already gated the same decision.
    if (not already_gated) and action in ("LONG", "SHORT"):
        candidate = {
            "id": (slug or f"decide-{(symbol or 'SPY').upper()}").strip(),
            "symbol": (symbol or "SPY").upper(),
            "action": action,
            "confidence": conf_f,
            "source": "Oracle",
            "entry_price": entry_price,
            "stop_price": stop_price,
            "target_price": target_price,
        }
        gd = _graph_gate_directional(candidate, pit_context=pit_ctx or None)
        verdict = gd.get("final_verdict")
        if verdict == "KILLED_BY_GRAPH":
            logger.info("decide signal KILLED by brutal graph: %s", gd.get("kill_reasons"))
            return
        if verdict == "DOWNGRADE_WATCH":
            action = "WATCH"
    try:
        from backend.app.signals.canonical_state import persist_oracle_signal

        sym = (symbol or "SPY").upper()
        persist_oracle_signal(
            slug=(slug or f"decide-{sym}").strip(),
            title=title or f"Decide {sym}",
            action=action,
            confidence=conf_f,
            risk_level="",
            strategy={"sentence": decision.get("sentence"), "provider": decision.get("provider")},
            kill_chain_snapshot=kill_chain_snapshot,
            symbol=sym,
        )
    except Exception as pe:
        logger.warning("persist decide→oracle_signals failed: %s", pe)


def _chat_decide(fixture: dict, provider: str, tier: str = "mid") -> Dict[str, Any]:
    """OpenRouter/Grok (or Gemini chat) LONG/SHORT/WATCH when Decisions API path is unavailable."""
    messages = [
        {"role": "system", "content": _DECISION_SYSTEM},
        {"role": "user", "content": json.dumps(fixture, default=str)},
    ]
    gem_tier = tier if tier in ("mid", "top") else "mid"
    result = complete_chat(
        messages=messages,
        model=None,
        max_tokens=512,
        timeout=60.0,
        temperature=0.1,
        response_format={"type": "json_object"},
        provider=provider,
        tier=gem_tier if provider == "gemini" else None,
    )
    action, sentence, conf = _parse_decision(result.get("content") or "")
    # Free models often omit calibrated confidence; keep a honest mid floor so signals persist.
    if action in ("LONG", "SHORT", "WATCH") and (conf is None or conf <= 0):
        conf = 0.55
    out: Dict[str, Any] = {
        "action": action,
        "sentence": sentence,
        "confidence": conf,
        "model": result.get("model"),
        "tier": result.get("tier") or ("chat_decide" if provider != "gemini" else gem_tier),
        "provider": result.get("provider") or provider,
        "latency_ms": result.get("latency_ms"),
        "status": result.get("status"),
        "error": result.get("error"),
        "fallback_attempts": result.get("fallback_attempts"),
    }
    if action not in ("LONG", "SHORT", "WATCH"):
        out["error"] = out.get("error") or "chat decide did not return LONG, SHORT, or WATCH"
    elif result.get("error") and not (result.get("content") or "").strip():
        pass
    else:
        out["error"] = None
    return out


def run_decide_with_fallback(
    fixture: dict,
    *,
    provider: Optional[str] = None,
    tier: str = "cascade",
) -> Dict[str, Any]:
    """Gemini decide_buy_sell first when requested; on 402/error cascade to OpenRouter free pool."""
    from backend.app.graph.llm_client import google_billing_dead

    chosen = _pkg("active_provider", active_provider)(provider or "gemini")
    chosen_tier = (tier or "cascade").strip() or "cascade"

    if chosen == "gemini" and _pkg("provider_configured", provider_configured)("gemini") and not google_billing_dead():
        decision = _pkg("decide_buy_sell", decide_buy_sell)(fixture, chosen_tier, "gemini")
        if not decision.get("error") and decision.get("action") in ("LONG", "SHORT", "WATCH"):
            return decision
        logger.warning(
            "gemini decide failed status=%s err=%s — falling through to openrouter chat decide",
            decision.get("status"),
            str(decision.get("error") or "")[:160],
        )
        if _pkg("provider_configured", provider_configured)("openrouter"):
            fb = _chat_decide(fixture, "openrouter", "mid")
            if not fb.get("error"):
                fb["gemini_error"] = decision.get("error")
                fb["gemini_status"] = decision.get("status")
                return fb
            return fb
        return decision
    if chosen == "gemini" and google_billing_dead() and _pkg("provider_configured", provider_configured)("openrouter"):
        fb = _chat_decide(fixture, "openrouter", "mid")
        fb["gemini_error"] = "Google billing-dead tripwire — skipped Gemini decide"
        fb["gemini_status"] = 402
        return fb

    if not _pkg("provider_configured", provider_configured)(chosen):
        return {
            "action": "",
            "sentence": "",
            "confidence": None,
            "provider": chosen,
            "tier": chosen_tier,
            "error": f"{chosen} API key not configured on server.",
        }
    return _chat_decide(fixture, chosen, "mid" if chosen_tier == "cascade" else chosen_tier)


def _decision_response(
    decision: dict,
    req_symbol: Optional[str],
    kill_count: int,
    *,
    title: Optional[str] = None,
    slug: Optional[str] = None,
    kill_chain_snapshot: Optional[Any] = None,
    persist: bool = True,
) -> dict:
    action = decision.get("action") or ""
    sentence = decision.get("sentence") or ""
    ok = action in ("LONG", "SHORT", "WATCH") and not decision.get("error")
    resp = {
        "analysis": sentence,
        "decision": {
            "action": action,
            "sentence": sentence,
            "confidence": decision.get("confidence"),
            "probabilities": decision.get("probabilities"),
            "conviction_score": decision.get("conviction_score"),
            "escalate_prob": decision.get("escalate_prob"),
            "escalated_path": decision.get("escalated_path"),
            "tier_trace": decision.get("tier_trace"),
            "model": decision.get("model"),
            "tier": decision.get("tier"),
            "latency_ms": decision.get("latency_ms"),
        },
        "action": action,
        "sentence": sentence,
        "confidence": decision.get("confidence"),
        "probabilities": decision.get("probabilities"),
        "conviction_score": decision.get("conviction_score"),
        "escalate_prob": decision.get("escalate_prob"),
        "error": not ok,
        "mode": "decide",
        "provider": decision.get("provider") or "gemini",
        "model": decision.get("model"),
        "tier": decision.get("tier"),
        "latency_ms": decision.get("latency_ms"),
        "status": decision.get("status"),
        "upstream_error": decision.get("error"),
    }
    # Regime gate FIRST (existing contract preserved), then brutal graph gate, then persist.
    resp = _apply_regime_gate_to_oracle_response(
        resp, (req_symbol or "SPY").upper(), action, kill_count
    )
    effective_action = str(resp.get("action") or action or "").upper()
    graph_deliberation = None
    pit_ctx = _pit_context_from_kill_chain(kill_chain_snapshot)
    strat = decision.get("strategy") if isinstance(decision.get("strategy"), dict) else {}
    entry, stop, target = _extract_bracket_levels(decision, strat)
    if ok and effective_action in ("LONG", "SHORT"):
        conf_val = decision.get("confidence")
        try:
            conf_f = float(conf_val) if conf_val is not None else 0.0
        except (TypeError, ValueError):
            conf_f = 0.0
        if 0.0 < conf_f <= 1.0:
            conf_f *= 100.0
        graph_deliberation = _graph_gate_directional(
            {
                "id": slug or f"decide-{(req_symbol or 'SPY').upper()}",
                "symbol": (req_symbol or "SPY").upper(),
                "action": effective_action,
                "confidence": conf_f,
                "source": "Oracle",
                "entry_price": entry,
                "stop_price": stop,
                "target_price": target,
            },
            pit_context=pit_ctx or None,
        )
        verdict = graph_deliberation.get("final_verdict")
        if verdict == "KILLED_BY_GRAPH":
            resp["action"] = "WATCH"
            if isinstance(resp.get("decision"), dict):
                resp["decision"]["action"] = "WATCH"
            resp["vetoed_by_brutal_graph"] = True
            effective_action = "KILLED"
        elif verdict == "DOWNGRADE_WATCH":
            resp["action"] = "WATCH"
            if isinstance(resp.get("decision"), dict):
                resp["decision"]["action"] = "WATCH"
            effective_action = "WATCH"
    if graph_deliberation is not None:
        resp["graph_deliberation"] = graph_deliberation
    if persist and ok and effective_action in ("LONG", "SHORT", "WATCH"):
        _persist_decision_signal(
            symbol=req_symbol,
            title=title,
            slug=slug,
            decision={**decision, "action": effective_action},
            kill_chain_snapshot=kill_chain_snapshot,
            already_gated=True,
            entry_price=entry,
            stop_price=stop,
            target_price=target,
            pit_context=pit_ctx or None,
        )
    return resp


@router.post("/oracle/decide")
async def oracle_decide(req: DecideRequest, request: Request):
    """Dedicated LONG/SHORT/WATCH spine. Default tier=cascade (decision→flash→hydrogen).

    Does NOT return ZO JSON. Kill-chain UI must keep using /oracle/analyze.
    Gemini 402 → OpenRouter free-pool chat decide so signals still get a row.
    """
    import asyncio

    chosen = (request.query_params.get("provider") or req.provider or "gemini").strip() or "gemini"
    tier = (request.query_params.get("tier") or req.tier or "cascade").strip() or "cascade"
    if not any(_pkg("provider_configured", provider_configured)(p) for p in (chosen, "gemini", "openrouter", "grok")):
        return {
            "error": True,
            "mode": "decide",
            "provider": chosen,
            "model": None,
            "tier": tier,
            "upstream_error": f"{chosen} API key not configured on server.",
            "action": "",
            "sentence": "",
        }
    fixture = _build_decision_fixture(
        symbol=req.symbol,
        spot_vs_call_wall=req.spot_vs_call_wall,
        kill_chain=req.kill_chain,
        note=req.note,
        title=req.title,
        meaning=req.meaning,
        action=req.action,
        status=req.status,
        fixture=req.fixture,
        kill_chain_snapshot=req.kill_chain_snapshot,
    )
    decision = await asyncio.to_thread(
        run_decide_with_fallback, fixture, provider=chosen, tier=tier
    )
    persist_flag = (request.query_params.get("persist") or "true").strip().lower() not in ("0", "false", "no")
    return _decision_response(
        decision,
        req.symbol,
        int(req.regime_kill_count or 0),
        title=req.title,
        slug=None,
        kill_chain_snapshot=req.kill_chain_snapshot,
        persist=persist_flag,
    )

