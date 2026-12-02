"""Shared AXLFI client helpers."""
import logging
from typing import Any, Callable

from fastapi import HTTPException

logger = logging.getLogger(__name__)

# Lazy singleton
_client = None


def _get_client():
    global _client
    if _client is None:
        from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
        _client = StockgridClient(cache_ttl=300)
    return _client


def _require_data(data: Any, unavailable_detail: str, *, pro: bool = False):
    """Graceful None → 404 (Pro paywall / missing) or 503 (transient unavailable)."""
    if data is not None:
        return data
    client = _get_client()
    meta = getattr(client, "last_fetch_meta", {}) or {}
    if pro or meta.get("paywall") or meta.get("http_status") == 403:
        raise HTTPException(404, unavailable_detail)
    raise HTTPException(503, unavailable_detail)


def _safe_call(fn: Callable, label: str):
    try:
        return fn()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"{label} error: {e}")
        raise HTTPException(500, str(e))


def _extract_rows(payload: Any, *keys: str) -> list:
    if payload is None:
        return []
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in keys:
        rows = payload.get(key)
        if isinstance(rows, list):
            return rows
    return []
