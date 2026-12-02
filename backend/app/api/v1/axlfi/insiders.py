"""Insiders routes (Pro)."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/insiders/overview")
async def insiders_overview():
    """Pro-gated insiders overview. Fail-closed on 403/paywall."""
    def _run():
        data = _get_client().get_insiders_overview()
        return _require_data(data, "Insiders overview unavailable (Pro)", pro=True)
    return _safe_call(_run, "Insiders overview")


@router.get("/insiders/clusters")
async def insiders_clusters():
    """
    Pro — GET /insiders/clusters.
    Returns insider cluster buy signals. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_insiders_clusters()
        return _require_data(data, "Insiders clusters unavailable (Pro)", pro=True)
    return _safe_call(_run, "Insiders clusters")


@router.get("/insiders/trades")
async def insiders_trades(limit: int = Query(50, ge=1, le=200)):
    """
    Pro — GET /insiders/trades.
    Returns recent insider trades. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_insiders_trades(limit=limit)
        return _require_data(data, "Insiders trades unavailable (Pro)", pro=True)
    return _safe_call(_run, "Insiders trades")


@router.get("/insiders/{symbol}")
async def insiders_symbol(symbol: str):
    """Pro-gated insiders for a ticker. Fail-closed on 403/paywall."""
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_insiders_ticker(symbol)
        return _require_data(data, f"Insiders unavailable for {symbol} (Pro)", pro=True)

    return _safe_call(_run, "Insiders ticker")
