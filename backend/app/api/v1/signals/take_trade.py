"""POST /signals/take-trade."""
import logging

from fastapi import HTTPException, Query

from .router import router

logger = logging.getLogger(__name__)

@router.post("/signals/take-trade")
async def take_trade(signal_id: str = Query(...)):
    """Register a signal for outcome tracking."""
    try:
        from live_monitoring.core.signal_outcome_tracker import _get_conn
        conn = _get_conn()
        existing = conn.execute(
            "SELECT * FROM signal_outcomes WHERE signal_id = ?", (signal_id,)
        ).fetchone()
        conn.close()

        if existing:
            return {
                "status": "already_tracked",
                "signal_id": signal_id,
                "outcome": existing["outcome"],
            }
        return {"status": "registered", "signal_id": signal_id}
    except Exception as exc:
        logger.error(f"take-trade error: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))
