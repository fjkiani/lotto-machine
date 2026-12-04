"""Compiled cyclic brutal signal deliberation graph + public gating API."""

from __future__ import annotations

import gc
import logging
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from backend.app.graph.signal_deliberation.adversarial_nodes import (
    chief_risk_arbiter_node,
    proponent_node,
    red_team_prosecutor_node,
    rebuttal_node,
)
from backend.app.graph.signal_deliberation.pit_context_node import pit_context_node
from backend.app.graph.signal_deliberation.quant_ev_node import quant_ev_stress_node
from backend.app.graph.signal_deliberation.state import (
    DIRECTIONAL_ACTIONS,
    VERDICT_KILLED,
    VERDICT_WATCH,
    SignalDeliberationState,
)

logger = logging.getLogger(__name__)

_MAX_CHECKPOINT_THREADS = 8
_checkpointer = MemorySaver()
_graph = None
_thread_ids_fifo: List[str] = []


def _evict_old_checkpoints() -> None:
    """FIFO-evict oldest thread checkpoints past the cap, then gc.collect()."""
    global _thread_ids_fifo
    while len(_thread_ids_fifo) > _MAX_CHECKPOINT_THREADS:
        old_tid = _thread_ids_fifo.pop(0)
        try:
            _checkpointer.delete_thread(old_tid)
        except Exception as exc:
            logger.debug("Checkpoint eviction skipped for %s: %s", old_tid, exc)
    gc.collect()


def _route_after_pit(state: SignalDeliberationState) -> str:
    if state.get("short_circuit_verdict"):
        return "arbiter"
    return "quant_ev_stress"


def _route_after_prosecutor(state: SignalDeliberationState) -> str:
    attack = state.get("red_team_attack") or {}
    severity = float(attack.get("severity_score") or 0.0)
    fatal_flaw = attack.get("fatal_flaw")
    round_index = int(state.get("round_index") or 0)
    max_rounds = int(state.get("max_rounds") or 2)
    if fatal_flaw is None and 45.0 <= severity < 80.0 and round_index < max_rounds:
        return "rebuttal"
    return "arbiter"


def _build_graph() -> StateGraph:
    builder = StateGraph(SignalDeliberationState)
    builder.add_node("pit_context", pit_context_node)
    builder.add_node("quant_ev_stress", quant_ev_stress_node)
    builder.add_node("proponent", proponent_node)
    builder.add_node("red_team_prosecutor", red_team_prosecutor_node)
    builder.add_node("rebuttal", rebuttal_node)
    builder.add_node("arbiter", chief_risk_arbiter_node)

    builder.add_edge(START, "pit_context")
    builder.add_conditional_edges(
        "pit_context", _route_after_pit, {"arbiter": "arbiter", "quant_ev_stress": "quant_ev_stress"}
    )
    builder.add_edge("quant_ev_stress", "proponent")
    builder.add_edge("proponent", "red_team_prosecutor")
    builder.add_conditional_edges(
        "red_team_prosecutor", _route_after_prosecutor, {"rebuttal": "rebuttal", "arbiter": "arbiter"}
    )
    builder.add_edge("rebuttal", "red_team_prosecutor")  # cyclic re-challenge loop
    builder.add_edge("arbiter", END)
    return builder


def get_deliberation_graph():
    global _graph
    if _graph is None:
        _graph = _build_graph().compile(checkpointer=_checkpointer)
        logger.info("Brutal signal deliberation LangGraph compiled")
    return _graph


def _is_directional_or_master(signal: Dict[str, Any]) -> bool:
    action = str(signal.get("action") or "").upper()
    return action in DIRECTIONAL_ACTIONS or bool(signal.get("is_master"))


def deliberate_signal_before_fire(
    signal: Dict[str, Any],
    *,
    pit_context: Optional[Dict[str, Any]] = None,
    allow_llm: bool = False,
    max_rounds: int = 2,
    thread_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Run one candidate through the cyclic deliberation graph and annotate it."""
    run_id = str(signal.get("run_id") or f"delib-{uuid.uuid4().hex[:12]}")
    started = time.monotonic()
    initial_state: SignalDeliberationState = {
        "run_id": run_id,
        "candidate": dict(signal),
        "pit_context": dict(pit_context) if pit_context else {},
        "allow_llm": bool(allow_llm),
        "max_rounds": max(1, int(max_rounds)),
        "round_index": 0,
        "audit_trail": [],
        "kill_reasons": [],
        "node_timings_ms": {},
    }
    tid = thread_id or run_id
    result = get_deliberation_graph().invoke(initial_state, config={"configurable": {"thread_id": tid}})
    _thread_ids_fifo.append(tid)
    _evict_old_checkpoints()

    final_verdict = result.get("final_verdict") or VERDICT_WATCH
    final_action = result.get("final_action") or "WATCH"
    calibrated = float(result.get("calibrated_confidence") or 0.0)
    master_eligible = bool(result.get("master_eligible"))

    gated = dict(signal)
    gated["action"] = final_action
    gated["confidence"] = round(calibrated, 1)
    gated["is_master"] = master_eligible
    gated["is_primary"] = master_eligible
    audit_trail = list(result.get("audit_trail") or [])
    gated["graph_deliberation"] = {
        "run_id": run_id,
        "final_verdict": final_verdict,
        "original_action": signal.get("action"),
        "final_action": final_action,
        "calibrated_confidence": round(calibrated, 1),
        "master_eligible": master_eligible,
        "rounds_executed": int(result.get("round_index") or 0),
        "quant_ev_gate": dict(result.get("quant_ev_gate") or {}),
        "red_team_attack": dict(result.get("red_team_attack") or {}),
        "rebuttal_case": dict(result.get("rebuttal_case") or {}),
        "kill_reasons": sorted(set(result.get("kill_reasons") or [])),
        "audit_trail": audit_trail,
        "summary_sentence": result.get("summary_sentence") or "",
        "elapsed_ms": round((time.monotonic() - started) * 1000.0, 1),
    }
    return gated


def gate_signals_through_brutal_graph(
    signals: List[Dict[str, Any]],
    *,
    pit_context: Optional[Dict[str, Any]] = None,
    allow_llm: bool = False,
    drop_killed: bool = True,
    max_rounds: int = 2,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Gate every directional / master signal; return survivors + summary counts."""
    from backend.app.graph.signal_deliberation.pit_context_node import _hydrate_pit_context

    surviving: List[Dict[str, Any]] = []
    counts: Dict[str, Any] = {
        "total_in": len(signals),
        "gated": 0,
        "fired": 0,
        "downgraded_watch": 0,
        "killed": 0,
        "passthrough": 0,
        "kill_reasons": [],
    }
    # When the caller did not supply pit_context, hydrate once per symbol for the batch.
    symbol_pit_cache: Dict[str, Dict[str, Any]] = {}
    batch_hydrate = pit_context is None and len(signals or []) > 1
    for signal in signals or []:
        if not _is_directional_or_master(signal):
            surviving.append(signal)
            counts["passthrough"] += 1
            continue
        counts["gated"] += 1
        local_pit = pit_context
        if batch_hydrate:
            sym = str(signal.get("symbol") or "").upper()
            if sym not in symbol_pit_cache:
                symbol_pit_cache[sym] = _hydrate_pit_context(signal)
            local_pit = dict(symbol_pit_cache[sym])
        try:
            gated = deliberate_signal_before_fire(
                signal, pit_context=local_pit, allow_llm=allow_llm, max_rounds=max_rounds
            )
        except Exception as exc:
            # Fail closed: on gate malfunction the candidate may never pass ungated.
            logger.error("Deliberation gate failure; killing candidate: %s", exc)
            gated = dict(signal)
            gated["action"] = "WATCH"
            gated["is_master"] = False
            gated["is_primary"] = False
            gated["graph_deliberation"] = {
                "final_verdict": VERDICT_KILLED,
                "final_action": "WATCH",
                "kill_reasons": ["GATE_EXCEPTION_FAIL_CLOSED"],
                "audit_trail": [{"node": "gate_exception", "error": str(exc)[:200]}],
                "quant_ev_gate": {},
                "rounds_executed": 0,
            }
        verdict = (gated.get("graph_deliberation") or {}).get("final_verdict")
        if verdict == VERDICT_KILLED:
            counts["killed"] += 1
            counts["kill_reasons"].extend((gated.get("graph_deliberation") or {}).get("kill_reasons") or [])
            if not drop_killed:
                surviving.append(gated)
            continue
        if verdict == VERDICT_WATCH:
            counts["downgraded_watch"] += 1
        else:
            counts["fired"] += 1
        surviving.append(gated)
    counts["kill_reasons"] = sorted(set(counts["kill_reasons"]))
    counts["survivors"] = len(surviving)
    return surviving, counts
