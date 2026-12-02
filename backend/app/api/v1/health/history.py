"""Historical health data from alerts / checker DBs."""
import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from .router import router

logger = logging.getLogger(__name__)


@router.get("/health/history")
async def get_health_history(days: int = 7):
    """
    Get historical health data from alerts_history.db and checker_health.db.
    Returns recent alerts and checker run counts for cross-session intelligence.
    """
    result = {"alerts": [], "checker_runs": [], "timestamp": datetime.utcnow().isoformat()}

    try:
        alerts_path = Path("data/alerts_history.db")
        if not alerts_path.exists():
            try:
                from core.utils.persistent_storage import get_database_path
                alerts_path = get_database_path("alerts_history.db")
            except Exception:
                pass

        if alerts_path.exists():
            conn = sqlite3.connect(str(alerts_path))
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM alerts ORDER BY timestamp DESC LIMIT 50"
            ).fetchall()
            result["alerts"] = [dict(r) for r in rows]
            conn.close()
    except Exception as e:
        logger.warning(f"Could not read alerts_history: {e}")

    try:
        checker_path = Path("data/checker_health.db")
        if not checker_path.exists():
            try:
                from core.utils.persistent_storage import get_database_path
                checker_path = get_database_path("checker_health.db")
            except Exception:
                pass

        if checker_path.exists():
            conn = sqlite3.connect(str(checker_path))
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT checker_name, COUNT(*) as run_count, MAX(run_time) as last_run "
                "FROM checker_runs GROUP BY checker_name ORDER BY last_run DESC"
            ).fetchall()
            result["checker_runs"] = [dict(r) for r in rows]
            conn.close()
    except Exception as e:
        logger.warning(f"Could not read checker_health: {e}")

    return result
