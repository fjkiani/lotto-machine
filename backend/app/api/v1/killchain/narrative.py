"""Kill Chain narrative route."""
import logging
from datetime import datetime

from fastapi import HTTPException

from .router import router
from .common import get_engine

logger = logging.getLogger(__name__)


@router.get("/killchain/narrative")
async def kill_chain_narrative():
    """Get the unified shadow narrative from the latest Kill Chain scan."""
    engine = get_engine()

    try:
        report = engine.run_full_scan()
        # report.timestamp may be str or datetime — handle both
        ts = report.timestamp
        if hasattr(ts, 'isoformat'):
            ts = ts.isoformat()
        elif ts is None:
            ts = datetime.utcnow().isoformat()
        return {
            "narrative": report.narrative,
            "alert_level": report.alert_level,
            "mismatches_count": len(report.mismatches or []),
            "timestamp": ts,
        }
    except Exception as e:
        logger.error(f"Narrative generation failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Narrative failed: {e}")
