"""
Training API package — modular split of former training.py monolith.

Exports `router` so `backend.app.main` `include_router(training.router)` keeps working.
Also re-exports save_snapshot / SnapshotRequest for main.py auto-snapshot loop.
"""
from .router import router

# Side-effect: register routes onto shared router
from . import snapshot as _snapshot  # noqa: F401
from . import outcome as _outcome  # noqa: F401
from . import export as _export  # noqa: F401
from . import similar as _similar  # noqa: F401
from . import summary as _summary  # noqa: F401

from .models import SnapshotRequest, OutcomeRequest
from .snapshot import save_snapshot

__all__ = [
    "router",
    "SnapshotRequest",
    "OutcomeRequest",
    "save_snapshot",
]
