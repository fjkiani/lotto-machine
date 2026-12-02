"""Oracle brief payload builders."""
from typing import Any

def _build_dark_pool_context(brief: dict) -> dict:
    """Build rich dark pool context with interpretation strings."""
    dp = brief.get("dark_pool", {}) or {}
    if isinstance(dp, dict) and "error" in dp:
        return {"status": "unavailable", "error": dp["error"]}

    svp = dp.get("short_volume_pct") or dp.get("dp_percent") or 0
    bp = dp.get("buying_pressure", 0) or 0
    pos_dollars = dp.get("dp_position_dollars", 0) or 0
    net_short = dp.get("net_short_dollars", 0)
    narrative = dp.get("narrative")

    # S/R levels from GEX (now populated via /darkpool/SPY/summary)
    nearest_support = dp.get("nearest_support")
    nearest_resistance = dp.get("nearest_resistance")
    battlegrounds = dp.get("battlegrounds", [])

    # Compute interpretation
    if svp > 55:
        pressure = "ELEVATED institutional selling pressure"
    elif svp > 50:
        pressure = "mild institutional selling pressure"
    else:
        pressure = "institutional buying dominance"

    pos_billions = pos_dollars / 1e9 if pos_dollars else 0
    pos_label = (
        f"${pos_billions:.1f}B cumulative DP position (net long institutional bias)"
        if pos_dollars > 0
        else f"${abs(pos_billions):.1f}B net short institutional bias"
    )

    # Level context string
    level_parts = []
    if nearest_support:
        sup_price = nearest_support.get("price")
        sup_str = nearest_support.get("strength")
        if sup_price:
            level_parts.append(f"Nearest DP support: ${sup_price:.1f} (strength {sup_str})")
    if nearest_resistance:
        res_price = nearest_resistance.get("price")
        res_str = nearest_resistance.get("strength")
        if res_price:
            level_parts.append(f"Nearest DP resistance: ${res_price:.1f} (strength {res_str})")
    if battlegrounds:
        bg_prices = [f"${b.get('price', 0):.1f}" for b in battlegrounds[:2]]
        level_parts.append(f"Battleground zones: {', '.join(bg_prices)}")

    level_context = " | ".join(level_parts) if level_parts else "No GEX-derived levels available"

    return {
        "short_volume_pct": svp,
        "buying_pressure_pct": round(bp, 1),
        "dp_position_dollars": pos_dollars,
        "dp_position_label": pos_label,
        "net_short_dollars": net_short,
        "nearest_support": nearest_support,
        "nearest_resistance": nearest_resistance,
        "battlegrounds": battlegrounds[:3],
        "narrative": narrative,
        "interpretation": f"SPY dark pool short volume at {svp:.1f}% — {pressure}. {pos_label}. {level_context}.",
    }



def _build_ta_context(brief: dict) -> dict:
    """Build rich TA consensus context with interpretation."""
    ta = brief.get("ta_consensus", {}) or {}
    if isinstance(ta, dict) and "error" in ta:
        return {"status": "unavailable", "error": ta["error"]}

    consensus = ta.get("consensus", "Unknown")
    oversold = ta.get("oversold_count", 0) or 0
    total = ta.get("total_indicators", 14) or 14
    bb_squeeze = ta.get("bb_squeeze", False)
    narrative = ta.get("narrative", "")

    squeeze_note = "BB SQUEEZE ACTIVE — volatility compression, breakout imminent." if bb_squeeze else ""
    oversold_note = f"{oversold}/{total} indicators oversold." if oversold > 0 else f"No oversold indicators among {total} tracked."

    return {
        "consensus": consensus,
        "oversold_count": oversold,
        "total_indicators": total,
        "bb_squeeze": bb_squeeze,
        "narrative": narrative,
        "interpretation": f"TA consensus: {consensus}. {oversold_note} {squeeze_note}".strip(),
    }


def _build_vol_regime_context(brief: dict) -> dict:
    """Build rich volatility regime context with tier interpretation."""
    vr = brief.get("vol_regime", {}) or {}
    if isinstance(vr, dict) and "error" in vr:
        return {"status": "unavailable", "error": vr["error"]}

    tier = vr.get("tier_label", "Unknown")
    regime = vr.get("current_regime", 0)

    tier_map = {
        1: "LOW VOL (VIX < 15) — tight stops, full position sizing ok",
        2: "MODERATE VOL (VIX 15-20) — standard positioning, watch for regime shifts",
        3: "ELEVATED VOL (VIX 20-30) — wider stops mandatory, reduce size 50%",
        4: "CRISIS VOL (VIX > 30) — hedging required, max 25% position size",
    }
    meaning = tier_map.get(regime, "Unknown regime")

    return {
        "tier_label": tier,
        "current_regime": regime,
        "interpretation": f"{tier}: {meaning}.",
    }


def _build_axlfi_context(brief: dict) -> dict:
    """Build rich AXLFI option wall context with spot-relative interpretation."""
    walls = brief.get("axlfi_walls", {}) or {}
    if isinstance(walls, dict) and "error" in walls:
        return {"status": "unavailable", "error": walls["error"]}

    call_wall = walls.get("call_wall")
    put_wall = walls.get("put_wall")
    poc = walls.get("poc")
    call_2 = walls.get("call_wall_2")
    put_2 = walls.get("put_wall_2")

    # Get spot from derivatives block for relative context
    spot = (brief.get("derivatives", {}) or {}).get("spot")

    parts = []
    if call_wall and spot:
        dist = call_wall - spot
        parts.append(f"Call wall (resistance) at ${call_wall:.0f} — ${dist:+.1f} from spot ${spot:.2f}")
    elif call_wall:
        parts.append(f"Call wall at ${call_wall:.0f}")

    if put_wall and spot:
        dist = put_wall - spot
        parts.append(f"Put wall (support) at ${put_wall:.0f} — ${dist:+.1f} from spot")
    elif put_wall:
        parts.append(f"Put wall at ${put_wall:.0f}")

    if poc:
        parts.append(f"Point of Control at ${poc:.0f}")

    # Pin detection
    pin_note = ""
    if spot and call_wall and put_wall:
        range_width = call_wall - put_wall
        if range_width > 0:
            position = (spot - put_wall) / range_width
            if position > 0.8:
                pin_note = "Price near CALL WALL — expect resistance / dealer selling."
            elif position < 0.2:
                pin_note = "Price near PUT WALL — expect support / dealer buying."
            else:
                pin_note = f"Price at {position:.0%} of wall range — neutral positioning."

    return {
        "call_wall": call_wall,
        "put_wall": put_wall,
        "poc": poc,
        "call_wall_2": call_2,
        "put_wall_2": put_2,
        "spot": spot,
        "interpretation": ". ".join(parts) + (f". {pin_note}" if pin_note else ""),
    }


def build_oracle_payload(brief: dict) -> dict:
    """Extract explicit named fields from /brief/master for Oracle context.
    All fields are dynamic — no hardcoded values."""
    safe = lambda d, *keys, default=None: (
        d.get(keys[0], {}) if len(keys) == 1
        else build_oracle_payload.__class__  # never used
    ) if d else default

    def dig(d: Any, *keys, default=None):
        for k in keys:
            if not isinstance(d, dict):
                return default
            d = d.get(k, default)
        return d

    return {
        "timestamp":   brief.get("as_of"),
        "scan_time":   brief.get("scan_time"),
        "macro_regime": {
            "regime":           dig(brief, "macro_regime", "regime"),
            "inflation_score":  dig(brief, "macro_regime", "inflation_score"),
            "growth_score":     dig(brief, "macro_regime", "growth_score"),
            "long_penalty":     dig(brief, "macro_regime", "modifier", "long_penalty", default=0),
            "short_penalty":    dig(brief, "macro_regime", "modifier", "short_penalty", default=0),
        },
        "fed": {
            "current_range": dig(brief, "fed_intelligence", "rate_path", "current_range"),
            "next_meeting":  dig(brief, "fed_intelligence", "rate_path", "next_meeting"),
            "days_away":     dig(brief, "fed_intelligence", "rate_path", "days_away"),
            "terminal_bps":  dig(brief, "fed_intelligence", "rate_path", "terminal_bps"),
        },
        "economic_veto": {
            "next_event": dig(brief, "economic_veto", "next_event"),
            "hours_away": dig(brief, "economic_veto", "hours_away"),
            "tier":       dig(brief, "economic_veto", "tier"),
        },
        "nowcast": {
            "cpi_mom":      dig(brief, "nowcast", "cpi_mom"),
            "core_cpi_mom": dig(brief, "nowcast", "core_cpi_mom"),
            "pce_mom":      dig(brief, "nowcast", "pce_mom"),
            "core_pce_mom": dig(brief, "nowcast", "core_pce_mom"),
            "cpi_yoy":      dig(brief, "nowcast", "cpi_yoy"),
        },
        "pre_signals": {
            "adp": {
                "prediction": dig(brief, "adp_prediction", "prediction"),
                "consensus":  dig(brief, "adp_prediction", "consensus"),
                "delta":      dig(brief, "adp_prediction", "delta"),
                "signal":     dig(brief, "adp_prediction", "signal"),
                "confidence": dig(brief, "adp_prediction", "confidence"),
                "edge":       dig(brief, "adp_prediction", "edge"),
            },
            "gdpnow": {
                "gdp_estimate": dig(brief, "gdp_nowcast", "gdp_estimate"),
                "consensus":    dig(brief, "gdp_nowcast", "consensus"),
                "vs_consensus": dig(brief, "gdp_nowcast", "vs_consensus"),
                "signal":       dig(brief, "gdp_nowcast", "signal"),
                "edge":         dig(brief, "gdp_nowcast", "edge"),
            },
            "jobless_claims": {
                "consensus":    dig(brief, "jobless_claims", "consensus"),
                "icsa_4wk_avg": dig(brief, "jobless_claims", "icsa_4wk_avg"),
                "delta":        dig(brief, "jobless_claims", "delta"),
                "signal":       dig(brief, "jobless_claims", "signal"),
                "confidence":   dig(brief, "jobless_claims", "confidence"),
                "edge":         dig(brief, "jobless_claims", "edge"),
            },
            "pmi": {
                "signal":     dig(brief, "pmi", "signal"),
                "confidence": dig(brief, "pmi", "confidence"),
                "edge":       dig(brief, "pmi", "edge"),
                "pmi_mfg":    dig(brief, "pmi", "series", "pmi_mfg", "signal"),
                "pmi_svcs":   dig(brief, "pmi", "series", "pmi_svcs", "signal"),
                "pmi_comp":   dig(brief, "pmi", "series", "pmi_comp", "signal"),
            },
            "current_account": {
                "consensus": dig(brief, "current_account", "consensus"),
                "delta":     dig(brief, "current_account", "delta"),
                "sigma":     dig(brief, "current_account", "sigma"),
                "signal":    dig(brief, "current_account", "signal"),
                "edge":      dig(brief, "current_account", "edge"),
            },
            "umich_sentiment": {
                "consensus":  dig(brief, "umich_sentiment", "consensus"),
                "delta":      dig(brief, "umich_sentiment", "delta"),
                "signal":     dig(brief, "umich_sentiment", "signal"),
                "confidence": dig(brief, "umich_sentiment", "confidence"),
                "edge":       dig(brief, "umich_sentiment", "edge"),
            },
            "umich_expectations": {
                "consensus":  dig(brief, "umich_expectations", "consensus"),
                "delta":      dig(brief, "umich_expectations", "delta"),
                "signal":     dig(brief, "umich_expectations", "signal"),
                "confidence": dig(brief, "umich_expectations", "confidence"),
                "edge":       dig(brief, "umich_expectations", "edge"),
            },
        },
        "kill_chain": {
            "alert_level":    dig(brief, "kill_chain_state", "alert_level"),
            "layers_active":  dig(brief, "kill_chain_state", "layers_active"),
            "confidence_cap": dig(brief, "kill_chain_state", "confidence_cap"),
            "mismatches":     dig(brief, "kill_chain_state", "mismatches_count"),
            "narrative":      dig(brief, "kill_chain_state", "narrative"),
            "layer_1":        dig(brief, "kill_chain_state", "layer_1"),
            "layer_2":        dig(brief, "kill_chain_state", "layer_2"),
            "layer_3":        dig(brief, "kill_chain_state", "layer_3"),
        },
        "derivatives": {
            # existing
            "gex_regime":             dig(brief, "derivatives", "gex_regime"),
            "total_gex":              dig(brief, "derivatives", "total_gex"),
            "put_wall":               dig(brief, "derivatives", "put_wall"),
            "call_wall":              dig(brief, "derivatives", "call_wall"),
            "spot":                   dig(brief, "derivatives", "spot"),
            "cot_spec_net":           dig(brief, "derivatives", "cot_spec_net"),
            "cot_spec_side":          dig(brief, "derivatives", "cot_spec_side"),
            "cot_divergent":          dig(brief, "derivatives", "cot_divergent"),
            # new gamma_context
            "max_pain":               dig(brief, "derivatives", "max_pain"),
            "gamma_flip":             dig(brief, "derivatives", "gamma_flip"),
            "distance_from_max_pain": dig(brief, "derivatives", "distance_from_max_pain"),
            "top_walls":              dig(brief, "derivatives", "top_walls"),
            # new levels_context (from pivots block)
            "ema_200":                dig(brief, "pivots", "ema_200"),
            "confluence_zones":       dig(brief, "pivots", "confluence_zones"),
            "next_above":             dig(brief, "pivots", "next_above"),
            "next_below":             dig(brief, "pivots", "next_below"),
        },
        "opportunities": {
            "squeeze_candidates": dig(brief, "squeeze_watchlist", "top3") or [],
        },
        "hidden_hands": {
            "politician_cluster": dig(brief, "hidden_hands", "politician_cluster"),
            "hot_tickers":        dig(brief, "hidden_hands", "hot_tickers"),
            "insider_net_usd":    dig(brief, "hidden_hands", "insider_net_usd"),
            "fed_tone":           dig(brief, "hidden_hands", "fed_tone"),
            "hawk_count":         dig(brief, "hidden_hands", "hawk_count"),
            "dove_count":         dig(brief, "hidden_hands", "dove_count"),
            "divergence_boost":   dig(brief, "hidden_hands", "divergence_boost"),
        },
        "dark_pool": _build_dark_pool_context(brief),
        "ta_consensus": _build_ta_context(brief),
        "volatility_regime": _build_vol_regime_context(brief),
        "axlfi_walls": _build_axlfi_context(brief),
        "squeeze": {
            "has_signal":         dig(brief, "squeeze_context", "has_signal"),
            "score":              dig(brief, "squeeze_context", "score"),
            "short_interest_pct": dig(brief, "squeeze_context", "short_interest_pct"),
            "days_to_cover":      dig(brief, "squeeze_context", "days_to_cover"),
            "volume_ratio":       dig(brief, "squeeze_context", "volume_ratio"),
            "price_change_5d":    dig(brief, "squeeze_context", "price_change_5d"),
        },
    }


def _payload_hash(payload: dict) -> str:
    return hashlib.md5(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()

