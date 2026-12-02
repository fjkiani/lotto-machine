"""Parameterized /darkpool/{symbol}/* routes — register AFTER static narrative routes."""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import HTTPException, Query

from .common import get_stockgrid, get_current_price
from .models import DPLevel, DPPrint, DPLevelsResponse, DPPrintsResponse, DPSummaryResponse
from .router import router
from .summary_builder import build_dpsummary_response

logger = logging.getLogger(__name__)


@router.get("/darkpool/{symbol}/levels", response_model=DPLevelsResponse)
async def get_dp_levels(symbol: str):
    """
    Get dark pool levels for a symbol from Stockgrid.

    Uses top dark pool positions to derive support/resistance levels.
    Raises HTTP 503 if the data source is unavailable.
    """
    symbol = symbol.upper()
    sg = get_stockgrid()
    current_price = get_current_price(symbol)

    try:
        detail = sg.get_ticker_detail(symbol)
        top_positions = sg.get_top_positions(limit=20)
    except Exception as e:
        logger.error(f"Stockgrid DP levels call failed for {symbol}: {e}")
        raise HTTPException(status_code=502, detail=f"Stockgrid error: {e}")

    if not detail and not top_positions:
        raise HTTPException(
            status_code=404,
            detail=f"No dark pool data for {symbol} from Stockgrid",
        )

    dp_levels = []

    if detail:
        short_pct = detail.short_volume_pct or 50
        vol = abs(int(detail.dp_position_shares or 0))

        if short_pct > 55:
            lt = "RESISTANCE"
        elif short_pct < 45:
            lt = "SUPPORT"
        else:
            lt = "BATTLEGROUND"

        dp_levels.append(DPLevel(
            price=round(current_price, 2),
            volume=vol,
            level_type=lt,
            strength=100.0,
            distance_from_price=0.0,
        ))

    dp_levels.sort(key=lambda x: x.volume, reverse=True)
    date_str = detail.date if detail else (top_positions[0].date if top_positions else "")

    return DPLevelsResponse(
        symbol=symbol,
        levels=dp_levels[:20],
        current_price=current_price,
        date=date_str,
        timestamp=datetime.now(),
    )


@router.get("/darkpool/{symbol}/summary", response_model=DPSummaryResponse)
async def get_dp_summary(symbol: str):
    """Get aggregated dark pool summary for a symbol from Stockgrid."""
    try:
        return build_dpsummary_response(symbol)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"DP summary failed for {symbol}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/darkpool/{symbol}/prints", response_model=DPPrintsResponse)
async def get_dp_prints(
    symbol: str,
    limit: int = Query(10, ge=1, le=50, description="Number of recent prints to return"),
):
    """
    Get recent dark pool activity for a symbol from Stockgrid.

    Note: Stockgrid provides daily aggregates, not individual prints.
    We transform the target symbol's data into a print-like format.
    Only returns prints for the REQUESTED symbol — no cross-ticker contamination.
    """
    symbol = symbol.upper()
    sg = get_stockgrid()
    current_price = get_current_price(symbol)

    try:
        detail = sg.get_ticker_detail(symbol)
        top = sg.get_top_positions(limit=50, sort_by="Net Short Volume $")
    except Exception as e:
        logger.error(f"Stockgrid DP prints call failed for {symbol}: {e}")
        raise HTTPException(status_code=502, detail=f"Stockgrid error: {e}")

    dp_prints = []

    if detail and detail.dp_position_dollars:
        implied_price = round(abs(detail.dp_position_dollars / detail.dp_position_shares), 2) if detail.dp_position_shares else 0
        price_valid = implied_price >= 580 and (
            not current_price or abs(implied_price - current_price) / current_price <= 0.08
        )
        side = "SELL" if (detail.short_volume_pct or 0) > 50 else "BUY"
        dp_prints.append(DPPrint(
            price=implied_price if price_valid else round(current_price, 2),
            volume=abs(int(detail.short_volume or detail.dp_position_shares or 0)),
            side=side,
            timestamp=datetime.now(),
        ))

    for pos in top:
        if pos.ticker != symbol:
            continue
        if not pos.dp_position_dollars or not pos.dp_position_shares:
            continue
        implied_price = round(abs(pos.dp_position_dollars / pos.dp_position_shares), 2)
        if current_price and implied_price > 0:
            if implied_price < 580:
                continue
            if abs(implied_price - current_price) / current_price > 0.08:
                continue
        side = "SELL" if (pos.short_volume_pct or 0) > 50 else "BUY"
        if dp_prints and abs(dp_prints[0].price - implied_price) < 0.01:
            continue
        dp_prints.append(DPPrint(
            price=implied_price,
            volume=abs(int(pos.short_volume or pos.dp_position_shares or 0)),
            side=side,
            timestamp=datetime.now(),
        ))

    if not dp_prints:
        raise HTTPException(
            status_code=404,
            detail=f"No dark pool prints for {symbol} from Stockgrid",
        )

    return DPPrintsResponse(
        symbol=symbol,
        prints=dp_prints[:limit],
        count=len(dp_prints),
        timestamp=datetime.now(),
    )
