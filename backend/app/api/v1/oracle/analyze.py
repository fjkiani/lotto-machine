"""Oracle /oracle/analyze ZO JSON drill-down."""
from __future__ import annotations

import json
import logging
from typing import Any, List, Optional

from fastapi import Request

from backend.app.graph.openrouter_client import _openrouter_post_async
from backend.app.graph.llm_client import (
    GROK_MODEL,
    OPENROUTER_MODEL,
    active_provider,
    complete_chat,
    google_billing_dead,
    last_completion,
    provider_configured,
)

from .router import router
from .models import OracleRequest
from .prompts import ZO_KC_SYSTEM, _build_kc_prompt, _build_fallback_prompt
from .common import (
    _llm_fields,
    _kill_count_from_request,
    _apply_regime_gate_to_oracle_response,
)
from .decide import (
    _decision_fixture_from_oracle,
    _decision_response,
    _persist_zo_payload,
    run_decide_with_fallback,
)

logger = logging.getLogger(__name__)

def _pkg(name: str, default: Any = None):
    """Call-time lookup on the oracle package so package-level monkeypatches win."""
    import sys

    mod = sys.modules.get(__package__ or "backend.app.api.v1.oracle")
    if mod is None:
        import importlib

        mod = importlib.import_module("backend.app.api.v1.oracle")
    if hasattr(mod, name):
        return getattr(mod, name)
    return globals().get(name, default)


async def _zo_analyze(req: OracleRequest, effective: str, tier: str, persist: bool = True) -> dict:
    """ZO Kill-Chain JSON drill-down. Gemini mid (+ Gemma Google backup via complete_chat); then OpenRouter/Grok."""
    import asyncio

    user_prompt = _build_kc_prompt(req) if req.kill_chain_snapshot else _build_fallback_prompt(req)
    messages = [
        {"role": "system", "content": ZO_KC_SYSTEM},
        {"role": "user", "content": user_prompt},
    ]
    mode = "kill_chain" if req.kill_chain_snapshot else "fallback"

    provider_order: List[str] = []
    if effective:
        provider_order.append(effective)
    for p in ("gemini", "openrouter", "grok"):
        if p not in provider_order:
            provider_order.append(p)
    # Skip Google when billing-dead OR when env default is OpenRouter (unless request
    # explicitly pinned provider=gemini via effective).
    if _pkg("google_billing_dead", google_billing_dead)() or (
        _pkg("active_provider", active_provider)() == "openrouter" and effective != "gemini"
    ):
        provider_order = [p for p in provider_order if p != "gemini"]

    last_err = "No content."
    for provider in provider_order:
        if not _pkg("provider_configured", provider_configured)(provider):
            continue
        if provider == "gemini" and _pkg("google_billing_dead", google_billing_dead)():
            last_err = "Google billing-dead tripwire — skipped Gemini/Gemma"
            continue
        try:
            if provider == "gemini":
                gem_tier = tier if tier in ("mid", "top") else "mid"
                result = await asyncio.to_thread(
                    complete_chat,
                    messages,
                    None,
                    2048,
                    90.0,
                    0.3,
                    {"type": "json_object"},
                    "gemini",
                    gem_tier,
                )
                text = (result.get("content") or "").strip()
                if result.get("error") and not text:
                    last_err = str(result.get("error") or last_err)
                    continue
            else:
                model = GROK_MODEL if provider == "grok" else OPENROUTER_MODEL
                text = await _openrouter_post_async(
                    messages=messages,
                    model=model,
                    max_tokens=2048,
                    timeout=90.0,
                    response_format={"type": "json_object"},
                    provider=provider,
                )
                text = (text or "").strip()
                if not text:
                    last_err = last_completion().get("error") or last_err
                    continue

            parsed: dict = {}
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = {}
            if persist:
                _persist_zo_payload(req, parsed if isinstance(parsed, dict) else {})
            raw_act = (
                (
                    parsed.get("action")
                    or parsed.get("direction")
                    or parsed.get("verdict")
                    if isinstance(parsed, dict)
                    else None
                )
                or req.action
                or "WATCH"
            )
            norm_act = str(raw_act).strip().upper()
            if norm_act not in ("LONG", "SHORT", "WATCH"):
                norm_act = "WATCH"
            fields = _llm_fields()
            resp = {
                "analysis": text,
                "parsed": parsed or None,
                "error": False,
                "mode": mode,
                "action": norm_act,
                **fields,
            }
            sym = (req.symbol or "SPY").upper()
            if resp.get("action") in ("LONG", "SHORT"):
                resp = _apply_regime_gate_to_oracle_response(
                    resp, sym, resp["action"], _kill_count_from_request(req)
                )
            if resp.get("action") in ("LONG", "SHORT"):
                from .decide import _graph_gate_directional

                conf_raw = parsed.get("confidence") if isinstance(parsed, dict) else None
                try:
                    conf_f = float(conf_raw) if conf_raw is not None else 60.0
                except (TypeError, ValueError):
                    conf_f = 60.0
                if 0.0 < conf_f <= 1.0:
                    conf_f *= 100.0
                gd = _graph_gate_directional(
                    {
                        "id": req.slug or f"zo-{sym}",
                        "symbol": sym,
                        "action": resp["action"],
                        "confidence": conf_f,
                        "source": "Oracle",
                    }
                )
                resp["graph_deliberation"] = gd
                if gd.get("final_verdict") in ("KILLED_BY_GRAPH", "DOWNGRADE_WATCH"):
                    resp["action"] = "WATCH"
                    if gd.get("final_verdict") == "KILLED_BY_GRAPH":
                        resp["vetoed_by_brutal_graph"] = True
            return resp
        except Exception as exc:
            last_err = str(exc)
            logger.warning("ZO analyze provider=%s failed: %s", provider, exc)
            continue

    # All providers unavailable or failed — honest decide-spine fallback (regime + graph gated).
    decision = run_decide_with_fallback(
        _decision_fixture_from_oracle(req), provider=effective, tier=tier
    )
    return _decision_response(
        decision,
        req.symbol,
        _kill_count_from_request(req),
        title=req.title,
        slug=req.slug,
        kill_chain_snapshot=req.kill_chain_snapshot,
        persist=persist,
    )


@router.post("/oracle/analyze")
async def oracle_analyze(req: OracleRequest, request: Request):
    """Per-signal KC drill-down. Returns ZO JSON string in `analysis` for KillChainOraclePanel.

    Default mode=analyze (ZO_KC_SYSTEM JSON + persist_oracle_signal).
    Pass mode=decide (or ?mode=decide) to route to the buy/sell spine instead.
    provider=gemini|openrouter|grok. Gemini mid is the default for analyze.
    """
    chosen = (request.query_params.get("provider") or req.provider or "").strip() or None
    effective = _pkg("active_provider", active_provider)(chosen)
    from .decide import decide_buy_sell as _orig_decide_buy_sell

    decide_patched = _pkg("decide_buy_sell", _orig_decide_buy_sell) is not _orig_decide_buy_sell
    raw_mode = (request.query_params.get("mode") or req.mode or "").strip().lower()
    raw_tier = (request.query_params.get("tier") or req.tier or "").strip().lower()
    if not raw_mode and (decide_patched or raw_tier in ("decision", "cascade")):
        mode = "decide"
    else:
        mode = raw_mode or "analyze"
    tier = (
        request.query_params.get("tier")
        or req.tier
        or ("cascade" if mode in ("decide", "decision") else "mid")
    ).strip() or "mid"

    persist_flag = (request.query_params.get("persist") or "true").strip().lower() not in ("0", "false", "no")

    if mode in ("decide", "decision"):
        import asyncio

        if not any(_pkg("provider_configured", provider_configured)(p) for p in (effective, "gemini", "openrouter", "grok")):
            return {
                "analysis": f"ORACLE_UPLINK_FAILURE: {effective} API key not configured on server.",
                "error": True,
                "provider": effective,
                "model": None,
                "tier": tier,
                "mode": "decide",
            }
        # Prefer requested provider; Gemini 402 → OpenRouter free pool (signals persist).
        decision = await asyncio.to_thread(
            run_decide_with_fallback,
            _decision_fixture_from_oracle(req),
            provider=effective,
            tier=tier,
        )
        return _decision_response(
            decision,
            req.symbol,
            _kill_count_from_request(req),
            title=req.title,
            slug=req.slug,
            kill_chain_snapshot=req.kill_chain_snapshot,
            persist=persist_flag,
        )

    if not any(_pkg("provider_configured", provider_configured)(p) for p in ("gemini", "openrouter", "grok")):
        return {
            "analysis": json.dumps(
                {"audit": "ORACLE_UPLINK_FAILURE: no LLM API key configured on server."}
            ),
            "error": True,
            "provider": effective,
            "model": None,
            "tier": tier if effective == "gemini" else None,
            "mode": "analyze",
        }

    try:
        return await _zo_analyze(req, effective, tier, persist=persist_flag)
    except Exception as e:
        return {
            "analysis": json.dumps({"audit": f"ORACLE_UPLINK_FAILURE: {str(e)}"}),
            "error": True,
            **_llm_fields(),
        }

