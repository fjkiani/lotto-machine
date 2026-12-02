"""Institutions routes."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/institutions/consensus")
async def institutions_consensus():
    """
    Pro — GET /institutions/consensus.
    Returns 13F consensus: bought vs sold tickers. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_institutions_consensus()
        return _require_data(data, "Institutions consensus unavailable (Pro)", pro=True)
    return _safe_call(_run, "Institutions consensus")


@router.get("/institutions/{symbol}")
async def institutions_symbol(symbol: str):
    """PUBLIC — institutions holdings/activity for a ticker."""
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_institutions_ticker(symbol)
        return _require_data(data, f"Institutions data unavailable for {symbol}")

    return _safe_call(_run, "Institutions ticker")
