"""Symbol info + ticker detail."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/info/{symbol}")
async def get_info(symbol: str):
    """Ticker metadata: price, 52W range, sector, industry, volatility."""
    def _run():
        data = _get_client().get_symbol_info(symbol.upper())
        return _require_data(data, f"Symbol info unavailable for {symbol}")
    return _safe_call(_run, "Symbol info")


# ── Ticker Detail ────────────────────────────────────────────────────────

@router.get("/detail/{symbol}")
async def get_detail(symbol: str, window: int = Query(30, ge=5, le=252)):
    """Full dark pool + short volume history for a ticker."""
    def _run():
        data = _get_client().get_ticker_detail_raw(symbol.upper(), window=window)
        return _require_data(data, f"Detail unavailable for {symbol}", pro=True)
    return _safe_call(_run, "Detail")
