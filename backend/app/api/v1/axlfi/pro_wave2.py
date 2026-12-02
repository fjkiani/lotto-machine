"""Wave 2 Pro intelligence endpoints."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/regime/state")
async def regime_state():
    """
    Pro — GET /regime/state.
    Returns current regime tier (Tier 1-4), level, long flag, long_share_pct.
    403 → 404 (fail-closed, do not invent regime).
    """
    def _run():
        data = _get_client().get_regime_state()
        return _require_data(data, "Regime state unavailable (Pro)", pro=True)
    return _safe_call(_run, "Regime state")


@router.get("/themes/{book}")
async def themes_book(book: str):
    """
    Pro — GET /themes/{momentum|long|short}.
    Returns themed stock book. Other book names rejected.
    """
    name = (book or "").strip().lower()
    if name not in ("momentum", "long", "short"):
        raise HTTPException(400, f"Invalid theme book: {book}. Use momentum, long, or short.")

    def _run():
        data = _get_client().get_themes_book(name)
        return _require_data(data, f"Theme book '{name}' unavailable (Pro)", pro=True)
    return _safe_call(_run, f"Themes {name}")


@router.get("/leadership/leaders")
async def leadership_leaders():
    """
    Pro — GET /leadership/leaders.
    Returns market leadership screen. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_leadership_leaders()
        return _require_data(data, "Leadership leaders unavailable (Pro)", pro=True)
    return _safe_call(_run, "Leadership leaders")


@router.get("/backtester/metrics")
async def backtester_metrics():
    """
    Pro — GET /backtester/metrics.
    Returns backtester performance metrics. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_backtester_metrics()
        return _require_data(data, "Backtester metrics unavailable (Pro)", pro=True)
    return _safe_call(_run, "Backtester metrics")


@router.get("/backtester/holdings")
async def backtester_holdings():
    """
    Pro — GET /backtester/holdings.
    Returns backtester current holdings. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_backtester_holdings()
        return _require_data(data, "Backtester holdings unavailable (Pro)", pro=True)
    return _safe_call(_run, "Backtester holdings")


@router.get("/charts/{symbol}/fundamentals")
async def charts_fundamentals(symbol: str):
    """
    Pro — GET /charts/{symbol}/fundamentals.
    Returns ticker fundamentals (P/E, revenue, margins). 403 → 404 (fail-closed).
    """
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_ticker_fundamentals(symbol)
        return _require_data(data, f"Fundamentals unavailable for {symbol} (Pro)", pro=True)
    return _safe_call(_run, f"Fundamentals {symbol}")
