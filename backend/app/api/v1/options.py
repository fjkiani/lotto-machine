"""
Options Flow API Endpoints

Provides options flow data, most active options, unusual activity, and accumulation zones.

Data source: CBOE free delayed options API (no auth, no key, ~15 min delay).
Fallback: Yahoo Finance via yfinance when CBOE returns 403.
"""

import logging
from typing import List, Dict, Optional
from datetime import datetime
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter()

# ---------------------------------------------------------------------------
# Shared CBOE session (lazy init)
# ---------------------------------------------------------------------------

_session = None


def _get_session():
    """Get or create a requests Session for CBOE API."""
    global _session
    if _session is None:
        import requests
        _session = requests.Session()
        _session.headers.update({
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json",
        })
    return _session


CBOE_BASE = "https://cdn.cboe.com/api/global/delayed_quotes/options"

# CBOE uses underscore prefix for indices
TICKER_MAP = {
    "SPX": "_SPX", "NDX": "_NDX", "RUT": "_RUT", "VIX": "_VIX",
    "SPY": "SPY", "QQQ": "QQQ", "IWM": "IWM", "AAPL": "AAPL",
    "TSLA": "TSLA", "NVDA": "NVDA", "AMZN": "AMZN", "MSFT": "MSFT",
    "META": "META", "GOOG": "GOOG", "AMD": "AMD",
}


class CBOEAccessDenied(Exception):
    """Raised when CBOE returns 403."""
    pass


def _fetch_cboe_chain(symbol: str) -> Dict:
    """Fetch raw options chain from CBOE. Raises CBOEAccessDenied on 403."""
    cboe_ticker = TICKER_MAP.get(symbol.upper(), symbol.upper())
    url = f"{CBOE_BASE}/{cboe_ticker}.json"
    session = _get_session()

    try:
        r = session.get(url, timeout=15)
        if r.status_code == 403:
            logger.warning(f"CBOE returned 403 for {symbol}, will use yfinance fallback")
            raise CBOEAccessDenied(f"CBOE access denied for {symbol}")
        r.raise_for_status()
        return r.json()
    except CBOEAccessDenied:
        raise
    except Exception as e:
        if "403" in str(e):
            raise CBOEAccessDenied(f"CBOE access denied for {symbol}")
        logger.error(f"CBOE options chain fetch failed for {symbol}: {e}")
        raise HTTPException(
            status_code=502,
            detail=f"CBOE options API error for {symbol}: {e}"
        )


def _get_yf_options_fallback(symbol: str, limit: int = 10) -> "OptionsFlowResponse":
    """Get options flow using yfinance as fallback when CBOE returns 403."""
    try:
        from live_monitoring.enrichment.apis.yf_options_fallback import get_yf_options_client
        
        yf_client = get_yf_options_client()
        chain = yf_client.get_options_chain(symbol)
        
        if 'error' in chain:
            raise HTTPException(
                status_code=503,
                detail=f"Options data unavailable for {symbol}: {chain['error']}"
            )
        
        spot = chain['spot_price']
        calls = chain.get('calls', [])
        puts = chain.get('puts', [])
        
        most_active = []
        for opt in sorted(calls + puts, key=lambda x: x.get('volume', 0), reverse=True)[:limit]:
            if opt.get('volume', 0) > 0:
                most_active.append(OptionFlow(
                    symbol=symbol,
                    strike=opt['strike'],
                    expiration=chain.get('expiration', ''),
                    option_type='CALL' if opt.get('delta', 0) > 0 else 'PUT',
                    volume=opt['volume'],
                    open_interest=opt['openInterest'],
                    last_price=opt['lastPrice'],
                    bid=opt['bid'],
                    ask=opt['ask'],
                    implied_volatility=opt.get('impliedVolatility'),
                ))
        
        unusual = []
        for opt in calls + puts:
            oi = opt.get('openInterest', 0)
            vol = opt.get('volume', 0)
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
                        strike=opt['strike'],
                        expiration=chain.get('expiration', ''),
                        option_type='CALL' if opt.get('delta', 0) > 0 else 'PUT',
                        volume=vol,
                        open_interest=oi,
                        volume_oi_ratio=round(ratio, 2),
                        last_price=opt['lastPrice'],
                        reason=reason,
                    ))
        
        unusual.sort(key=lambda x: x.volume_oi_ratio, reverse=True)
        
        call_vol = sum(c.get('volume', 0) for c in calls)
        put_vol = sum(p.get('volume', 0) for p in puts)
        call_put_ratio = round(call_vol / max(put_vol, 1), 2)
        put_call_ratio = round(put_vol / max(call_vol, 1), 2)
        exp_str = chain.get('expiration', '')

        flow_items = []
        for opt in sorted(calls + puts, key=lambda x: x.get('volume', 0), reverse=True)[:max(limit * 3, 30)]:
            vol = int(opt.get('volume', 0) or 0)
            if vol <= 0:
                continue
            oi = int(opt.get('openInterest', 0) or 0)
            last_px = float(opt.get('lastPrice', 0) or 0)
            iv_val = float(opt.get('impliedVolatility', 0) or 0)
            delta_val = float(opt.get('delta', 0) or 0)
            gamma_val = float(opt.get('gamma', 0) or 0)
            opt_type = 'CALL' if delta_val >= 0 else 'PUT'
            ratio = vol / max(oi, 1) if oi >= 100 else 0.0
            is_unusual = oi >= 100 and ratio > 1.5
            flow_items.append({
                'strike': float(opt['strike']),
                'expiration': exp_str,
                'type': opt_type,
                'volume': vol,
                'open_interest': oi,
                'implied_volatility': iv_val,
                'delta': delta_val,
                'gamma': gamma_val,
                'premium': round(vol * last_px * 100, 2),
                'unusual': is_unusual,
                'signal': f"Vol/OI {ratio:.1f}x" if is_unusual else None,
            })

        return OptionsFlowResponse(
            symbol=symbol,
            flow=flow_items,
            summary={
                'total_call_volume': int(call_vol),
                'total_put_volume': int(put_vol),
                'put_call_ratio': put_call_ratio,
                'unusual_count': len(unusual),
            },
            most_active=most_active,
            unusual_activity=unusual[:limit],
            call_put_ratio=call_put_ratio,
            accumulation_zones={'calls': [], 'puts': []},
            sweeps=[],
            source='yfinance_live',
            timestamp=datetime.now(),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"YF options fallback failed for {symbol}: {e}")
        raise HTTPException(
            status_code=503,
            detail=f"Options data unavailable for {symbol} (CBOE and yfinance both failed)"
        )


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class OptionFlow(BaseModel):
    """Most active option"""
    symbol: str
    strike: float
    expiration: str
    option_type: str = Field(..., description="CALL or PUT")
    volume: int
    open_interest: int
    last_price: float
    bid: float
    ask: float
    implied_volatility: Optional[float] = None


class UnusualActivity(BaseModel):
    """Unusual options activity"""
    symbol: str
    strike: float
    expiration: str
    option_type: str = Field(..., description="CALL or PUT")
    volume: int
    open_interest: int
    volume_oi_ratio: float
    last_price: float
    reason: str = Field(..., description="Why it's unusual")


class StrikeZone(BaseModel):
    """Call/Put accumulation zone"""
    strike: float
    expiration: str
    total_volume: int
    total_oi: int
    avg_price: float
    direction: str = Field(..., description="CALL or PUT")


class Sweep(BaseModel):
    """Options sweep"""
    symbol: str
    strike: float
    expiration: str
    option_type: str = Field(..., description="CALL or PUT")
    contracts: int
    premium: float
    timestamp: datetime


class OptionsFlowResponse(BaseModel):
    """Options flow response"""
    symbol: str
    flow: List[Dict] = Field(default_factory=list, description="Unified options flow rows for frontend table")
    summary: Optional[Dict] = Field(default=None, description="Aggregated call/put volume, P/C ratio, unusual count")
    most_active: List[OptionFlow] = Field(default_factory=list)
    unusual_activity: List[UnusualActivity] = Field(default_factory=list)
    call_put_ratio: float = Field(..., description="Call/Put volume ratio")
    accumulation_zones: Dict[str, List[StrikeZone]] = Field(
        default_factory=dict,
        description="calls and puts accumulation zones"
    )
    sweeps: List[Sweep] = Field(default_factory=list)
    source: str = "cboe"
    timestamp: datetime


# ---------------------------------------------------------------------------
# Routes — powered by CBOE free delayed options API
# ---------------------------------------------------------------------------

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
        raw = _fetch_cboe_chain(symbol)
    except CBOEAccessDenied:
        logger.info(f"Using yfinance fallback for {symbol} options flow")
        return _get_yf_options_fallback(symbol, limit)

    data = raw.get("data", {})
    spot = float(data.get("current_price", 0))
    options = data.get("options", [])

    if not options or not spot:
        raise HTTPException(
            status_code=404,
            detail=f"No options data available for {symbol} from CBOE"
        )

    # Parse all options into structured records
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

        # Parse strike from CBOE symbol (last 8 chars / 1000)
        try:
            strike = int(opt_sym[-8:]) / 1000
        except (ValueError, IndexError):
            continue

        # Determine call/put from delta sign (or symbol pattern)
        is_call = delta > 0
        option_type = "CALL" if is_call else "PUT"

        # Parse expiration from symbol (YYMMDD at positions after ticker)
        try:
            # OCC format: SYMBOL + YYMMDD + C/P + strike
            # Find the date portion
            ticker_end = len(opt_sym) - 15  # 6 date + 1 type + 8 strike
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
            detail=f"No valid options parsed for {symbol} from CBOE chain"
        )

    # ── Most Active (by volume) ──────────────────────────────────────────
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

    # ── Unusual Activity (volume/OI > 1.5 threshold) ─────────────────────
    unusual = []
    for p in parsed:
        if p["open_interest"] < 100:
            continue  # skip illiquid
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

    # ── Call/Put Volume Ratio ─────────────────────────────────────────────
    call_vol = sum(p["volume"] for p in parsed if p["option_type"] == "CALL")
    put_vol = sum(p["volume"] for p in parsed if p["option_type"] == "PUT")
    call_put_ratio = round(call_vol / max(put_vol, 1), 2)

    # ── Accumulation Zones ────────────────────────────────────────────────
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
        sweeps=[],  # CBOE delayed data doesn't include real-time sweep detection
        source="cboe",
        timestamp=datetime.now(),
    )
