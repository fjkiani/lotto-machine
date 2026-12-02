"""GET /signals/history."""
import logging
import sqlite3
from datetime import datetime
from typing import Optional

from fastapi import HTTPException, Query

from .router import router

logger = logging.getLogger(__name__)

@router.get("/signals/history")
async def get_signal_history(
    limit: int = Query(100),
    alert_type: Optional[str] = Query(None),
    date: Optional[str] = Query(None, description="Target date YYYY-MM-DD (defaults to today, falling back to latest active session pre-market)"),
):
    """Return raw alerts from alerts_history.db for `date` (or latest active session pre-market)."""
    try:
        from backend.app.signals.sources.alert_db_source import _resolve_db_path
        alerts_path = _resolve_db_path()
        if not alerts_path:
            return {"alerts": [], "count": 0, "message": "alerts_history.db not found"}

        conn = sqlite3.connect(str(alerts_path))
        conn.row_factory = sqlite3.Row
        requested_date = (date or "").strip() or None
        target_date = requested_date or datetime.now().strftime("%Y-%m-%d")
        used_fallback_date = False

        if not requested_date:
            today_cnt = conn.execute(
                "SELECT COUNT(*) FROM alerts WHERE timestamp LIKE ?",
                (f"{target_date}%",),
            ).fetchone()[0]
            if today_cnt == 0:
                latest_row = conn.execute(
                    "SELECT SUBSTR(MAX(timestamp), 1, 10) FROM alerts WHERE timestamp IS NOT NULL"
                ).fetchone()
                if latest_row and latest_row[0]:
                    target_date = str(latest_row[0])
                    used_fallback_date = True

        params = [f"{target_date}%"]
        type_filter = "AND alert_type = ?" if alert_type else ""
        if alert_type:
            params.append(alert_type)
        params.append(limit)

        rows = conn.execute(
            f"""SELECT rowid as id, *, MAX(timestamp) as latest_ts, COUNT(*) as dup_count
               FROM alerts
               WHERE timestamp LIKE ? {type_filter}
               GROUP BY alert_type, symbol, title
               ORDER BY latest_ts DESC
               LIMIT ?""",
            params,
        ).fetchall()

        type_counts = conn.execute(
            "SELECT alert_type, COUNT(*) as c FROM alerts WHERE timestamp LIKE ? GROUP BY alert_type ORDER BY c DESC",
            (f"{target_date}%",),
        ).fetchall()
        conn.close()

        return {
            "alerts": [dict(r) for r in rows],
            "count": len(rows),
            "requested_date": requested_date,
            "resolved_date": target_date,
            "premarket_previous_session_fallback": used_fallback_date,
            "type_breakdown": {t: c for t, c in type_counts},
            "timestamp": datetime.utcnow().isoformat(),
        }
    except Exception as exc:
        logger.error(f"signal history error: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))
