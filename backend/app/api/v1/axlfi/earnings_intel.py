"""Earnings kill-chain intel."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/earnings-intel")
async def get_earnings_intel(tickers: str = Query(..., description="Comma-separated tickers")):
    """Combined DP + option walls + signals intelligence for earnings targets."""
    def _run():
        ticker_list = [t.strip().upper() for t in tickers.split(",") if t.strip()]
        if not ticker_list:
            raise HTTPException(400, "No tickers provided")
        if len(ticker_list) > 10:
            raise HTTPException(400, "Max 10 tickers per request")
        return _get_client().get_earnings_intel(ticker_list)
    return _safe_call(_run, "Earnings intel")
