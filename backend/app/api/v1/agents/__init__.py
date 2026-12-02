"""
Agents API package — modular split of former agents.py monolith.

Exports `router` so `backend.app.main` `include_router(agents.router)` keeps working.
"""
from .router import router

# Side-effect register — preserve original order (signal-brief before {agent_name})
from . import signal_brief as _signal_brief  # noqa: F401
from . import analyze as _analyze  # noqa: F401
from . import narrative as _narrative  # noqa: F401
from . import health as _health  # noqa: F401
from . import reddit as _reddit  # noqa: F401
from . import options_trends as _options_trends  # noqa: F401
from . import price as _price  # noqa: F401
from . import politicians as _politicians  # noqa: F401

from .common import AgentAnalysisRequest, NarrativeAskRequest, get_agent

__all__ = ["router", "AgentAnalysisRequest", "NarrativeAskRequest", "get_agent"]
