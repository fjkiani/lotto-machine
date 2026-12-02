"""Market context / regime endpoint."""
import logging
from datetime import datetime
from typing import Optional

from fastapi import HTTPException, Query

from .common import context_detector
from .models import MarketContextResponse
from .router import router

logger = logging.getLogger(__name__)


@router.get("/market/context")
async def get_market_context(date: Optional[str] = Query(None, description="Date (YYYY-MM-DD), defaults to today")):
    """
    Get current market context and regime.

    Returns:
    - Market direction (UP/DOWN/CHOP)
    - Trend strength (0-100)
    - Regime classification
    - Trading recommendations
    - News sentiment
    """
    try:
        context = context_detector.analyze_market(date)

        return MarketContextResponse(
            date=context.date,
            spy_change_pct=context.spy_change_pct,
            qqq_change_pct=context.qqq_change_pct,
            vix_level=context.vix_level,
            direction=context.direction,
            trend_strength=context.trend_strength,
            news_sentiment=context.news_sentiment,
            key_headlines=context.key_headlines,
            regime=context.regime,
            favor_longs=context.favor_longs,
            favor_shorts=context.favor_shorts,
            reduce_size=context.reduce_size,
            avoid_trading=context.avoid_trading,
            reasoning=context.reasoning,
            timestamp=datetime.utcnow().isoformat()
        )

    except Exception as e:
        logger.error(f"Error fetching market context: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error fetching market context: {str(e)}")
