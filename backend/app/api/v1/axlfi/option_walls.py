"""Option walls routes."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/option-walls/{symbol}")
async def get_option_walls(symbol: str):
    """Full option wall data for any ticker supported by AXLFI v2 walls."""
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_option_walls(symbol)
        return _require_data(data, f"Option walls unavailable for {symbol}")

    return _safe_call(_run, "Option walls")


@router.get("/option-walls/{symbol}/today")
async def get_option_walls_today(symbol: str):
    """Today's call wall, put wall, and POC for a symbol."""
    symbol = symbol.upper()

    def _run():
        wall = _get_client().get_option_walls_today(symbol)
        if not wall:
            raise HTTPException(503, f"Today's walls unavailable for {symbol}")
        return {
            "symbol": symbol,
            "date": wall.date,
            "call_wall": wall.call_wall,
            "call_wall_2": wall.call_wall_2,
            "call_wall_3": wall.call_wall_3,
            "put_wall": wall.put_wall,
            "put_wall_2": wall.put_wall_2,
            "put_wall_3": wall.put_wall_3,
            "poc": wall.poc,
        }

    return _safe_call(_run, "Option walls today")
