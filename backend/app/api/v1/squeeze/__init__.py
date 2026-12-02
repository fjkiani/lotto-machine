"""
Squeeze API package — modular split of former squeeze.py monolith.

Exports `router` so `backend.app.main` `include_router(squeeze.router)` keeps working.
"""
from .router import router

# Side-effect register — STATIC /active and /scan BEFORE /{symbol}
from . import scan as _scan  # noqa: F401
from . import symbol as _symbol  # noqa: F401

from .models import SqueezeCandidateResponse, SqueezeScanResponse

__all__ = [
    "router",
    "SqueezeCandidateResponse",
    "SqueezeScanResponse",
]
