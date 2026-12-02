"""
DP edge API package — modular split of former dp.py monolith.

Exports `router` so `backend.app.main` `include_router(dp.router)` keeps working.
"""
from .router import router

# Side-effect register — STATIC edge-stats/interactions/patterns BEFORE {symbol} routes
from . import edge_stats as _edge_stats  # noqa: F401
from . import symbol as _symbol  # noqa: F401

from .models import DPEdgeStats, DPDivergenceSignal

__all__ = [
    "router",
    "DPEdgeStats",
    "DPDivergenceSignal",
]
