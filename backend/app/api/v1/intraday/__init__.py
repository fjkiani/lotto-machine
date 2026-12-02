"""
Intraday API package — modular split of former intraday.py monolith.

Exports `router` so `backend.app.main` `include_router(intraday.router)` keeps working.
"""
from .router import router

from . import snapshot as _snapshot  # noqa: F401

__all__ = ["router"]
