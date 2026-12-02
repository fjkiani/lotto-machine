"""Market snapshot."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/snapshot")
async def get_snapshot():
    """Quick SPY/QQQ/IWM prices without yfinance latency."""
    def _run():
        data = _get_client().get_market_snapshot()
        return _require_data(data, "Market snapshot unavailable")
    return _safe_call(_run, "Snapshot")
