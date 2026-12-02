"""Deterministic quant EV / geometry stress gate for the deliberation graph."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from backend.app.graph.signal_deliberation.state import (
    DIRECTIONAL_ACTIONS,
    SignalDeliberationState,
)

LIQUID_ETFS = frozenset(
    {"SPY", "QQQ", "IWM", "DIA", "TLT", "IEF", "HYG", "GLD", "SLV", "XLP", "SMH", "XLF", "XLE", "XLK"}
)
COST_1X_LIQUID_BPS = 8.0
COST_1X_OTHER_BPS = 15.0
RR_MIN_PASS = 1.5
RR_FATAL_BELOW = 1.2
CONTRADICTION_PENALTY = 0.18
P_WIN_FLOOR = 0.10
P_WIN_MIN = 0.25
P_WIN_MAX = 0.82

FATAL_GEOMETRY = "FATAL_GEOMETRY_INVALID_LEVELS"
RR_BELOW_MIN = "FATAL_RR_BELOW_MIN"
H2_SHORT_RIP_VETO = "H2_SHORT_RIP_VETO"
C059_MACRO_CASCADE_VETO = "C059_MACRO_CASCADE_VETO"
SHORT_ABOVE_CALL_WALL = "SHORT_ABOVE_CALL_WALL_BREAKOUT"
LONG_BELOW_PUT_WALL = "LONG_BELOW_BROKEN_PUT_WALL"
DP_UNPROVEN_BOUNCE = "DP_UNPROVEN_BOUNCE_SOLE_THESIS"


def _as_float(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _check_geometry(action: str, entry: Optional[float], stop: Optional[float], target: Optional[float]) -> bool:
    if entry is None or stop is None or target is None:
        return False
    if entry <= 0 or stop <= 0 or target <= 0:
        return False
    if action == "LONG":
        return stop < entry < target
    if action == "SHORT":
        return target < entry < stop
    return True


def _structural_contradictions(
    action: str, candidate: Dict[str, Any], ctx: Dict[str, Any]
) -> Tuple[List[str], List[str]]:
    """Returns (soft_contradictions, hard_vetoes)."""
    contradictions: List[str] = []
    hard_vetoes: List[str] = []
    spot = _as_float(ctx.get("spot_price"))
    call_wall = _as_float(ctx.get("call_wall"))
    put_wall = _as_float(ctx.get("put_wall"))
    gex = str(ctx.get("gex_regime") or "").upper()
    wall_status = str(ctx.get("wall_status") or "").lower()
    vix = _as_float(ctx.get("vix")) or 0.0
    ret1 = _as_float(ctx.get("ret1_pct")) or 0.0
    c059_pass = ctx.get("c059_macro_gate_pass")

    if action == "SHORT":
        if spot is not None and call_wall and spot > call_wall * 1.002:
            contradictions.append(SHORT_ABOVE_CALL_WALL)
            if gex == "POSITIVE" or wall_status != "broken":
                hard_vetoes.append(SHORT_ABOVE_CALL_WALL)
        if vix > 22.0 and ret1 >= 1.5:
            contradictions.append(H2_SHORT_RIP_VETO)
            hard_vetoes.append(H2_SHORT_RIP_VETO)
    elif action == "LONG":
        if spot is not None and put_wall and spot < put_wall * 0.998:
            contradictions.append(LONG_BELOW_PUT_WALL)
        if vix > 22.0 and c059_macro_gate_pass is False:
            contradictions.append(C059_MACRO_CASCADE_VETO)
            hard_vetoes.append(C059_MACRO_CASCADE_VETO)

    tier = str(candidate.get("dp_edge_evidence_tier") or "").upper()
    if tier == "UNPROVEN_BOUNCE_ARTIFACT" and float(candidate.get("confidence") or 0.0) < 75.0:
        contradictions.append(DP_UNPROVEN_BOUNCE)
    return contradictions, hard_vetoes


def quant_ev_stress_node(state: SignalDeliberationState) -> Dict[str, Any]:
    """Brutal deterministic math gate: geometry, R:R, 2x-cost EV, hard vetoes."""
    started = time.monotonic()
    candidate = dict(state.get("candidate") or {})
    ctx = dict(state.get("pit_context") or {})
    action = str(candidate.get("action") or "").upper()
    audit: List[Dict[str, Any]] = []
    kill_reasons: List[str] = []

    if action not in DIRECTIONAL_ACTIONS:
        gate: Dict[str, Any] = {
            "evaluated": False,
            "reason": f"non_directional_{action}",
            "geometry_valid": True,
            "passes_ev_2x": True,
            "hard_vetoes": [],
            "contradictions": [],
        }
        return {
            "quant_ev_gate": gate,
            "audit_trail": audit + [{"node": "quant_ev_stress", "skipped": True, "action": action}],
            "node_timings_ms": {"quant_ev_stress": (time.monotonic() - started) * 1000.0},
        }

    entry = _as_float(candidate.get("entry_price"))
    stop = _as_float(candidate.get("stop_price"))
    target = _as_float(candidate.get("target_price"))
    geometry_valid = _check_geometry(action, entry, stop, target)
    if not geometry_valid:
        kill_reasons.append(FATAL_GEOMETRY)

    reward_bps = abs(target - entry) / entry * 10000.0 if (geometry_valid and entry) else 0.0
    risk_bps = abs(entry - stop) / entry * 10000.0 if (geometry_valid and entry) else 0.0
    rr_ratio = reward_bps / max(risk_bps, 0.01)
    rr_pass = rr_ratio >= RR_MIN_PASS
    if not rr_pass:
        kill_reasons.append(RR_BELOW_MIN)
        if rr_ratio < RR_FATAL_BELOW:
            kill_reasons[-1] = "FATAL_" + RR_BELOW_MIN

    cost_1x = COST_1X_LIQUID_BPS if candidate.get("symbol") in LIQUID_ETFS else COST_1X_OTHER_BPS
    cost_2x = 2.0 * cost_1x

    contradictions, hard_vetoes = _structural_contradictions(action, candidate, ctx)
    kill_reasons.extend(contradictions)
    kill_reasons.extend(hard_vetoes)

    raw_conf = _as_float(candidate.get("confidence")) or 0.0
    p_win = min(P_WIN_MAX, max(P_WIN_MIN, raw_conf / 100.0))
    p_win = max(P_WIN_FLOOR, p_win - CONTRADICTION_PENALTY * len(contradictions))
    expected_edge = p_win * reward_bps - (1.0 - p_win) * risk_bps
    net_ev_1x = expected_edge - cost_1x
    net_ev_2x = expected_edge - cost_2x
    passes_ev_2x = bool(geometry_valid and rr_pass and net_ev_2x > 0.0 and not hard_vetoes)

    gate = {
        "evaluated": True,
        "action": action,
        "geometry_valid": geometry_valid,
        "reward_bps": round(reward_bps, 2),
        "risk_bps": round(risk_bps, 2),
        "rr_ratio": round(rr_ratio, 3),
        "rr_pass": rr_pass,
        "cost_1x_bps": cost_1x,
        "cost_2x_bps": cost_2x,
        "p_win_prior": round(p_win, 4),
        "net_ev_1x_bps": round(net_ev_1x, 2),
        "net_ev_2x_bps": round(net_ev_2x, 2),
        "passes_ev_2x": passes_ev_2x,
        "contradictions": contradictions,
        "hard_vetoes": hard_vetoes,
    }
    audit.append(
        {
            "node": "quant_ev_stress",
            "geometry_valid": geometry_valid,
            "rr_ratio": gate["rr_ratio"],
            "net_ev_2x_bps": gate["net_ev_2x_bps"],
            "passes_ev_2x": passes_ev_2x,
            "hard_vetoes": hard_vetoes,
        }
    )
    updates: Dict[str, Any] = {
        "quant_ev_gate": gate,
        "audit_trail": audit,
        "node_timings_ms": {"quant_ev_stress": (time.monotonic() - started) * 1000.0},
    }
    if kill_reasons:
        updates["kill_reasons"] = kill_reasons
    return updates
