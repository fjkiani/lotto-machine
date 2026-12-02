"""
Darkpool API package — modular split of former darkpool.py monolith.

Exports `router` so `backend.app.main` `include_router(darkpool.router)` keeps working.
Also re-exports get_dp_short_volume_pct_for_kill_chain for kill_chain.py.
"""
from .router import router

# Side-effect register — STATIC narrative/top-positions BEFORE {symbol} routes
from . import narrative as _narrative  # noqa: F401
from . import symbol as _symbol  # noqa: F401

from .summary_builder import build_dpsummary_response, get_dp_short_volume_pct_for_kill_chain

__all__ = [
    "router",
    "build_dpsummary_response",
    "get_dp_short_volume_pct_for_kill_chain",
]
