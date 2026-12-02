"""
Kill Chain API package — modular split of former killchain.py monolith.

Exports `router` so `backend.app.main` `include_router(killchain.router)` keeps working.
"""
from .router import router

# Side-effect register — preserve original order: scan, gex/{symbol}, narrative
from . import scan as _scan  # noqa: F401
from . import gex as _gex  # noqa: F401
from . import narrative as _narrative  # noqa: F401

__all__ = ["router"]
