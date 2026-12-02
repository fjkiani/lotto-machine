"""Yahoo Finance options fallback when CBOE returns 403."""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import HTTPException

from .models import OptionFlow, UnusualActivity, OptionsFlowResponse

logger = logging.getLogger(__name__)


def get_yf_options_fallback(symbol: str, limit: int = 10) -> OptionsFlowResponse:
    """Get options flow using yfinance as fallback when CBOE returns 403."""
    try:
        from live_monitoring.enrichment.apis.yf_options_fallback import get_yf_options_client

        yf_client = get_yf_options_client()
        chain = yf_client.get_options_chain(symbol)

        if "error" in chain:
            raise HTTPException(
                status_code=503,
                detail=f"Options data unavailable for {symbol}: {chain['error']}",
            )

        spot = chain["spot_price"]
        calls = chain.get("calls", [])
        puts = chain.get("puts", [])

        most_active = []
        for opt in sorted(calls + puts, key=lambda x: x.get("volume", 0), reverse=True)[:limit]:
            if opt.get("volume", 0) > 0:
                most_active.append(OptionFlow(
                    symbol=symbol,
                    strike=opt["strike"],
                    expiration=chain.get("expiration", ""),
                    option_type="CALL" if opt.get("delta", 0) > 0 else "PUT",
                    volume=opt["volume"],
                    open_interest=opt["openInterest"],
                    last_price=opt["lastPrice"],
                    bid=opt["bid"],
                    ask=opt["ask"],
                    implied_volatility=opt.get("impliedVolatility"),
                ))

        unusual = []
        for opt in calls + puts:
            oi = opt.get("openInterest", 0)
            vol = opt.get("volume", 0)
            if oi >= 100 and vol > 0:
                ratio = vol / max(oi, 1)
                if ratio > 1.5:
                    reason = f"Vol/OI: {ratio:.1f}x"
                    if ratio > 5:
                        reason = f"Extreme vol/OI: {ratio:.1f}x (possible sweep)"
                    elif ratio > 3:
                        reason = f"High vol/OI: {ratio:.1f}x (unusual accumulation)"
                    unusual.append(UnusualActivity(
                        symbol=symbol,
                        strike=opt["strike"],
                        expiration=chain.get("expiration", ""),
                        option_type="CALL" if opt.get("delta", 0) > 0 else "PUT",
                        volume=vol,
                        open_interest=oi,
                        volume_oi_ratio=round(ratio, 2),
                        last_price=opt["lastPrice"],
                        reason=reason,
                    ))

        unusual.sort(key=lambda x: x.volume_oi_ratio, reverse=True)

        call_vol = sum(c.get("volume", 0) for c in calls)
        put_vol = sum(p.get("volume", 0) for p in puts)
        call_put_ratio = round(call_vol / max(put_vol, 1), 2)
        put_call_ratio = round(put_vol / max(call_vol, 1), 2)
        exp_str = chain.get("expiration", "")

        flow_items = []
        for opt in sorted(calls + puts, key=lambda x: x.get("volume", 0), reverse=True)[:max(limit * 3, 30)]:
            vol = int(opt.get("volume", 0) or 0)
            if vol <= 0:
                continue
            oi = int(opt.get("openInterest", 0) or 0)
            last_px = float(opt.get("lastPrice", 0) or 0)
            iv_val = float(opt.get("impliedVolatility", 0) or 0)
            delta_val = float(opt.get("delta", 0) or 0)
            gamma_val = float(opt.get("gamma", 0) or 0)
            opt_type = "CALL" if delta_val >= 0 else "PUT"
            ratio = vol / max(oi, 1) if oi >= 100 else 0.0
            is_unusual = oi >= 100 and ratio > 1.5
            flow_items.append({
                "strike": float(opt["strike"]),
                "expiration": exp_str,
                "type": opt_type,
                "volume": vol,
                "open_interest": oi,
                "implied_volatility": iv_val,
                "delta": delta_val,
                "gamma": gamma_val,
                "premium": round(vol * last_px * 100, 2),
                "unusual": is_unusual,
                "signal": f"Vol/OI {ratio:.1f}x" if is_unusual else None,
            })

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
            accumulation_zones={"calls": [], "puts": []},
            sweeps=[],
            source="yfinance_live",
            timestamp=datetime.now(),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"YF options fallback failed for {symbol}: {e}")
        raise HTTPException(
            status_code=503,
            detail=f"Options data unavailable for {symbol} (CBOE and yfinance both failed)",
        )
