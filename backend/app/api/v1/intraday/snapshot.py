"""Intraday snapshot HTTP endpoint."""
import asyncio
import json
import logging
import os

from .common import SNAPSHOT_PATH
from .hydrate import hydrate_with_live_data
from .router import router

logger = logging.getLogger(__name__)


@router.get("/snapshot")
async def get_snapshot():
    """
    Return current intraday snapshot (written by IntradayGuardian every 15 min).
    When spy_price, spy_call_wall, or spy_put_wall are zeros or missing,
    hydrates asynchronously with live data from StockgridClient and yfinance.
    """
    if os.path.exists(SNAPSHOT_PATH):
        try:
            with open(SNAPSHOT_PATH) as f:
                snapshot = json.load(f)
            return await asyncio.to_thread(hydrate_with_live_data, snapshot)
        except Exception as e:
            logger.error(f"Failed to read snapshot: {e}")

    default_snapshot = {
        "market_open": False,
        "spy_price": 0,
        "spy_call_wall": 0,
        "spy_put_wall": 0,
        "spy_poc": 0,
    }
    return await asyncio.to_thread(hydrate_with_live_data, default_snapshot)
