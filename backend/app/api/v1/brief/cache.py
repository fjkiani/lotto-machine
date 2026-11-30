"""
brief/cache.py — Module-level TTL cache + asyncio compute mutex.

Only ONE /brief/master computation may run at a time.
Concurrent requests wait for in-flight compute then serve from cache.
Prevents 2x ThreadPoolExecutor spikes from OOM-ing Render's 512MB instance.
"""
from __future__ import annotations

import asyncio
import time
import logging
from threading import Lock

logger = logging.getLogger(__name__)

BRIEF_CACHE_TTL = 180  # 3-minute TTL so Render 0.1-vCPU does not cold-rebuild every 60s
BRIEF_STALE_MAX_AGE = 900  # 15-minute stale-while-revalidate fallback ceiling

_brief_cache: dict | None = None
_brief_cache_time: float | None = None
_last_good_brief: dict | None = None
_last_good_time: float | None = None
_brief_lock = asyncio.Lock()
_singleton_lock = Lock()

# ── Lazy singletons for heavy objects (init once per process, thread-safe reuse) ─
_singletons: dict = {}


def lazy(key: str, factory):
    """Return cached singleton; create via factory() once under thread lock."""
    if key in _singletons:
        return _singletons[key]
    with _singleton_lock:
        if key not in _singletons:
            _singletons[key] = factory()
        return _singletons[key]


def get_cache() -> dict | None:
    """Return cached brief if within TTL, or stale-while-revalidate if compute is in flight."""
    if _brief_cache and _brief_cache_time:
        age = time.time() - _brief_cache_time
        if age < BRIEF_CACHE_TTL:
            logger.info(f"Brief cache hit ({age:.0f}s old)")
            return _brief_cache
    if _brief_lock.locked() and _last_good_brief and _last_good_time:
        stale_age = time.time() - _last_good_time
        if stale_age < BRIEF_STALE_MAX_AGE:
            out = dict(_last_good_brief)
            out["stale_while_revalidate"] = True
            return out
    return None


def merge_with_last_good(result: dict) -> dict:
    """Backfill timed-out layers from recent good cache so transient CPU spikes never blank UI."""
    if not _last_good_brief or not _last_good_time:
        return result
    if (time.time() - _last_good_time) >= BRIEF_STALE_MAX_AGE:
        return result
    merged = dict(result)
    backfilled = []
    for k, v in list(merged.items()):
        if isinstance(v, dict) and v.get("error"):
            prev = _last_good_brief.get(k)
            if isinstance(prev, dict) and not prev.get("error"):
                merged[k] = prev
                backfilled.append(k)
    if backfilled:
        merged["backfilled_from_last_good"] = backfilled
    return merged


def set_cache(result: dict) -> None:
    """Persist result to cache, update last-good snapshot, and archive hourly brief."""
    global _brief_cache, _brief_cache_time, _last_good_brief, _last_good_time
    _brief_cache = result
    _brief_cache_time = time.time()
    degraded = (result.get("data_quality_flags") or {}).get("degraded_layers") or {}
    if len(degraded) <= 6:
        _last_good_brief = result
        _last_good_time = _brief_cache_time
    try:
        from core.utils.unified_ledger import persist_brief_snapshot

        persist_brief_snapshot(result)
    except Exception:
        pass
