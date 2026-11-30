"""Signal Brain master row for GET /api/v1/signals.

SignalBrainEngine.analyze() clusters the raw stack into ONE recommendation.
The raw rows stay in the feed underneath this row. Failures return None.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DP_BOUNCE_EDGE_TIER = "UNPROVEN_BOUNCE_ARTIFACT"

_CACHE: Dict[str, Any] = {"ts": 0.0, "row": None, "key": ""}
_TTL_SEC = 300.0
_SIZE_PCT = {"FULL": 2.0, "HALF": 1.0, "QUARTER": 0.5, "NONE": 0.0}
_ACTIONS = {"LONG", "SHORT", "WATCH", "AVOID"}


def _levels_from_signals(signals: List[dict], symbol: str) -> List[dict]:
    out: List[dict] = []
    for sig in signals:
        if str(sig.get("symbol") or "").upper() != symbol:
            continue
        if str(sig.get("source") or "") == "SignalBrain":
            continue
        for key, vol in (
            ("entry_price", 1_500_000),
            ("target_price", 400_000),
            ("stop_price", 400_000),
        ):
            try:
                px = float(sig.get(key) or 0)
            except (TypeError, ValueError):
                continue
            if px > 0:
                out.append({"price": px, "volume": vol})
    return out


def _price_from_signals(signals: List[dict], symbol: str) -> float:
    for sig in signals:
        if str(sig.get("symbol") or "").upper() != symbol:
            continue
        if str(sig.get("source") or "") == "SignalBrain":
            continue
        try:
            px = float(sig.get("entry_price") or 0)
        except (TypeError, ValueError):
            px = 0.0
        if px > 0:
            return px
    return 0.0


def row_from_synthesis(result: Any) -> Optional[dict]:
    """Map a SynthesisResult onto the /signals row contract. No network."""
    rec = getattr(result, "recommendation", None)
    conf = getattr(result, "confluence", None)
    if rec is None or conf is None:
        return None

    action = str(getattr(rec, "action", "WAIT") or "WAIT").upper()
    if action == "WAIT":
        action = "WATCH"
    if action not in _ACTIONS:
        action = "WATCH"

    try:
        score = float(getattr(conf, "score", 0) or 0)
    except (TypeError, ValueError):
        score = 0.0
    score = max(0.0, min(score, 99.0))

    thinking = str(getattr(result, "thinking", "") or "").strip()
    reasoning = [ln.strip() for ln in thinking.splitlines() if ln.strip()][:8]
    detail = str(getattr(result, "cross_asset_detail", "") or "").strip()
    if detail:
        reasoning.insert(0, detail)
    primary = str(getattr(rec, "primary_reason", "") or "").strip()
    if primary and primary not in reasoning:
        reasoning.insert(0, primary)
    if not reasoning:
        reasoning = ["Signal Brain synthesis"]

    warnings = [str(w) for w in (getattr(rec, "risks", None) or []) if w]
    wait_for = getattr(rec, "wait_for", None)
    if wait_for:
        warnings.append(str(wait_for))

    symbol = str(getattr(rec, "symbol", "") or "SPY").upper() or "SPY"
    ts = getattr(result, "timestamp", None)
    stamp = ts.isoformat() if isinstance(ts, datetime) else datetime.now(timezone.utc).isoformat()
    entry = float(getattr(rec, "entry_price", 0) or 0)
    stop = float(getattr(rec, "stop_price", 0) or 0)
    target = float(getattr(rec, "target_price", 0) or 0)
    try:
        rr = float(getattr(rec, "risk_reward", 0) or 0)
    except (TypeError, ValueError):
        rr = 0.0
    size = str(getattr(rec, "size", "NONE") or "NONE").upper()
    size_pct = _SIZE_PCT.get(size, 0.0)

    return {
        "id": f"SYNTHESIS_{symbol}_{stamp[:10]}",
        "symbol": symbol,
        "type": "SYNTHESIS",
        "action": action,
        "confidence": round(score, 1),
        "entry_price": entry,
        "stop_price": stop,
        "target_price": target,
        "risk_reward": rr,
        "reasoning": reasoning,
        "warnings": warnings,
        "timestamp": stamp,
        "source": "SignalBrain",
        "is_master": True,
        "is_primary": True,
        "position_size_pct": size_pct,
        "dp_edge_evidence_tier": DP_BOUNCE_EDGE_TIER,
        "technical_context": {
            "trigger_source": "signal_brain",
            "time_horizon": "session",
            "levels": {
                "entry": entry,
                "target": target,
                "stop": stop,
                "target_pct": "",
                "stop_pct": "",
            },
            "risk_profile": {
                "risk_reward": rr,
                "max_loss_pct": 0.0,
                "position_size_pct": size_pct,
            },
            "embed_fields": [
                {"label": "Size", "value": size},
                {"label": "Why", "value": primary[:180]},
            ],
        },
    }


def prepend_synthesis(signals: List[dict], row: Optional[dict]) -> List[dict]:
    """Put the brain row first. Drop any previous brain row so it cannot duplicate."""
    rest = [
        s
        for s in signals
        if not (s.get("source") == "SignalBrain" and s.get("type") == "SYNTHESIS")
    ]
    if not row or row.get("source") != "SignalBrain":
        return rest
    pinned = dict(row)
    pinned["is_master"] = True
    pinned["is_primary"] = True
    return [pinned, *rest]


def _session_bucket(now: datetime):
    """Weekend and after 16:00 local are after-hours. No market-data call."""
    from live_monitoring.agents.signal_brain.models import TimeOfDay

    if now.weekday() >= 5 or now.hour >= 16 or now.hour < 9:
        return TimeOfDay.AFTER_HOURS
    if now.hour < 12:
        return TimeOfDay.MORNING
    return TimeOfDay.AFTERNOON


def fetch_synthesis_master(signals: List[dict]) -> Optional[dict]:
    """Cluster the current stack into one row.

    Uses SignalBrainEngine's clusterer, cross-asset check, confluence scorer,
    and synthesizer. Does not call analyze(), because that pulls 1-minute
    Yahoo history inside ContextEnricher and blows the request budget on Render.
    Prices and levels come from the rows already in the feed.
    """
    key = "|".join(
        f"{s.get('symbol')}:{s.get('action')}:{s.get('entry_price')}"
        for s in (signals or [])[:12]
        if s.get("source") != "SignalBrain"
    )
    now = time.time()
    cached = _CACHE.get("row")
    if isinstance(cached, dict) and _CACHE.get("key") == key and (now - float(_CACHE.get("ts") or 0)) < _TTL_SEC:
        return dict(cached)

    spy_px = _price_from_signals(signals, "SPY")
    qqq_px = _price_from_signals(signals, "QQQ")
    if spy_px <= 0 and qqq_px <= 0:
        return None

    try:
        from live_monitoring.agents.signal_brain import SignalBrainEngine
        from live_monitoring.agents.signal_brain.models import MarketContext

        brain = SignalBrainEngine()
        stamp = datetime.now(timezone.utc)
        context = MarketContext(
            timestamp=stamp,
            time_of_day=_session_bucket(datetime.now()),
            spy_price=spy_px,
            qqq_price=qqq_px,
            fed_sentiment="NEUTRAL",
            trump_risk="LOW",
        )
        spy_state = None
        if spy_px > 0:
            spy_supports, spy_res = brain.clusterer.cluster_levels(
                _levels_from_signals(signals, "SPY"), spy_px, "SPY"
            )
            spy_state = brain._build_state("SPY", spy_px, spy_supports, spy_res)
        qqq_state = None
        if qqq_px > 0:
            qqq_supports, qqq_res = brain.clusterer.cluster_levels(
                _levels_from_signals(signals, "QQQ"), qqq_px, "QQQ"
            )
            qqq_state = brain._build_state("QQQ", qqq_px, qqq_supports, qqq_res)
        cross = brain.cross_asset_analyzer.analyze(spy_state, qqq_state)
        confluence = brain.confluence_scorer.calculate(spy_state, qqq_state, context, cross)
        result = brain.synthesizer.synthesize(spy_state, qqq_state, context, confluence, cross)
        row = row_from_synthesis(result)
    except Exception as exc:
        logger.warning("SignalBrain master row failed: %s", exc)
        return None

    if row is None:
        return None
    _CACHE["ts"] = now
    _CACHE["key"] = key
    _CACHE["row"] = row
    return dict(row)
