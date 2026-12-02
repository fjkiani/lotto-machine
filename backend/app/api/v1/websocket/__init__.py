"""
WebSocket API package — modular split of former websocket.py monolith.

Exports `router` so `backend.app.main` `include_router(websocket.router)` keeps working.
"""
from .router import router

# Side-effect: register routes onto shared router
from . import unified as _unified  # noqa: F401
from . import market_ws as _market_ws  # noqa: F401
from . import signals_ws as _signals_ws  # noqa: F401
from . import agents_ws as _agents_ws  # noqa: F401
from . import narrative_ws as _narrative_ws  # noqa: F401
from . import stats as _stats  # noqa: F401

__all__ = ["router"]
