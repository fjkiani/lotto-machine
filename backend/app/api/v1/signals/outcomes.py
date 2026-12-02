"""Signal outcome tracker routes."""
import logging

from fastapi import HTTPException

from .router import router

logger = logging.getLogger(__name__)

@router.post("/signals/outcomes/check")
async def check_signal_outcomes():
    """Check active signals against current prices and update outcomes."""
    try:
        from live_monitoring.core.signal_outcome_tracker import check_outcomes
        return check_outcomes()
    except Exception as exc:
        logger.error(f"outcome check error: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/signals/outcomes/scorecard")
async def get_outcome_scorecard():
    """P&L scorecard from outcome tracker DB."""
    try:
        from live_monitoring.core.signal_outcome_tracker import get_scorecard
        return get_scorecard()
    except Exception as exc:
        logger.error(f"outcome scorecard error: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))
