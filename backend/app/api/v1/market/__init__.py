"""
Market API package — modular split of former market.py monolith.

Exports `router` so `backend.app.main` `include_router(market.router)` keeps working.
"""
from .router import router

# Side-effect: register routes onto shared router
from . import context as _context  # noqa: F401
from . import quote as _quote  # noqa: F401
from . import candles as _candles  # noqa: F401

__all__ = ["router"]
