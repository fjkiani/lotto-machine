"""Dashboard / signals / regime / movers."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/dashboard")
async def get_dashboard():
    """588KB master feed: index_returns, movers, signal_symbols, spy_history, strategy_metrics, tactical_allocation."""
    def _run():
        data = _get_client().get_dashboard()
        return _require_data(data, "AXLFI dashboard unavailable")
    return _safe_call(_run, "Dashboard")


@router.get("/signals")
async def get_signals():
    """Active AXLFI signal symbols — bullish/bearish dark pool accumulation alerts."""
    def _run():
        signals = _get_client().get_signal_symbols()
        return {"signals": signals, "count": len(signals), "as_of": datetime.now().isoformat()}
    return _safe_call(_run, "Signals")


@router.get("/regime")
async def get_regime():
    """
    Market regime / VIX climax tier (Tier 1-4).
    
    Returns clean regime data with VIX level and tier classification.
    Falls back to computed regime if Stockgrid unavailable.
    """
    def _run():
        client = _get_client()
        regime = client.get_volatility_regime()
        
        # If Stockgrid returns None, compute from VIX
        if regime is None:
            try:
                import yfinance as yf
                vix_data = yf.Ticker("^VIX").history(period="1d")
                if not vix_data.empty:
                    vix_level = float(vix_data["Close"].iloc[-1])
                    # Compute tier from VIX level
                    if vix_level < 15:
                        tier = 1
                        label = "LOW_VOL"
                    elif vix_level < 20:
                        tier = 2
                        label = "NORMAL"
                    elif vix_level < 28:
                        tier = 3
                        label = "ELEVATED"
                    else:
                        tier = 4
                        label = "HIGH_VOL"
                    
                    return {
                        "regime": {
                            "tier": tier,
                            "label": label,
                            "vix_level": round(vix_level, 2),
                            "source": "yfinance_fallback",
                        },
                        "as_of": datetime.now().isoformat(),
                    }
            except Exception as vix_e:
                logger.warning(f"VIX fallback failed: {vix_e}")
        
        # Return Stockgrid regime if available
        if regime is not None:
            # Normalize regime to dict if it's a string
            if isinstance(regime, str):
                regime = {"tier": regime, "label": regime, "source": "stockgrid"}
            elif isinstance(regime, dict) and "source" not in regime:
                regime["source"] = "stockgrid"
            
            return {"regime": regime, "as_of": datetime.now().isoformat()}
        
        # Last resort: return unknown
        return {
            "regime": {"tier": 0, "label": "UNKNOWN", "source": "unavailable"},
            "as_of": datetime.now().isoformat(),
        }
    
    return _safe_call(_run, "Regime")


@router.get("/movers")
async def get_movers():
    """Today's market movers: sector leaders, price gainers/losers, volume spikes."""
    def _run():
        data = _get_client().get_movers()
        return _require_data(data, "AXLFI movers unavailable")
    return _safe_call(_run, "Movers")
