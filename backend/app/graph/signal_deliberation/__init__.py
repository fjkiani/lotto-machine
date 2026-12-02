"""Pre-fire brutal signal deliberation gate package.

No directional (`LONG`/`SHORT`) or `is_master=True` signal may fire or persist
without surviving the cyclic deliberation graph exposed here.
"""

from __future__ import annotations

from backend.app.graph.signal_deliberation.pipeline import (
    deliberate_signal_before_fire,
    gate_signals_through_brutal_graph,
    get_deliberation_graph,
)
from backend.app.graph.signal_deliberation.state import (
    VERDICT_FIRE,
    VERDICT_KILLED,
    VERDICT_WATCH,
    SignalDeliberationState,
)

__all__ = [
    "deliberate_signal_before_fire",
    "gate_signals_through_brutal_graph",
    "get_deliberation_graph",
    "SignalDeliberationState",
    "VERDICT_FIRE",
    "VERDICT_WATCH",
    "VERDICT_KILLED",
]
