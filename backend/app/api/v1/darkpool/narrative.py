"""Static darkpool routes — MUST register before {symbol} parameterized routes."""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import HTTPException, Query

from .common import get_stockgrid
from .router import router

logger = logging.getLogger(__name__)


@router.get("/darkpool/narrative")
async def get_dp_narrative():
    """
    Multi-ticker dark pool narrative — SPY vs QQQ vs IWM comparison.
    Uses the source's get_narrative() for rich dollar-value prose.
    """
    sg = get_stockgrid()
    try:
        narrative = sg.get_narrative()
        return {
            "narrative": narrative,
            "timestamp": datetime.now().isoformat(),
        }
    except Exception as e:
        logger.error(f"DP narrative failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"DP narrative failed: {e}")


@router.get("/darkpool/top-positions")
async def get_dp_top_positions(
    limit: int = Query(10, ge=1, le=50, description="Number of top positions"),
    sort_by: str = Query("Net Short Volume $", description="Sort field"),
):
    """
    Top dark pool positions by dollar value with short vol % per ticker.

    Note: The AXLFI leaderboard API returns short_volume_percent=None when
    sorted by dark_pool_position_dollars. We enrich missing values from
    the per-ticker endpoint.
    """
    sg = get_stockgrid()
    try:
        positions = sg.get_top_positions(limit=limit, sort_by=sort_by)

        result = []
        for p in positions:
            svp = p.short_volume_pct
            if not svp and len(result) < 15:
                try:
                    detail = sg.get_ticker_detail(p.ticker)
                    if detail and detail.short_volume_pct:
                        svp = detail.short_volume_pct
                except Exception:
                    pass

            result.append({
                "ticker": p.ticker,
                "dp_position_dollars": p.dp_position_dollars,
                "dp_position_shares": p.dp_position_shares,
                "short_volume_pct": svp,
                "net_short_volume": getattr(p, "net_short_volume", None),
                "date": p.date,
            })

        return {
            "positions": result,
            "count": len(result),
            "timestamp": datetime.now().isoformat(),
        }
    except Exception as e:
        logger.error(f"DP top positions failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"DP top positions failed: {e}")
