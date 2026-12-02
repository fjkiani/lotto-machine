"""
Oracle API package — modular split of former oracle.py monolith.

Exports `router` so `backend.app.main` `include_router(oracle.router)` keeps working.
Also re-exports OracleRequest / oracle_analyze for llm_routes.
"""
from backend.app.graph.llm_client import (  # noqa: F401,E402
    _DECISION_SYSTEM,
    _parse_decision,
    active_provider,
    complete_chat,
    decide_buy_sell,
    google_billing_dead,
    last_completion,
    provider_configured,
)

from .router import router

# Side-effect: register routes onto shared router (decide before analyze — analyze imports decide helpers)
from . import brief as _brief  # noqa: F401
from . import decide as _decide  # noqa: F401
from . import analyze as _analyze  # noqa: F401
from . import regime as _regime  # noqa: F401
from . import alpaca as _alpaca  # noqa: F401

from .models import OracleRequest, DecideRequest, BriefOracleRequest, EventBriefRequest
from .analyze import oracle_analyze
from .decide import oracle_decide
from .payload import build_oracle_payload

__all__ = [
    "router",
    "decide_buy_sell",
    "provider_configured",
    "active_provider",
    "google_billing_dead",
    "OracleRequest",
    "DecideRequest",
    "BriefOracleRequest",
    "EventBriefRequest",
    "oracle_analyze",
    "oracle_decide",
    "build_oracle_payload",
]
