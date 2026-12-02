"""GET /options/{symbol}/flow — CBOE delayed options with yfinance fallback."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict

from fastapi import HTTPException, Query

from .common import CBOEAccessDenied, fetch_cboe_chain
from .models import OptionFlow, UnusualActivity, StrikeZone, OptionsFlowResponse
from .router import router
from .yf_fallback import get_yf_options_fallback

logger = logging.getLogger(__name__)


@router.get("/options/{symbol}/flow", response_model=OptionsFlowResponse)
async def get_options_flow(
    symbol: str,
    limit: int = Query(10, ge=1, le=50, description="Number of results per category"),
):
    """
    Get options flow data for a symbol from CBOE.

    Returns most active options (by volume), unusual activity (high vol/OI),
    P/C ratio, and accumulation zones — all from real CBOE delayed data.
    Falls back to yfinance if CBOE returns 403.
    """
    symbol = symbol.upper()

    try:
        raw = fetch_cboe_chain(symbol)
    except CBOEAccessDenied:
        logger.info(f"Using yfinance fallback for {symbol} options flow")
        return get_yf_options_fallback(symbol, limit)

    data = raw.get("data", {})
    spot = float(data.get("current_price", 0))
    options = data.get("options", [])

    if not options or not spot:
        raise HTTPException(
            status_code=404,
            detail=f"No options data available for {symbol} from CBOE",
        )

    parsed = []
    for o in options:
        opt_sym = o.get("option", "")
        if not opt_sym or len(opt_sym) < 10:
            continue

        volume = int(o.get("volume", 0) or 0)
        oi = int(o.get("open_interest", 0) or 0)
        last = float(o.get("last_trade_price", 0) or 0)
        bid = float(o.get("bid", 0) or 0)
        ask = float(o.get("ask", 0) or 0)
        iv = float(o.get("iv", 0) or 0)
        delta = float(o.get("delta", 0) or 0)

        try:
            strike = int(opt_sym[-8:]) / 1000
        except (ValueError, IndexError):
            continue

        is_call = delta > 0
        option_type = "CALL" if is_call else "PUT"

        try:
            ticker_end = len(opt_sym) - 15
            if ticker_end > 0:
                date_str = opt_sym[ticker_end:ticker_end + 6]
                exp = f"20{date_str[:2]}-{date_str[2:4]}-{date_str[4:6]}"
            else:
                exp = ""
        except (ValueError, IndexError):
            exp = ""

        parsed.append({
            "symbol": symbol,
            "strike": strike,
            "expiration": exp,
            "option_type": option_type,
            "volume": volume,
            "open_interest": oi,
            "last_price": last,
            "bid": bid,
            "ask": ask,
            "iv": iv,
            "delta": delta,
        })

    if not parsed:
        raise HTTPException(
            status_code=404,
            detail=f"No valid options parsed for {symbol} from CBOE chain",
        )

    by_volume = sorted(parsed, key=lambda x: x["volume"], reverse=True)
    most_active = [
        OptionFlow(
            symbol=p["symbol"],
            strike=p["strike"],
            expiration=p["expiration"],
            option_type=p["option_type"],
            volume=p["volume"],
            open_interest=p["open_interest"],
            last_price=p["last_price"],
            bid=p["bid"],
            ask=p["ask"],
            implied_volatility=p["iv"] if p["iv"] else None,
        )
        for p in by_volume[:limit]
        if p["volume"] > 0
    ]

    unusual = []
    for p in parsed:
        if p["open_interest"] < 100:
            continue
        ratio = p["volume"] / max(p["open_interest"], 1)
        if ratio > 1.5:
            reason = f"Vol/OI: {ratio:.1f}x"
            if ratio > 5:
                reason = f"Extreme vol/OI: {ratio:.1f}x (possible sweep)"
            elif ratio > 3:
                reason = f"High vol/OI: {ratio:.1f}x (unusual accumulation)"
            unusual.append(UnusualActivity(
                symbol=p["symbol"],
                strike=p["strike"],
                expiration=p["expiration"],
                option_type=p["option_type"],
                volume=p["volume"],
                open_interest=p["open_interest"],
                volume_oi_ratio=round(ratio, 2),
                last_price=p["last_price"],
                reason=reason,
            ))

    unusual.sort(key=lambda x: x.volume_oi_ratio, reverse=True)

    call_vol = sum(p["volume"] for p in parsed if p["option_type"] == "CALL")
    put_vol = sum(p["volume"] for p in parsed if p["option_type"] == "PUT")
    call_put_ratio = round(call_vol / max(put_vol, 1), 2)

    call_zones: Dict[str, Dict] = {}
    put_zones: Dict[str, Dict] = {}

    for p in parsed:
        key = f"{p['strike']}_{p['expiration']}"
        zones = call_zones if p["option_type"] == "CALL" else put_zones

        if key not in zones:
            zones[key] = {
                "strike": p["strike"],
                "expiration": p["expiration"],
                "total_volume": 0,
                "total_oi": 0,
                "total_premium": 0.0,
                "direction": p["option_type"],
            }
        zones[key]["total_volume"] += p["volume"]
        zones[key]["total_oi"] += p["open_interest"]
        zones[key]["total_premium"] += p["last_price"] * p["volume"]

    call_zone_list = sorted(call_zones.values(), key=lambda x: x["total_volume"], reverse=True)[:limit]
    put_zone_list = sorted(put_zones.values(), key=lambda x: x["total_volume"], reverse=True)[:limit]

    accumulation = {
        "calls": [
            StrikeZone(
                strike=z["strike"],
                expiration=z["expiration"],
                total_volume=z["total_volume"],
                total_oi=z["total_oi"],
                avg_price=round(z["total_premium"] / max(z["total_volume"], 1), 2),
                direction="CALL",
            ) for z in call_zone_list if z["total_volume"] > 0
        ],
        "puts": [
            StrikeZone(
                strike=z["strike"],
                expiration=z["expiration"],
                total_volume=z["total_volume"],
                total_oi=z["total_oi"],
                avg_price=round(z["total_premium"] / max(z["total_volume"], 1), 2),
                direction="PUT",
            ) for z in put_zone_list if z["total_volume"] > 0
        ],
    }

    put_call_ratio = round(put_vol / max(call_vol, 1), 2)
    flow_items = [
        {
            "strike": p["strike"],
            "expiration": p["expiration"],
            "type": p["option_type"],
            "volume": p["volume"],
            "open_interest": p["open_interest"],
            "implied_volatility": float(p["iv"] or 0),
            "delta": float(p["delta"] or 0),
            "gamma": 0.0,
            "premium": round(p["volume"] * p["last_price"] * 100, 2),
            "unusual": p["open_interest"] >= 100 and (p["volume"] / max(p["open_interest"], 1)) > 1.5,
            "signal": f"Vol/OI {(p['volume'] / max(p['open_interest'], 1)):.1f}x"
            if p["open_interest"] >= 100 and (p["volume"] / max(p["open_interest"], 1)) > 1.5
            else None,
        }
        for p in by_volume[:max(limit * 3, 30)]
        if p["volume"] > 0
    ]

    return OptionsFlowResponse(
        symbol=symbol,
        flow=flow_items,
        summary={
            "total_call_volume": int(call_vol),
            "total_put_volume": int(put_vol),
            "put_call_ratio": put_call_ratio,
            "unusual_count": len(unusual),
        },
        most_active=most_active,
        unusual_activity=unusual[:limit],
        call_put_ratio=call_put_ratio,
        accumulation_zones=accumulation,
        sweeps=[],
        source="cboe",
        timestamp=datetime.now(),
    )
