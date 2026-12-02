"""
Signals API package — modular split of former signals.py monolith.

Exports `router` so `backend.app.main` `include_router(signals.router)` keeps working.
"""
from .router import router

# Side-effect: register routes onto shared router
from . import aggregate as _aggregate  # noqa: F401
from . import divergence as _divergence  # noqa: F401
from . import history as _history  # noqa: F401
from . import scorecard as _scorecard  # noqa: F401
from . import morning_brief as _morning_brief  # noqa: F401
from . import outcomes as _outcomes  # noqa: F401
from . import take_trade as _take_trade  # noqa: F401
from . import killchain as _killchain  # noqa: F401
from . import economic as _economic  # noqa: F401
from . import replay as _replay  # noqa: F401
from . import deliberate as _deliberate  # noqa: F401
# LAST: path param /signals/{signal_id} must not shadow static /signals/* routes above
from . import by_id as _by_id  # noqa: F401

__all__ = ["router"]
