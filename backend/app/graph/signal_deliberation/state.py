"""Typed state schema for the pre-fire brutal signal deliberation graph.

Every directional (`LONG`/`SHORT`) or `is_master=True` candidate must survive
this state machine before it may be fired or persisted anywhere.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, Dict, List, Optional

from typing_extensions import TypedDict


def _merge_dicts(
    left: Optional[Dict[str, float]], right: Optional[Dict[str, float]]
) -> Dict[str, float]:
    """Reducer merging per-node timing dicts (later nodes win on keys)."""
    merged: Dict[str, float] = dict(left or {})
    merged.update(right or {})
    return merged


class SignalDeliberationState(TypedDict, total=False):
    """State shared across the deliberation graph nodes."""

    # Identity / input
    run_id: str
    candidate: Dict[str, Any]
    pit_context: Dict[str, Any]
    allow_llm: bool
    max_rounds: int
    round_index: int

    # Early exits set by pit_context_node
    short_circuit_verdict: Optional[str]

    # Node outputs (reduced)
    audit_trail: Annotated[List[Dict[str, Any]], operator.add]
    kill_reasons: Annotated[List[str], operator.add]
    node_timings_ms: Annotated[Dict[str, float], _merge_dicts]

    # Quant gate output
    quant_ev_gate: Dict[str, Any]

    # Adversarial outputs
    proponent_case: Dict[str, Any]
    red_team_attack: Dict[str, Any]
    rebuttal_case: Dict[str, Any]

    # Final arbitrage
    final_verdict: str  # FIRE_SIGNAL | DOWNGRADE_WATCH | KILLED_BY_GRAPH
    final_action: str  # LONG | SHORT | WATCH | AVOID
    calibrated_confidence: float  # 0.0..100.0
    master_eligible: bool
    summary_sentence: str


VERDICT_FIRE = "FIRE_SIGNAL"
VERDICT_WATCH = "DOWNGRADE_WATCH"
VERDICT_KILLED = "KILLED_BY_GRAPH"

DIRECTIONAL_ACTIONS = ("LONG", "SHORT")
PASSTHROUGH_ACTIONS = ("WATCH", "AVOID")
