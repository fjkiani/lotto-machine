"""Congress routes."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/congress/trades")
async def congress_trades(limit: int = Query(100, ge=1, le=500)):
    """PUBLIC — recent congressional trades."""
    def _run():
        data = _get_client().get_congress_trades()
        data = _require_data(data, "Congress trades unavailable")
        rows = _extract_rows(data, "data", "trades", "rows")
        if rows:
            return {
                "count": min(limit, len(rows)),
                "trades": rows[:limit],
                "as_of": datetime.now().isoformat(),
            }
        return data
    return _safe_call(_run, "Congress trades")


@router.get("/congress/activity/{symbol}")
async def congress_activity_symbol(symbol: str):
    """PUBLIC — congress activity filtered for a symbol when possible."""
    symbol = symbol.upper()

    def _run():
        activity = _get_client().get_congress_activity()
        trades_payload = _get_client().get_congress_trades()
        trades = _extract_rows(trades_payload, "data", "trades", "rows")
        symbol_trades = [
            t for t in trades
            if isinstance(t, dict)
            and str(t.get("ticker") or t.get("symbol") or "").upper() == symbol
        ]
        if activity is None and not symbol_trades:
            raise HTTPException(503, f"Congress activity unavailable for {symbol}")
        return {
            "symbol": symbol,
            "activity": activity,
            "trades": symbol_trades,
            "count": len(symbol_trades),
            "as_of": datetime.now().isoformat(),
        }

    return _safe_call(_run, "Congress activity")
