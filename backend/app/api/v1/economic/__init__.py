"""
Economic API package — modular split of former economic.py monolith.

Exports `router` so `backend.app.main` `include_router(economic.router)` keeps working.
"""
from .router import router

# Side-effect register — preserve original route order
from . import calendar as _calendar  # noqa: F401
from . import macro as _macro  # noqa: F401
from . import exploit as _exploit  # noqa: F401

__all__ = ["router"]
