"""Short interest routes."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/short-interest/leaderboard")
async def short_interest_leaderboard(limit: int = Query(50, ge=1, le=200)):
    """PUBLIC — short-interest leaderboard."""
    def _run():
        data = _get_client().get_short_interest_leaderboard()
        data = _require_data(data, "Short-interest leaderboard unavailable")
        rows = _extract_rows(data, "data", "rows", "leaderboard", "tickers")
        if rows:
            return {
                "count": min(limit, len(rows)),
                "data": rows[:limit],
                "as_of": datetime.now().isoformat(),
                "raw_keys": list(data.keys()) if isinstance(data, dict) else None,
            }
        return data
    return _safe_call(_run, "SI leaderboard")


@router.get("/short-interest/fails")
async def short_interest_fails(limit: int = Query(50, ge=1, le=200)):
    """PUBLIC — fails-to-deliver overview."""
    def _run():
        data = _get_client().get_short_interest_fails()
        data = _require_data(data, "Short-interest fails unavailable")
        rows = _extract_rows(data, "data", "rows", "fails", "tickers")
        if rows:
            return {
                "count": min(limit, len(rows)),
                "data": rows[:limit],
                "as_of": datetime.now().isoformat(),
            }
        return data
    return _safe_call(_run, "SI fails")


@router.get("/short-interest/{symbol}")
async def short_interest_symbol(symbol: str):
    """PUBLIC — short-interest history for a ticker."""
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_short_interest_ticker(symbol)
        return _require_data(data, f"Short interest unavailable for {symbol}")

    return _safe_call(_run, "SI ticker")
