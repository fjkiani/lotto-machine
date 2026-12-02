"""
AXLFI API package — modular split of former axlfi.py monolith.

Exports `router` so `backend.app.main` `include_router(axlfi.router)` keeps working.
"""
from .router import router

# Side-effect register — keep specific paths before {symbol}/{book} params
from . import dashboard as _dashboard  # noqa: F401
from . import option_walls as _option_walls  # noqa: F401
from . import snapshot as _snapshot  # noqa: F401
from . import clusters as _clusters  # noqa: F401
from . import symbol as _symbol  # noqa: F401
from . import earnings_intel as _earnings_intel  # noqa: F401
from . import short_interest as _short_interest  # noqa: F401
from . import darkpool_sectors as _darkpool_sectors  # noqa: F401
from . import insiders as _insiders  # noqa: F401
from . import institutions as _institutions  # noqa: F401
from . import congress as _congress  # noqa: F401
from . import earnings as _earnings  # noqa: F401
from . import market_themes as _market_themes  # noqa: F401
from . import pro_wave2 as _pro_wave2  # noqa: F401

__all__ = ["router"]
