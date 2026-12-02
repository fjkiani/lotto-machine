"""
Health API package — modular split of former health.py monolith.

Exports `router` so `backend.app.main` `include_router(health.router)` keeps working.

CRITICAL: `main.py` does:
    from backend.app.api.v1 import health as health_module
    health_module.health_registry = monitor.health_registry

This package re-exports a mutable `health_registry` and write-throughs assignment
into `state.health_registry` so route handlers (which read `state.health_registry`)
see the live monitor registry.
"""
import sys
from types import ModuleType

from . import state
from .router import router

# Initial export — same object as state until main reassigns
health_registry = state.health_registry

# Side-effect: register routes onto shared router
from . import liveness as _liveness  # noqa: F401
from . import checkers as _checkers  # noqa: F401
from . import history as _history  # noqa: F401
from . import win_rates as _win_rates  # noqa: F401


class _HealthPackage(ModuleType):
    """Intercept health_registry assignment so state stays in sync."""

    def __setattr__(self, name, value):
        if name == "health_registry":
            state.health_registry = value
        ModuleType.__setattr__(self, name, value)


# Swap module class so attribute set from main write-throughs to state
sys.modules[__name__].__class__ = _HealthPackage

__all__ = ["router", "health_registry"]
