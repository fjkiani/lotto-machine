"""Politicians / congress trades route."""
import logging
from datetime import datetime

from .router import router

logger = logging.getLogger(__name__)

@router.get("/politicians/trades")
async def get_politicians_trades(limit: int = 100):
    """Live Congressional / Politician trades via StockgridClient (AXLFI v2)."""
    try:
        from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
        client = StockgridClient()
        payload = client.get_congress_trades() or {}
        rows = (
            payload.get("trades")
            or payload.get("data")
            or payload.get("rows")
            or (payload if isinstance(payload, list) else [])
        )
        return {
            "count": min(limit, len(rows)),
            "trades": rows[:limit],
            "source": "axlfi_congress_v2",
            "timestamp": datetime.now().isoformat(),
        }
    except Exception as e:
        logger.error(f"Error fetching politician trades: {e}")
        return {"count": 0, "trades": [], "error": str(e)}
