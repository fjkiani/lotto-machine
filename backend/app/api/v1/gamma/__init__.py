"""
Gamma API package — modular split of former gamma.py monolith.

Exports `router` so `backend.app.main` `include_router(gamma.router)` keeps working.
"""
from .router import router

from . import symbol as _symbol  # noqa: F401

__all__ = ["router"]
