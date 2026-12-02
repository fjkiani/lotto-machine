"""GET /signals/morning-brief."""
import logging

from fastapi import HTTPException

from .router import router

logger = logging.getLogger(__name__)

@router.get("/signals/morning-brief")
async def morning_brief():
    """Raw morning brief data (not signal-shaped)."""
    try:
        from live_monitoring.core.morning_brief import generate_morning_brief
        return generate_morning_brief()
    except Exception as exc:
        logger.error(f"morning brief error: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))
