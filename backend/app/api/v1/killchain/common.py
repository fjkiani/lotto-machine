"""Lazy-init Kill Chain engine + GEX calculator helpers."""
import logging
import sys
from pathlib import Path

from fastapi import HTTPException

# backend/ root (parents: common→killchain→v1→api→app→backend)
_BACKEND_ROOT = Path(__file__).resolve().parents[4]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

logger = logging.getLogger(__name__)

_engine = None


def get_gex_calc():
    from backend.app.utils.gex_canonical import get_gex_calculator_singleton

    return get_gex_calculator_singleton()


def get_engine():
    global _engine
    if _engine is None:
        try:
            from live_monitoring.enrichment.apis.kill_chain_engine import KillChainEngine
            _engine = KillChainEngine()
            logger.info(f"🐺 KillChainEngine initialized: {len(_engine.registry.available_layers)} layers")
        except Exception as e:
            logger.error(f"Failed to initialize KillChainEngine: {e}", exc_info=True)
            raise HTTPException(status_code=503, detail=f"Kill Chain Engine unavailable: {e}")
    return _engine
