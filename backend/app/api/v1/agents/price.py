"""Price context route."""
import logging

from .router import router

logger = logging.getLogger(__name__)

@router.get("/price/context/{symbol}")
async def get_price_context(symbol: str):
    """Get cached price context (1d/5d/20d changes, volume, range position)."""
    try:
        from live_monitoring.enrichment.price_context_provider import PriceContextProvider
        pcp = PriceContextProvider()
        return pcp.get_context(symbol)
    except Exception as e:
        logger.error(f"Error getting price context for {symbol}: {e}")
        return {"symbol": symbol.upper(), "has_data": False, "error": str(e)}
