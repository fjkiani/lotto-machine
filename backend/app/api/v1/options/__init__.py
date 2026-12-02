"""
Options API package — modular split of former options.py monolith.

Exports `router` so `backend.app.main` `include_router(options.router)` keeps working.
"""
from .router import router

# Side-effect: register routes onto shared router
from . import flow as _flow  # noqa: F401

__all__ = ["router"]
