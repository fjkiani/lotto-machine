"""Economic calendar + FedWatch + release detector routes."""
import logging
from datetime import datetime
from typing import Optional

from fastapi import HTTPException, Query

from .router import router
from .common import get_te_scraper, get_fedwatch as get_fedwatch_engine, get_release_detector

logger = logging.getLogger(__name__)


@router.get("/economic/calendar")
async def get_economic_calendar(
    filter: Optional[str] = Query(None, description="Filter: 'critical', 'high', 'upcoming', 'today'"),
):
    """
    Full US economic calendar from Trading Economics.
    287 events with actual/previous/consensus/forecast/importance.
    """
    try:
        scraper = get_te_scraper()

        if filter == "critical":
            events = scraper.get_upcoming_critical()
        elif filter == "high":
            events = scraper.get_high_impact()
        elif filter == "upcoming":
            events = scraper.get_upcoming()
        elif filter == "today":
            events = scraper.get_today()
        else:
            events = scraper.get_us_calendar()

        return {
            "events": [e.to_dict() for e in events],
            "count": len(events),
            "filter": filter or "all",
            "sources": getattr(scraper, "last_sources", []),
            "te_main_status": getattr(scraper, "te_main_status", None),
            "source_notes": getattr(scraper, "source_notes", {}),
            "timestamp": datetime.utcnow().isoformat(),
        }
    except Exception as e:
        logger.error(f"Calendar fetch failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Calendar failed: {e}")


@router.get("/economic/fedwatch")
async def get_fedwatch():
    """
    Real-time Fed Watch rate path from yfinance ZQ futures.
    Returns FOMC meeting-by-meeting probabilities.
    """
    try:
        engine = get_fedwatch_engine()
        result = engine.get_probabilities()

        if not result or (isinstance(result, dict) and 'error' in result):
            return {"error": "FedWatch data unavailable", "source": "yfinance_zq"}

        return {
            "data": result,
            "source": "yfinance_zq_futures",
            "timestamp": datetime.utcnow().isoformat(),
        }
    except Exception as e:
        logger.error(f"FedWatch failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"FedWatch failed: {e}")


@router.get("/economic/releases")
async def get_releases():
    """
    Check for newly-released economic data.
    Returns surprise alerts with signal classification.
    """
    try:
        detector = get_release_detector()
        new_alerts = detector.check_for_releases()
        all_alerts = detector.get_all_alerts()

        return {
            "new_alerts": [a.to_dict() for a in new_alerts],
            "all_alerts": [a.to_dict() for a in all_alerts],
            "new_count": len(new_alerts),
            "total_count": len(all_alerts),
            "timestamp": datetime.utcnow().isoformat(),
        }
    except Exception as e:
        logger.error(f"Release check failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Release check failed: {e}")


@router.get("/economic/upcoming-critical")
async def get_upcoming_critical():
    """
    Upcoming CRITICAL events that the signal veto monitors.
    Shows what the system will block/dampen signals for.
    """
    try:
        detector = get_release_detector()
        upcoming = detector.get_upcoming_critical_from_te()

        return {
            "upcoming": upcoming,
            "count": len(upcoming),
            "timestamp": datetime.utcnow().isoformat(),
        }
    except Exception as e:
        logger.error(f"Upcoming critical failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed: {e}")
