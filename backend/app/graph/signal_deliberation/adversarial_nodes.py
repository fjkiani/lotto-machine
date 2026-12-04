"""Adversarial nodes: proponent, red-team prosecutor, rebuttal, chief risk arbiter."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from backend.app.graph.signal_deliberation.state import (
    VERDICT_FIRE,
    VERDICT_KILLED,
    VERDICT_WATCH,
    SignalDeliberationState,
)

CONTESTED_ZONE_LOW = 45.0
CONTESTED_ZONE_HIGH = 80.0
FIRE_SEVERITY_MAX = 55.0
KILL_SEVERITY = 82.0
WATCH_SEVERITY = 70.0
FIRE_CONF_MIN = 60.0
MASTER_CONF_MIN = 75.0
MASTER_RR_MIN = 1.8
MASTER_EV_MIN = 5.0
ESCALATION_STEP = 12.0
LLM_TIMEOUT_SECONDS = 12.0
VISIBLE_WATCH_SOURCES = ("signalbrain", "synthesis", "live", "darkpooltrend", "oracle")


def _provider_ready() -> bool:
    try:
        from backend.app.graph.llm_client.provider import provider_configured

        return any(provider_configured(p) for p in ("openrouter", "gemini", "grok"))
    except Exception:
        return False


def _llm_chat(messages: List[Dict[str, str]]) -> Optional[str]:
    try:
        from backend.app.graph.llm_client.complete import complete_chat
        from backend.app.graph.llm_client.provider import provider_configured
        from backend.app.graph.llm_client.state import google_billing_dead

        prov = None
        if google_billing_dead() and provider_configured("openrouter"):
            prov = "openrouter"
        res = complete_chat(messages, max_tokens=600, timeout=LLM_TIMEOUT_SECONDS, provider=prov)
        if isinstance(res, dict):
            text = str(res.get("content") or "").strip()
            if not text and prov is None and provider_configured("openrouter"):
                res2 = complete_chat(
                    messages, max_tokens=600, timeout=LLM_TIMEOUT_SECONDS, provider="openrouter"
                )
                if isinstance(res2, dict):
                    text = str(res2.get("content") or "").strip()
            return text or None
        if isinstance(res, str):
            return res.strip() or None
        return None
    except Exception:
        return None


def proponent_node(state: SignalDeliberationState) -> Dict[str, Any]:
    started = time.monotonic()
    candidate = dict(state.get("candidate") or {})
    gate = dict(state.get("quant_ev_gate") or {})
    case = {
        "edge_mechanism": str(
            candidate.get("edge_mechanism")
            or candidate.get("rationale")
            or candidate.get("title")
            or "quantitative edge asserted by source model"
        ),
        "invalidation_level": candidate.get("stop_price"),
        "conviction_raw": candidate.get("confidence"),
        "rr_ratio": gate.get("rr_ratio"),
        "net_ev_2x_bps": gate.get("net_ev_2x_bps"),
    }
    return {
        "proponent_case": case,
        "audit_trail": [
            {"node": "proponent", "conviction_raw": case["conviction_raw"], "rr_ratio": case["rr_ratio"]}
        ],
        "node_timings_ms": {"proponent": (time.monotonic() - started) * 1000.0},
    }


def _kill_chain_confluence(ctx: Dict[str, Any]) -> str:
    value = ctx.get("kill_chain_confluence") or (ctx.get("kill_chain") or {}).get("confluence")
    return str(value or "").upper()


def red_team_prosecutor_node(state: SignalDeliberationState) -> Dict[str, Any]:
    started = time.monotonic()
    candidate = dict(state.get("candidate") or {})
    ctx = dict(state.get("pit_context") or {})
    gate = dict(state.get("quant_ev_gate") or {})
    round_index = int(state.get("round_index") or 0) + 1

    contradictions: List[str] = list(gate.get("contradictions") or [])
    contradictions.extend(gate.get("hard_vetoes") or [])
    fatal_flaw: Optional[str] = None
    if gate.get("geometry_valid") is False:
        fatal_flaw = "FATAL_GEOMETRY_INVALID_LEVELS"
    elif gate.get("rr_pass") is False:
        fatal_flaw = "FATAL_RR_BELOW_MIN"

    severity = 30.0
    if not gate.get("passes_ev_2x", True):
        severity += 35.0
    severity += 8.0 * len(gate.get("contradictions") or [])
    severity += 10.0 * len(gate.get("hard_vetoes") or [])
    if ctx.get("manual_macro_env_tainted"):
        severity += 8.0
        contradictions.append("MANUAL_MACRO_ENV_TAINTED")
    confluence = _kill_chain_confluence(ctx)
    if confluence in ("DOUBLE", "TRIPLE"):
        severity -= 8.0

    # Round-2 adjustment: strong numeric rebuttal softens; weak rebuttal escalates.
    rebuttal = dict(state.get("rebuttal_case") or {})
    if round_index >= 2 and rebuttal:
        strength = float(rebuttal.get("rebuttal_strength") or 0.0)
        unresolved = list(rebuttal.get("unresolved_flaws") or [])
        strong = (
            float(gate.get("rr_ratio") or 0.0) >= 2.2
            and float(gate.get("net_ev_2x_bps") or 0.0) >= 15.0
            and not gate.get("hard_vetoes")
            and confluence in ("DOUBLE", "TRIPLE")
        )
        if strong and not unresolved:
            severity -= strength
        else:
            severity += ESCALATION_STEP

    severity = max(0.0, min(100.0, severity))

    allow_llm = bool(state.get("allow_llm")) and _provider_ready()
    llm_note = None
    if allow_llm:
        reply = _llm_chat(
            [
                {"role": "system", "content": "You are a brutal red-team trading prosecutor. Be terse."},
                {"role": "user", "content": f"Attack this signal: {candidate} with context {ctx}"},
            ]
        )
        if reply:
            llm_note = reply[:400]

    attack = {
        "severity_score": round(severity, 1),
        "contradictions": contradictions,
        "fatal_flaw": fatal_flaw,
        "round_index": round_index,
        "llm_used": allow_llm,
        "llm_note": llm_note,
    }
    return {
        "red_team_attack": attack,
        "round_index": round_index,
        "audit_trail": [
            {
                "node": "red_team_prosecutor",
                "severity_score": attack["severity_score"],
                "fatal_flaw": fatal_flaw,
                "round_index": round_index,
            }
        ],
        "node_timings_ms": {"red_team_prosecutor": (time.monotonic() - started) * 1000.0},
    }


def rebuttal_node(state: SignalDeliberationState) -> Dict[str, Any]:
    started = time.monotonic()
    ctx = dict(state.get("pit_context") or {})
    gate = dict(state.get("quant_ev_gate") or {})
    attack = dict(state.get("red_team_attack") or {})
    defense_points: List[str] = []
    unresolved: List[str] = []

    for contradiction in attack.get("contradictions") or []:
        if contradiction == "SHORT_ABOVE_CALL_WALL_BREAKOUT":
            pts_above = ctx.get("pts_above_call_wall")
            if pts_above is not None and float(pts_above) <= 0.2:
                defense_points.append("SPY_BACK_INSIDE_CALL_WALL")
            else:
                unresolved.append(contradiction)
        elif contradiction in ("H2_SHORT_RIP_VETO", "C059_MACRO_CASCADE_VETO"):
            unresolved.append(contradiction)
        elif contradiction == "MANUAL_MACRO_ENV_TAINTED":
            unresolved.append(contradiction)
        else:
            defense_points.append(f"REBUTTED:{contradiction}")

    if gate.get("rr_ratio") is not None and float(gate["rr_ratio"]) >= 2.0:
        defense_points.append("STRONG_RR")
    confluence = _kill_chain_confluence(ctx)
    if confluence in ("DOUBLE", "TRIPLE"):
        defense_points.append(f"KILL_CHAIN_{confluence}")

    rebuttal_strength = max(0.0, min(25.0, 5.0 * len(defense_points)))
    case = {
        "defense_points": defense_points,
        "unresolved_flaws": unresolved,
        "rebuttal_strength": round(rebuttal_strength, 1),
    }
    return {
        "rebuttal_case": case,
        "audit_trail": [{"node": "rebuttal", "rebuttal_strength": case["rebuttal_strength"]}],
        "node_timings_ms": {"rebuttal": (time.monotonic() - started) * 1000.0},
    }


def chief_risk_arbiter_node(state: SignalDeliberationState) -> Dict[str, Any]:
    started = time.monotonic()
    candidate = dict(state.get("candidate") or {})
    gate = dict(state.get("quant_ev_gate") or {})
    attack = dict(state.get("red_team_attack") or {})
    short_circuit = state.get("short_circuit_verdict")
    severity = float(attack.get("severity_score") or 0.0)
    fatal_flaw = attack.get("fatal_flaw")
    source = str(candidate.get("source") or candidate.get("type") or "").lower()
    kill_reasons = list(state.get("kill_reasons") or [])
    calibrated = max(0.0, min(100.0, float(candidate.get("confidence") or 0.0)))
    hard_reasons = {"SMOKE_TEST_SLUG", "PAYWALL_FALLBACK", "STALE_SIGNAL_AGE", "C059_MACRO_CASCADE_VETO", "H2_SHORT_RIP_VETO"}

    verdict = VERDICT_WATCH
    action = "WATCH"
    master_eligible = False

    if short_circuit == VERDICT_KILLED or fatal_flaw or severity >= KILL_SEVERITY:
        verdict = VERDICT_KILLED
        action = "WATCH"
    elif not gate.get("passes_ev_2x", False) or severity >= WATCH_SEVERITY:
        if any(reason in hard_reasons for reason in kill_reasons) or source not in {
            name.lower() for name in VISIBLE_WATCH_SOURCES
        }:
            verdict = VERDICT_KILLED
        else:
            verdict = VERDICT_WATCH
    elif gate.get("passes_ev_2x") and severity < FIRE_SEVERITY_MAX and calibrated >= FIRE_CONF_MIN:
        verdict = VERDICT_FIRE
        action = str(candidate.get("action") or "WATCH")
        master_eligible = bool(
            calibrated >= MASTER_CONF_MIN
            and float(gate.get("rr_ratio") or 0.0) >= MASTER_RR_MIN
            and float(gate.get("net_ev_2x_bps") or 0.0) >= MASTER_EV_MIN
        )

    if verdict == VERDICT_FIRE:
        summary = (
            f"{candidate.get('symbol')} {action} survives brutal graph deliberation "
            f"(severity={severity:.0f}, EV2x={gate.get('net_ev_2x_bps')}bps, rr={gate.get('rr_ratio')})."
        )
    elif verdict == VERDICT_KILLED:
        summary = f"{candidate.get('symbol')} {candidate.get('action')} KILLED by graph: {kill_reasons or fatal_flaw}."
    else:
        summary = f"{candidate.get('symbol')} downgraded to WATCH (severity={severity:.0f}, EV2x={gate.get('net_ev_2x_bps')}bps)."

    return {
        "final_verdict": verdict,
        "final_action": action,
        "calibrated_confidence": round(calibrated, 1),
        "master_eligible": master_eligible,
        "summary_sentence": summary,
        "audit_trail": [
            {
                "node": "chief_risk_arbiter",
                "final_verdict": verdict,
                "final_action": action,
                "master_eligible": master_eligible,
                "severity_score": round(severity, 1),
            }
        ],
        "node_timings_ms": {"chief_risk_arbiter": (time.monotonic() - started) * 1000.0},
    }
