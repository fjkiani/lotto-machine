"""Earnings calendar / ticker."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/earnings/upcoming")
async def earnings_upcoming():
    """PUBLIC — upcoming earnings calendar."""
    def _run():
        data = _get_client().get_earnings_upcoming()
        return _require_data(data, "Upcoming earnings unavailable")
    return _safe_call(_run, "Earnings upcoming")


@router.get("/earnings/{symbol}")
async def earnings_symbol(symbol: str):
    """PUBLIC — earnings history / reaction stats for a ticker."""
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_earnings_ticker(symbol)
        return _require_data(data, f"Earnings data unavailable for {symbol}")

    return _safe_call(_run, "Earnings ticker")
