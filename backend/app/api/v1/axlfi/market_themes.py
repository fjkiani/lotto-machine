"""Themes / sectors / oil / nowcast / breadth."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/themes")
async def themes():
    """PUBLIC — thematic baskets."""
    def _run():
        data = _get_client().get_market_themes()
        return _require_data(data, "Themes unavailable")
    return _safe_call(_run, "Themes")


@router.get("/sectors")
async def sectors():
    """PUBLIC — sector performance list."""
    def _run():
        data = _get_client().get_market_sectors()
        return _require_data(data, "Sectors unavailable")
    return _safe_call(_run, "Sectors")


@router.get("/oil")
async def oil():
    """PUBLIC — oil overview + prices (best-effort merge)."""
    def _run():
        overview = _get_client().get_oil_overview()
        prices = _get_client().get_oil_prices()
        if overview is None and prices is None:
            raise HTTPException(503, "Oil data unavailable")
        return {
            "overview": overview,
            "prices": prices,
            "as_of": datetime.now().isoformat(),
        }
    return _safe_call(_run, "Oil")


@router.get("/nowcast/gdp")
async def nowcast_gdp():
    """PUBLIC — GDP nowcast."""
    def _run():
        data = _get_client().get_nowcast_gdp()
        return _require_data(data, "GDP nowcast unavailable")
    return _safe_call(_run, "Nowcast GDP")


@router.get("/breadth-signals")
async def breadth_signals():
    """PUBLIC — breadth signals (distinct from /market/breadth)."""
    def _run():
        data = _get_client().get_breadth_signals()
        return _require_data(data, "Breadth signals unavailable")
    return _safe_call(_run, "Breadth signals")
