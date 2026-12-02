"""
Mutable health registry — single source of truth.

Handlers MUST use `state.health_registry` (attribute lookup) so that
`main.py`'s `health_module.health_registry = monitor.health_registry`
(write-through via package __setattr__) is visible at call time.
"""
from live_monitoring.orchestrator.checker_health import CheckerHealthRegistry

health_registry = CheckerHealthRegistry()
