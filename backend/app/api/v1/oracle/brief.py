"""Unified /oracle/brief and /oracle/event-brief endpoints."""
import json
import hashlib
import time
import httpx
import logging

from backend.app.graph.openrouter_client import _openrouter_post_async, NEMOTRON_MODEL
from backend.app.graph.llm_client import active_provider, provider_configured

from .router import router
from .models import BriefOracleRequest, EventBriefRequest
from .prompts import NYX_SYSTEM, NYX_EVENT_SYSTEM, ORACLE_FALLBACK
from .common import _llm_fields, _oracle_cache, _event_oracle_cache, CACHE_TTL_SECONDS
from .payload import build_oracle_payload, _payload_hash

logger = logging.getLogger(__name__)

@router.post("/oracle/brief")
async def oracle_brief(req: BriefOracleRequest):
    """
    Unified oracle endpoint — ONE Groq call with full /brief/master context.
    All panels (including Kill Chain) consume slices of this response.
    Production rule: frontend never calls Groq. This is the only LLM path.
    """
    import datetime

    if not provider_configured():
        return {
            **ORACLE_FALLBACK,
            "generated_at": datetime.datetime.utcnow().isoformat(),
            "provider": active_provider(),
            "model": None,
        }

    oracle_payload = build_oracle_payload(req.brief)
    cache_key = _payload_hash({"llm_provider": active_provider(), "payload": oracle_payload})
    now = time.time()

    # Return cached result if payload unchanged and within TTL
    cached = _oracle_cache.get(cache_key)
    if cached and cached.get("cached_until", 0) > now:
        return cached["result"]

    user_prompt = (
        "Analyze this full market intelligence state as one chain:\n\n"
        + json.dumps(oracle_payload, indent=2, default=str)
    )

    messages = [
        {"role": "system", "content": NYX_SYSTEM},
        {"role": "user",   "content": user_prompt},
    ]

    try:
        content = await _openrouter_post_async(
            messages=messages,
            model=NEMOTRON_MODEL,
            max_tokens=2048,
            timeout=60.0,
            response_format={"type": "json_object"},
            tier="top",
        )
        parsed = json.loads(content) if content else {}

        generated_at  = datetime.datetime.utcnow().isoformat()
        cached_until_ts = now + CACHE_TTL_SECONDS
        cached_until  = datetime.datetime.utcfromtimestamp(cached_until_ts).isoformat()

        # Deterministically echo squeeze block from brief (not LLM-generated)
        sq_ctx = req.brief.get("squeeze_context", {}) if req.brief else {}
        sq_watch = req.brief.get("squeeze_watchlist", {}) if req.brief else {}

        result = {
            "verdict":           parsed.get("verdict", "UNAVAILABLE"),
            "risk_level":        parsed.get("risk_level", "UNKNOWN"),
            "sections":          parsed.get("sections", {}),
            "trade_implication": parsed.get("trade_implication", None),
            "squeeze": {
                "has_signal":         sq_ctx.get("has_signal"),
                "score":              sq_ctx.get("score"),
                "short_interest_pct": sq_ctx.get("short_interest_pct"),
                "days_to_cover":      sq_ctx.get("days_to_cover"),
                "volume_ratio":       sq_ctx.get("volume_ratio"),
                "price_change_5d":    sq_ctx.get("price_change_5d"),
            },
            "opportunities": {
                "squeeze_candidates": sq_watch.get("top3", []),
            },
            "generated_at":      generated_at,
            "cached_until":      cached_until,
            **_llm_fields(),
        }

        _oracle_cache[cache_key] = {"result": result, "cached_until": cached_until_ts}
        return result

    except Exception as e:
        import logging
        logging.getLogger(__name__).error("oracle/brief LLM error: %s", e, exc_info=True)
        return {
            **ORACLE_FALLBACK,
            "generated_at": datetime.datetime.utcnow().isoformat(),
            **_llm_fields(),
        }


@router.post("/oracle/event-brief")
async def oracle_event_brief(req: EventBriefRequest):
    """
    Event-slug oracle — NYX analyzes a specific economic event in the context
    of the full market brief (derivatives, kill chain, squeeze, COT).
    Called by MacroBriefingPanel on every slug click.

    Brief context: caller passes full /brief/master as `brief` field.
    If caller omits brief, this endpoint fetches /brief/master internally
    to guarantee context is always injected — one explicit code path.
    """
    import datetime

    if not provider_configured():
        return {
            "summary": f"BRIEFING_ENGINE_OFFLINE: {active_provider()} API key not configured.",
            "trade_implication": None,
            "risk_level": "UNKNOWN",
            "confidence": 0.0,
            "provider": active_provider(),
            "model": None,
        }

    # ── Resolve brief: use caller-supplied or fetch internally ──
    brief = req.brief
    if not brief:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get("http://127.0.0.1:8000/api/v1/brief/master")
                if r.status_code == 200:
                    brief = r.json()
                    logger.info("oracle/event-brief: fetched /brief/master internally")
        except Exception as exc:
            logger.warning(f"oracle/event-brief: internal brief fetch failed — {exc}")
    brief = brief or {}
    def dig(d, *keys, default=None):
        for k in keys:
            if not isinstance(d, dict):
                return default
            d = d.get(k, default)
        return d

    # ── Fetch Dark Pool Context if DP Slugs ──
    dp_context = {}
    if req.event_name.startswith("DP:"):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get("http://127.0.0.1:8000/api/v1/darkpool/SPY/summary")
                if r.status_code == 200:
                    dp_context = r.json().get("summary", {})
        except Exception as exc:
            logger.warning(f"oracle/event-brief: internal darkpool fetch failed — {exc}")

    # ── Fetch COT Context if COT Slugs ──
    cot_context = {}
    if req.event_name.startswith("COT:"):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get("http://127.0.0.1:8000/api/v1/cot/positioning")
                if r.status_code == 200:
                    data = r.json()
                    symbol = req.event_name.split(":")[1] if ":" in req.event_name else "ES"
                    contract = next((c for c in data.get("contracts", []) if c.get("contract_key") == symbol), {})
                    cot_context = {
                        "contract": contract,
                        "total_divergent": data.get("total_divergent"),
                        "narrative": data.get("narrative")
                    }
        except Exception as exc:
            logger.warning(f"oracle/event-brief: internal cot fetch failed — {exc}")

    # ── Fetch Pivot Context if PIVOT Slugs ──
    pivot_context = {}
    if req.event_name.startswith("PIVOT:"):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                symbol = req.event_name.split(":")[1] if ":" in req.event_name else "SPY"
                r = await client.get(f"http://127.0.0.1:8000/api/v1/pivots/{symbol}")
                if r.status_code == 200:
                    pivot_context = r.json()
        except Exception as exc:
            logger.warning(f"oracle/event-brief: internal pivot fetch failed — {exc}")

    # ── Fetch TA Context if TA Slugs ──
    ta_context = {}
    if req.event_name.startswith("TA:"):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                symbol = req.event_name.split(":")[1] if ":" in req.event_name else "SPY"
                r = await client.get(f"http://127.0.0.1:8000/api/v1/ta/{symbol}/consensus")
                if r.status_code == 200:
                    ta_context = r.json()
        except Exception as exc:
            logger.warning(f"oracle/event-brief: internal TA fetch failed — {exc}")

    # ── Fetch Gamma Context if GEX Slugs ──
    gamma_context = {}
    if req.event_name.startswith("GEX:"):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                symbol = req.event_name.split(":")[1] if ":" in req.event_name else "SPY"
                r = await client.get(f"http://127.0.0.1:8000/api/v1/gamma/{symbol}")
                if r.status_code == 200:
                    gamma_context = r.json()
        except Exception as exc:
            logger.warning(f"oracle/event-brief: internal gamma fetch failed — {exc}")

    context = {
        "event": {
            "name":     req.event_name,
            "actual":   req.event_data.get("actual"),
            "signal":   req.event_data.get("signal"),
            "surprise": req.event_data.get("surprise"),
            "slug":     req.event_data.get("slug"),
            "surprise_reasoning": req.event_data.get("surprise"), # We mapped surprise to the extra values in DP widgets
        },
        "kill_chain": {
            "alert_level":   dig(brief, "kill_chain_state", "alert_level"),
            "layers_active": dig(brief, "kill_chain_state", "layers_active"),
            "narrative":     dig(brief, "kill_chain_state", "narrative"),
        },
        "derivatives": {
            "gex_regime":             dig(brief, "derivatives", "gex_regime"),
            "spot":                   dig(brief, "derivatives", "spot"),
            "gamma_flip":             dig(brief, "derivatives", "gamma_flip"),
            "max_pain":               dig(brief, "derivatives", "max_pain"),
            "distance_from_max_pain": dig(brief, "derivatives", "distance_from_max_pain"),
            "cot_spec_net":           dig(brief, "derivatives", "cot_spec_net"),
            "cot_spec_side":          dig(brief, "derivatives", "cot_spec_side"),
            "cot_divergent":          dig(brief, "derivatives", "cot_divergent"),
            "next_above":             dig(brief, "pivots", "next_above"),
            "next_below":             dig(brief, "pivots", "next_below"),
            "ema_200":                dig(brief, "pivots", "ema_200"),
        },
        "dark_pool_context": dp_context,
        "cot_context": cot_context,
        "pivot_context": pivot_context,
        "ta_context": ta_context,
        "gamma_context": gamma_context,
        "squeeze_candidates": dig(brief, "squeeze_watchlist", "top3") or [],
        "macro_regime":       dig(brief, "macro_regime", "regime"),
        "fed_tone":           dig(brief, "hidden_hands", "fed_tone"),
        "adp_signal":         dig(brief, "adp_prediction", "signal"),
        "gdp_signal":         dig(brief, "gdp_nowcast", "signal"),
        "jobless_signal":     dig(brief, "jobless_claims", "signal"),
    }

    # Cache key = event_name + brief derivatives hash (brief changes slowly)
    cache_key = f"{active_provider()}:{req.event_name}:{hashlib.md5(json.dumps(context, sort_keys=True, default=str).encode()).hexdigest()}"
    now = time.time()
    cached = _event_oracle_cache.get(cache_key)
    if cached and cached.get("expires", 0) > now:
        return cached["result"]

    user_prompt = (
        f"Economic event: {req.event_name}\n\n"
        "Full context:\n"
        + json.dumps(context, indent=2, default=str)
    )

    messages_event = [
        {"role": "system", "content": NYX_EVENT_SYSTEM},
        {"role": "user",   "content": user_prompt},
    ]

    try:
        raw = await _openrouter_post_async(
            messages=messages_event,
            model=NEMOTRON_MODEL,
            max_tokens=1024,
            timeout=35.0,
            tier="mid",
        )
        if not raw:
            return {
                "summary": "BRIEFING_ENGINE_OFFLINE: LLM returned empty response.",
                "trade_implication": None,
                "risk_level": "UNKNOWN",
                "confidence": 0.0,
                **_llm_fields(),
            }
        raw = raw.strip()
    except Exception as exc:
        return {
            "summary": f"BRIEFING_ENGINE_OFFLINE: {exc}",
            "trade_implication": None,
            "risk_level": "UNKNOWN",
            "confidence": 0.0,
        }
    # Strip accidental fences
    if raw.startswith("```"):
        raw = "\n".join(raw.split("\n")[1:])
    if raw.endswith("```"):
        raw = raw[: raw.rfind("```")]

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = {
            "summary": raw[:400],
            "trade_implication": None,
            "risk_level": "UNKNOWN",
            "confidence": 0.0,
        }

    result = {
        "summary":          parsed.get("summary", ""),
        "trade_implication": parsed.get("trade_implication"),
        "risk_level":       parsed.get("risk_level", "UNKNOWN"),
        "confidence":       parsed.get("confidence", 0.0),
        "generated_at":     datetime.datetime.utcnow().isoformat(),
        **_llm_fields(),
    }

    # Cache for 90 seconds (events don't change that fast)
    _event_oracle_cache[cache_key] = {"result": result, "expires": now + 90}
    return result


@router.post("/oracle/or-brief")
async def oracle_openrouter_brief(payload: dict = None):
    """Oracle brief via OpenRouter — uses gpt-oss-120b:free for synthesis.
    Accepts any context dict and returns a unified trading verdict."""
    import json as _json
    from backend.app.graph.openrouter_client import call_openrouter, extract_json as _extract_json

    payload = payload or {}
    context = payload.get("context", payload)  # accept context key or raw dict

    prompt = f"""Given this market intelligence context:
{_json.dumps(context, indent=2)}

Provide a unified trading verdict. Answer in JSON only, no markdown:
{{
  "verdict": "ARMED or HOLD or VETO",
  "confidence": 0.75,
  "thesis": "2-sentence plain English trade thesis",
  "primary_risk": "single biggest risk to this thesis",
  "direction": "BULLISH or BEARISH or MIXED"
}}"""

    result = call_openrouter(prompt=prompt, role="synthesis", max_tokens=500, timeout=20)
    parsed = _extract_json(result.get("content", ""))
    return {
        "oracle": parsed or {"error": "parse_failed", "raw": result.get("content", "")[:500]},
        "model": result.get("model"),
        "source": result.get("source"),
    }

