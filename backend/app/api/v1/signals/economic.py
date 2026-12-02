"""Economic releases routes (grouped under signals router historically)."""
import logging
import sqlite3
from datetime import datetime, timedelta

from fastapi import HTTPException

from .router import router
from .common import ROOT

logger = logging.getLogger(__name__)

@router.get("/economic-releases")
async def get_economic_releases(days: int = 30):
    """Economic releases from FRED capture DB."""
    try:
        db_path = ROOT / "data" / "economic_intelligence.db"
        if not db_path.exists():
            return {"releases": [], "message": "No economic intelligence DB found"}

        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        rows = conn.execute(
            "SELECT * FROM economic_releases WHERE date >= ? ORDER BY date DESC",
            (cutoff,),
        ).fetchall()
        conn.close()
        return {"releases": [dict(r) for r in rows], "count": len(rows)}
    except Exception as exc:
        logger.error(f"economic releases error: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/economic-releases/capture")
async def capture_economic_releases():
    """Trigger a FRED capture run."""
    try:
        from live_monitoring.core.econ_release_capture import capture_all_releases
        return capture_all_releases()
    except Exception as exc:
        logger.error(f"economic capture error: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))
