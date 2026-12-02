"""Cluster routes."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/clusters")
async def get_clusters(universe: str = Query("sp500")):
    """Stock cluster universe with 1d/2d/5d/10d/20d forward returns."""
    def _run():
        data = _get_client().get_clusters()
        data = _require_data(data, "Cluster data unavailable")
        subset = data.get(universe, {}) if isinstance(data, dict) else data
        items = subset.get("data", []) if isinstance(subset, dict) else subset
        return {
            "universe": universe,
            "count": len(items) if isinstance(items, list) else 0,
            "data": items,
            "as_of": datetime.now().isoformat(),
        }
    return _safe_call(_run, "Clusters")


@router.get("/clusters/scan")
async def get_clusters_scan():
    """PUBLIC — live cluster scan table + regime stats."""
    def _run():
        data = _get_client().get_clusters_scan()
        return _require_data(data, "Cluster scan unavailable")
    return _safe_call(_run, "Clusters scan")
