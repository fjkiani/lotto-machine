"""
🛡️ INTRADAY SNAPSHOT API
Serves /tmp/intraday_snapshot.json to the frontend.
Hydrates with live SPY data when values are zeros/missing.
"""

from fastapi import APIRouter
import json
import logging
import os

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/intraday", tags=["intraday"])

SNAPSHOT_PATH = "/tmp/intraday_snapshot.json"


def _hydrate_with_live_data(snapshot: dict) -> dict:
    """
    Hydrate snapshot with live SPY data when values are zeros or missing.
    Uses StockgridClient for option walls, yfinance for spot price.
    """
    spy_price = snapshot.get("spy_price", 0)
    spy_call_wall = snapshot.get("spy_call_wall", 0)
    spy_put_wall = snapshot.get("spy_put_wall", 0)

    # If all values present and non-zero, return as-is
    if spy_price > 0 and spy_call_wall > 0 and spy_put_wall > 0:
        return snapshot

    # Fetch live option walls from StockgridClient
    if spy_call_wall == 0 or spy_put_wall == 0:
        try:
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
            client = StockgridClient(cache_ttl=120)
            walls = client.get_option_walls_today("SPY")
            if walls:
                snapshot["spy_call_wall"] = walls.call_wall or snapshot.get("spy_call_wall", 0)
                snapshot["spy_put_wall"] = walls.put_wall or snapshot.get("spy_put_wall", 0)
                snapshot["spy_poc"] = walls.poc or snapshot.get("spy_poc", 0)
                snapshot["_live_walls_source"] = "stockgrid"
        except Exception as e:
            logger.warning(f"StockgridClient wall fetch failed during hydration: {e}")

    # Fetch live SPY price from yfinance
    if spy_price == 0:
        try:
            import yfinance as yf
            ticker = yf.Ticker("SPY")
            hist = ticker.history(period="1d", interval="1m")
            if hist is not None and not hist.empty:
                snapshot["spy_price"] = round(float(hist["Close"].iloc[-1]), 2)
                snapshot["_live_price_source"] = "yfinance"
        except Exception as e:
            logger.warning(f"yfinance SPY price fetch failed during hydration: {e}")

    return snapshot


@router.get("/snapshot")
async def get_snapshot():
    """
    Return current intraday snapshot (written by IntradayGuardian every 15 min).
    When spy_price, spy_call_wall, or spy_put_wall are zeros or missing,
    hydrates with live data from StockgridClient and yfinance.
    """
    if os.path.exists(SNAPSHOT_PATH):
        try:
            with open(SNAPSHOT_PATH) as f:
                snapshot = json.load(f)
            # Hydrate with live data if values are zeros
            return _hydrate_with_live_data(snapshot)
        except Exception as e:
            logger.error(f"Failed to read snapshot: {e}")

    # No snapshot file — return defaults with live data attempt
    default_snapshot = {
        "thesis_valid": True,
        "market_open": False,
        "spy_price": 0,
        "spy_call_wall": 0,
        "spy_put_wall": 0,
        "spy_poc": 0,
        "error": "No snapshot yet — guardian starts at 9:30 AM ET",
    }
    return _hydrate_with_live_data(default_snapshot)
