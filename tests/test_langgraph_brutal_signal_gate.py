"""Brutal zero-mock test suite for the cyclic LangGraph pre-fire signal gate.

No StateGraph mocking: every test drives the REAL compiled langgraph graph.
"""
from __future__ import annotations

import gc

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


# ── Fixtures ─────────────────────────────────────────────────────────────────

BUG_SIGNAL = {
    "id": "SYNTHESIS_SPY_2026-12-01",
    "symbol": "SPY",
    "action": "SHORT",
    "confidence": 59.9,
    "entry_price": 738.95,
    "stop_price": 739.55,
    "target_price": 737.45,
    "is_master": True,
    "source": "SignalBrain",
    "type": "synthesis",
}
BUG_PIT = {
    "spot_price": 739.74,
    "call_wall": 734.0,
    "put_wall": 730.0,
    "gex_regime": "POSITIVE",
    "vix": 19.26,
}
STRONG_SIGNAL = {
    "id": "oracle-strong-long",
    "symbol": "SPY",
    "action": "LONG",
    "confidence": 84.0,
    "entry_price": 735.00,
    "stop_price": 733.50,
    "target_price": 739.50,
    "source": "Oracle",
}
STRONG_PIT = {
    "spot_price": 735.20,
    "call_wall": 742.0,
    "put_wall": 733.0,
    "gex_regime": "POSITIVE",
    "vix": 17.5,
    "c059_macro_gate_pass": True,
    "kill_chain_confluence": "TRIPLE",
}


@pytest.fixture()
def client():
    from backend.app.api.v1.signals import router as signals_router

    app = FastAPI()
    app.include_router(signals_router, prefix="/api/v1")
    return TestClient(app)


# ── 1. Topology + MemorySaver FIFO eviction (cap 8) ─────────────────────────

def test_graph_topology_compiles_and_executes_real_stategraph():
    from backend.app.graph.signal_deliberation.pipeline import get_deliberation_graph

    graph = get_deliberation_graph()
    nodes = set(graph.get_graph().nodes)
    assert {
        "pit_context",
        "quant_ev_stress",
        "proponent",
        "red_team_prosecutor",
        "rebuttal",
        "arbiter",
    } <= nodes
    # Real langgraph StateGraph with a real checkpointer — not a stub.
    from langgraph.graph.state import CompiledStateGraph

    assert isinstance(graph, CompiledStateGraph)
    result = graph.invoke(
        {
            "run_id": "topology-test",
            "candidate": dict(STRONG_SIGNAL),
            "pit_context": dict(STRONG_PIT),
            "allow_llm": False,
            "max_rounds": 2,
            "round_index": 0,
            "audit_trail": [],
            "kill_reasons": [],
            "node_timings_ms": {},
        },
        config={"configurable": {"thread_id": "topology-test"}},
    )
    assert result["final_verdict"] in ("FIRE_SIGNAL", "DOWNGRADE_WATCH", "KILLED_BY_GRAPH")


def test_memory_saver_fifo_eviction_cap_8():
    from backend.app.graph.signal_deliberation import pipeline as pl

    pl._thread_ids_fifo.clear()
    for i in range(12):
        pl._thread_ids_fifo.append(f"evict-thread-{i}")
        pl._evict_old_checkpoints()
        gc.collect()
    assert len(pl._thread_ids_fifo) <= pl._MAX_CHECKPOINT_THREADS == 8
    # Oldest threads were evicted FIFO
    assert pl._thread_ids_fifo[0] == f"evict-thread-{12 - pl._MAX_CHECKPOINT_THREADS}"
    pl._thread_ids_fifo.clear()


# ── 2. The exact 2026-12-01 production bug ──────────────────────────────────

def test_2026_12_01_signalbrain_short_spy_bug_is_vetoed():
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    out = deliberate_signal_before_fire(dict(BUG_SIGNAL), pit_context=dict(BUG_PIT))
    gd = out["graph_deliberation"]
    assert out["action"] in ("WATCH", "KILLED_BY_GRAPH") or out["action"] == "WATCH"
    assert gd["final_verdict"] in ("DOWNGRADE_WATCH", "KILLED_BY_GRAPH")
    assert out["is_master"] is False
    assert out["is_primary"] is False
    assert "SHORT_ABOVE_CALL_WALL_BREAKOUT" in gd["kill_reasons"]
    qeg = gd["quant_ev_gate"]
    assert qeg["passes_ev_2x"] is False
    assert qeg["rr_ratio"] == pytest.approx(2.5, abs=0.01)
    assert qeg["net_ev_2x_bps"] == pytest.approx(-12.21, abs=0.2)
    assert "SHORT_ABOVE_CALL_WALL_BREAKOUT" in qeg["hard_vetoes"]


# ── 3. PAYWALL_FALLBACK hard kill ────────────────────────────────────────────

def test_paywall_fallback_dark_pool_short_is_killed_at_pit_context():
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    signal = {
        "id": "dpt-spy-short",
        "symbol": "SPY",
        "action": "SHORT",
        "confidence": 95,
        "entry_price": 738.0,
        "stop_price": 741.0,
        "target_price": 730.0,
        "source": "DarkPoolTrend",
        "title": "SHORT SPY @ 95% [PAYWALL_FALLBACK]",
    }
    out = deliberate_signal_before_fire(signal, pit_context=dict(BUG_PIT))
    gd = out["graph_deliberation"]
    assert gd["final_verdict"] == "KILLED_BY_GRAPH"
    assert "PAYWALL_FALLBACK" in gd["kill_reasons"]
    # Short-circuited at pit_context: quant_ev_stress never ran
    audit_nodes = [a["node"] for a in gd["audit_trail"]]
    assert "quant_ev_stress" not in audit_nodes
    assert out["is_master"] is False


# ── 4. Smoke slug kill ───────────────────────────────────────────────────────

def test_smoke_slug_candidate_is_killed():
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    signal = {
        "id": "smoke-test-spy",
        "symbol": "SPY",
        "action": "LONG",
        "confidence": 99,
        "entry_price": 730.0,
        "stop_price": 728.0,
        "target_price": 740.0,
        "source": "UnitSmoke",
    }
    out = deliberate_signal_before_fire(signal, pit_context=dict(STRONG_PIT))
    gd = out["graph_deliberation"]
    assert gd["final_verdict"] == "KILLED_BY_GRAPH"
    assert "SMOKE_TEST_SLUG" in gd["kill_reasons"]
    assert out["action"] == "WATCH"


# ── 5. Bad R:R / 2x slippage killer ──────────────────────────────────────────

def test_bad_reward_to_risk_fails_ev_2x_gate():
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    signal = {
        "id": "bad-rr-long",
        "symbol": "SPY",
        "action": "LONG",
        "confidence": 70.0,
        "entry_price": 739.00,
        "stop_price": 735.00,
        "target_price": 739.20,
        "source": "Oracle",
    }
    out = deliberate_signal_before_fire(signal, pit_context={"spot_price": 739.0})
    gd = out["graph_deliberation"]
    qeg = gd["quant_ev_gate"]
    assert qeg["passes_ev_2x"] is False
    assert qeg["reward_bps"] == pytest.approx(2.71, abs=0.05)
    assert qeg["cost_2x_bps"] == pytest.approx(16.0, abs=0.01)
    assert qeg["net_ev_2x_bps"] < 0
    assert gd["final_verdict"] == "KILLED_BY_GRAPH"


# ── 6. Cyclic adversarial re-challenge loop ─────────────────────────────────

def test_contested_candidate_triggers_rebuttal_cycle_two_rounds():
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    signal = {
        "id": "contested-cycle-long",
        "symbol": "SPY",
        "action": "LONG",
        "confidence": 25.0,
        "entry_price": 100.0,
        "stop_price": 99.0,
        "target_price": 101.5,
        "source": "Oracle",
    }
    out = deliberate_signal_before_fire(signal, pit_context={"spot_price": 100.0, "vix": 15.0})
    gd = out["graph_deliberation"]
    assert gd["rounds_executed"] == 2
    audit_nodes = [a["node"] for a in gd["audit_trail"]]
    assert "rebuttal" in audit_nodes
    # Cycle shape: prosecutor → rebuttal → prosecutor
    assert audit_nodes.index("rebuttal") < len(audit_nodes) - 1
    assert audit_nodes.count("red_team_prosecutor") == 2
    # Weak rebuttal escalates severity round-over-round
    severities = [a["severity_score"] for a in gd["audit_trail"] if a["node"] == "red_team_prosecutor"]
    assert severities[1] > severities[0]
    assert gd["final_verdict"] in ("DOWNGRADE_WATCH", "KILLED_BY_GRAPH")
    assert out["is_master"] is False


# ── 7. Strong multi-confluence candidate fires ───────────────────────────────

def test_strong_confluence_long_fires_and_is_master_eligible():
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    out = deliberate_signal_before_fire(dict(STRONG_SIGNAL), pit_context=dict(STRONG_PIT))
    gd = out["graph_deliberation"]
    assert gd["final_verdict"] == "FIRE_SIGNAL"
    assert out["action"] == "LONG"
    assert out["is_master"] is True
    assert out["is_primary"] is True
    qeg = gd["quant_ev_gate"]
    assert qeg["rr_ratio"] == pytest.approx(3.0, abs=0.01)
    assert qeg["net_ev_2x_bps"] == pytest.approx(30.53, abs=0.2)
    assert qeg["passes_ev_2x"] is True
    assert qeg["hard_vetoes"] == []
    assert out["confidence"] >= 60.0


# ── 8. POST /signals/deliberate endpoint ─────────────────────────────────────

def test_post_signals_deliberate_returns_audit_and_quant_gate(client):
    resp = client.post(
        "/api/v1/signals/deliberate",
        json={"signal": dict(BUG_SIGNAL), "pit_context": dict(BUG_PIT), "allow_llm": False},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["graph_deliberation"]["final_verdict"] in ("DOWNGRADE_WATCH", "KILLED_BY_GRAPH")
    assert isinstance(body["audit_trail"], list) and body["audit_trail"]
    assert body["quant_ev_gate"]["passes_ev_2x"] is False
    assert "SHORT_ABOVE_CALL_WALL_BREAKOUT" in body["graph_deliberation"]["kill_reasons"]

    strong = client.post(
        "/api/v1/signals/deliberate",
        json={"signal": dict(STRONG_SIGNAL), "pit_context": dict(STRONG_PIT), "max_rounds": 2},
    )
    assert strong.status_code == 200
    assert strong.json()["graph_deliberation"]["final_verdict"] == "FIRE_SIGNAL"


# ── 9. GET /signals surfaces graph summary, never unvetted master rows ──────

def test_get_signals_includes_graph_summary_and_no_unvetted_master(client, monkeypatch):
    import backend.app.api.v1.signals.aggregate as agg

    def _fake_source(*_a, **_k):
        return []

    monkeypatch.setattr(agg, "_parallel_fetch_sources", lambda *a, **k: [])
    monkeypatch.setattr(agg, "compute_kill_chain", lambda *a, **k: None)
    monkeypatch.setattr(agg, "load_recent_oracle_signals", lambda *a, **k: [])
    monkeypatch.setattr(agg, "fetch_synthesis_master", lambda *a, **k: dict(BUG_SIGNAL))
    def _fake_safe_fetch_value(name, fn, timeout=0, default=None):
        try:
            return fn()
        except Exception:
            return default

    monkeypatch.setattr(agg, "_safe_fetch_value", _fake_safe_fetch_value)
    monkeypatch.setattr(agg, "_safe_fetch", lambda name, fn, timeout=0, default=None: ([] if default is None else default))

    agg._signals_cache.clear()
    resp = client.get("/api/v1/signals")
    assert resp.status_code == 200
    body = resp.json()
    assert "graph_deliberation_summary" in body
    summary = body["graph_deliberation_summary"]
    assert summary.get("gated", 0) >= 1 or summary.get("killed", 0) >= 1
    for sig in body["signals"]:
        if sig.get("is_master") and str(sig.get("action") or "").upper() in ("LONG", "SHORT"):
            gd = sig.get("graph_deliberation") or {}
            qeg = gd.get("quant_ev_gate") or {}
            assert qeg.get("passes_ev_2x") is True or gd.get("final_verdict") == "FIRE_SIGNAL"
    # The vetoed SignalBrain bug row must NOT appear as an unvetted master SHORT
    synth = body.get("synthesis") or {}
    if synth.get("present"):
        assert not (
            synth.get("action") == "SHORT"
            and synth.get("is_master")
            and str(synth.get("symbol") or "").upper() == "SPY"
        )


# ── 10. Oracle decide path: graph gate attaches + KILLED skips persist ──────

def test_oracle_decide_response_attaches_graph_deliberation_and_skips_persist(monkeypatch):
    import backend.app.api.v1.oracle.decide as decide_mod
    import backend.app.api.v1.oracle as oracle_pkg
    from backend.app.signals import high_vix_regime_engine as hve

    monkeypatch.setattr(oracle_pkg, "decide_buy_sell", lambda *a, **k: {
        "action": "SHORT",
        "sentence": "unvetted short",
        "confidence": 0.599,
        "model": "test",
        "tier": "decision",
    })
    monkeypatch.setattr(oracle_pkg, "provider_configured", lambda _p: True)
    monkeypatch.setattr(oracle_pkg, "active_provider", lambda _p=None: "gemini")
    # Regime gate approves so the brutal graph gate is what kills the SHORT (no levels).
    monkeypatch.setattr(
        hve,
        "vet_proposed_trade",
        lambda **kwargs: {
            "approved": True,
            "veto": None,
            "sizing": {"triple_kill": False, "no_trade": False, "recommended_size": 0.25},
            "active_signals": [],
            "evidence_tier": "VALIDATED_LEAD_OOS_PENDING",
        },
    )

    decision = {
        "action": "SHORT",
        "sentence": "unvetted short",
        "confidence": 0.599,
        "model": "test",
        "tier": "decision",
    }
    resp = decide_mod._decision_response(
        decision,
        "SPY",
        0,
        title="unvetted short",
        slug="decide-short-veto",
        persist=True,
    )
    assert resp["vetoed_by_brutal_graph"] is True
    assert resp["action"] == "WATCH"
    gd = resp["graph_deliberation"]
    assert gd["final_verdict"] == "KILLED_BY_GRAPH"
    assert "FATAL_GEOMETRY_INVALID_LEVELS" in gd["kill_reasons"]
    assert gd["quant_ev_gate"]["passes_ev_2x"] is False


# ── 11. Live signal generator gate ───────────────────────────────────────────

def test_signal_generator_langgraph_gate_drops_and_downgrades():
    import sys
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[1]
    lm_core = str(repo_root / "live_monitoring" / "core")
    if lm_core not in sys.path:
        sys.path.insert(0, lm_core)
    from signal_generator import SignalGenerator
    from lottery_signals import LiveSignal, SignalAction

    gen = SignalGenerator()
    assert gen.use_langgraph_gate is True

    bug = LiveSignal(
        symbol="SPY",
        action=SignalAction.SELL,
        entry_price=738.95,
        stop_price=739.55,
        target_price=737.45,
        confidence=0.599,
        is_master_signal=True,
        is_actionable=True,
    )
    strong = LiveSignal(
        symbol="SPY",
        action=SignalAction.BUY,
        entry_price=735.0,
        stop_price=733.5,
        target_price=739.5,
        confidence=0.84,
        is_master_signal=False,
        is_actionable=True,
    )
    watch_row = LiveSignal(symbol="SPY", action=SignalAction.BUY, confidence=0.10)
    watch_row.action = "WATCH"  # non-directional pass-through
    watch_row.is_actionable = False

    survivors = gen._gate_live_signals_with_langgraph([bug, strong, watch_row])
    ids = [id(s) for s in survivors]
    # The bug SHORT SPY (no wall context offline, negative 2x EV) is killed and dropped
    assert id(bug) not in ids
    assert id(watch_row) in ids  # non-directional rows pass through untouched
    assert id(strong) in ids
    assert strong.is_actionable is True
    for s in survivors:
        act = getattr(getattr(s, "action", None), "name", str(getattr(s, "action", "")))
        assert str(act).upper() not in ("SELL", "SHORT") or s is not bug


# ── 12. C059 macro cascade NameError + veto (vix>22) ─────────────────────────

def test_c059_macro_cascade_vix_high_pass_vs_veto_no_nameerror():
    """vix>22 LONG must not NameError; c059 True survives, False is hard-killed."""
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    base = {
        "id": "c059-long-spy",
        "symbol": "SPY",
        "action": "LONG",
        "confidence": 84.0,
        "entry_price": 735.00,
        "stop_price": 733.50,
        "target_price": 739.50,
        "source": "Oracle",
    }
    pit_pass = {
        "spot_price": 735.20,
        "call_wall": 742.0,
        "put_wall": 733.0,
        "gex_regime": "POSITIVE",
        "vix": 26.5,
        "c059_macro_gate_pass": True,
        "kill_chain_confluence": "TRIPLE",
    }
    out_pass = deliberate_signal_before_fire(dict(base), pit_context=dict(pit_pass))
    assert out_pass["graph_deliberation"]["final_verdict"] == "FIRE_SIGNAL"
    assert out_pass["action"] == "LONG"
    assert "C059_MACRO_CASCADE_VETO" not in out_pass["graph_deliberation"]["kill_reasons"]

    pit_fail = dict(pit_pass)
    pit_fail["c059_macro_gate_pass"] = False
    out_fail = deliberate_signal_before_fire(dict(base), pit_context=pit_fail)
    gd = out_fail["graph_deliberation"]
    assert gd["final_verdict"] == "KILLED_BY_GRAPH"
    assert "C059_MACRO_CASCADE_VETO" in gd["kill_reasons"]
    assert "C059_MACRO_CASCADE_VETO" in (gd.get("quant_ev_gate") or {}).get("hard_vetoes", [])


# ── 13. Oracle decide: wall-synthesized brackets survive; above-call SHORT veto ─

def test_oracle_decide_synthesizes_brackets_and_vetoes_above_call_wall(monkeypatch):
    import backend.app.api.v1.oracle.decide as decide_mod
    import backend.app.api.v1.oracle as oracle_pkg
    from backend.app.signals import high_vix_regime_engine as hve

    monkeypatch.setattr(oracle_pkg, "provider_configured", lambda _p: True)
    monkeypatch.setattr(oracle_pkg, "active_provider", lambda _p=None: "gemini")
    monkeypatch.setattr(
        hve,
        "vet_proposed_trade",
        lambda **kwargs: {
            "approved": True,
            "veto": None,
            "sizing": {"triple_kill": False, "no_trade": False, "recommended_size": 0.25},
            "active_signals": [],
            "evidence_tier": "VALIDATED_LEAD_OOS_PENDING",
        },
    )

    # Aligned LONG with walls — missing entry/stop/target must synthesize, not false-kill.
    monkeypatch.setattr(
        oracle_pkg,
        "decide_buy_sell",
        lambda *a, **k: {
            "action": "LONG",
            "sentence": "aligned long at walls",
            "confidence": 0.82,
            "model": "test",
            "tier": "decision",
        },
    )
    long_resp = decide_mod._decision_response(
        {
            "action": "LONG",
            "sentence": "aligned long at walls",
            "confidence": 0.82,
            "model": "test",
            "tier": "decision",
        },
        "SPY",
        0,
        title="aligned long",
        slug="decide-long-walls",
        kill_chain_snapshot={
            "spot_price": 731.0,
            "put_wall": 730.0,
            "call_wall": 736.0,
            "vix": 18.0,
            "gex_regime": "POSITIVE",
            "c059_macro_gate_pass": True,
            "kill_chain_confluence": "TRIPLE",
        },
        persist=False,
    )
    assert long_resp.get("vetoed_by_brutal_graph") is not True
    assert long_resp["action"] == "LONG"
    assert long_resp["graph_deliberation"]["final_verdict"] == "FIRE_SIGNAL"

    # SHORT above call wall must veto to WATCH.
    monkeypatch.setattr(
        oracle_pkg,
        "decide_buy_sell",
        lambda *a, **k: {
            "action": "SHORT",
            "sentence": "short above call wall",
            "confidence": 0.82,
            "model": "test",
            "tier": "decision",
        },
    )
    short_resp = decide_mod._decision_response(
        {
            "action": "SHORT",
            "sentence": "short above call wall",
            "confidence": 0.82,
            "model": "test",
            "tier": "decision",
        },
        "SPY",
        0,
        title="short above wall",
        slug="decide-short-above-wall",
        kill_chain_snapshot={
            "spot_price": 739.74,
            "call_wall": 734.0,
            "put_wall": 730.0,
            "vix": 18.0,
            "gex_regime": "POSITIVE",
        },
        persist=False,
    )
    assert short_resp["vetoed_by_brutal_graph"] is True
    assert short_resp["action"] == "WATCH"
    assert "SHORT_ABOVE_CALL_WALL_BREAKOUT" in short_resp["graph_deliberation"]["kill_reasons"]


# ── 14. Smoke false-positive: prose "retest-high" / "backtest-" must NOT kill ─

def test_prose_retest_backtest_description_is_not_smoke_killed():
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    signal = {
        "id": "live-spy-breakout-001",
        "slug": "institutional-sweep-confirmed",
        "symbol": "SPY",
        "action": "LONG",
        "confidence": 84.0,
        "entry_price": 735.00,
        "stop_price": 733.50,
        "target_price": 739.50,
        "source": "Oracle",
        "title": "Breakout retest-high",
        "description": (
            "Breakout retest-high confirmed after backtest-verified institutional sweep"
        ),
    }
    out = deliberate_signal_before_fire(signal, pit_context=dict(STRONG_PIT))
    gd = out["graph_deliberation"]
    assert "SMOKE_TEST_SLUG" not in gd["kill_reasons"]
    assert gd["final_verdict"] == "FIRE_SIGNAL"


# ── 15. spot_price derived from entry_price when pit omits spot ───────────────

def test_entry_price_spot_fallback_triggers_short_above_call_wall():
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    signal = {
        "id": "live-spy-short-no-spot",
        "symbol": "SPY",
        "action": "SHORT",
        "confidence": 59.9,
        "entry_price": 738.95,
        "stop_price": 739.55,
        "target_price": 737.45,
        "is_master": True,
        "source": "SignalBrain",
    }
    pit = {
        "call_wall": 734.0,
        "put_wall": 730.0,
        "gex_regime": "POSITIVE",
        # spot_price intentionally omitted — must derive 738.95 from entry_price
    }
    out = deliberate_signal_before_fire(signal, pit_context=pit)
    gd = out["graph_deliberation"]
    assert "SHORT_ABOVE_CALL_WALL_BREAKOUT" in gd["kill_reasons"]
    assert gd["final_verdict"] in ("DOWNGRADE_WATCH", "KILLED_BY_GRAPH")


# ── 16. LiveSignalGenerator wires InstitutionalContext walls into the gate ───

def test_signal_generator_passes_inst_context_walls_and_kills_short_above_call():
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    repo_root = Path(__file__).resolve().parents[1]
    lm_core = str(repo_root / "live_monitoring" / "core")
    if lm_core not in sys.path:
        sys.path.insert(0, lm_core)
    from signal_generator import SignalGenerator
    from lottery_signals import LiveSignal, SignalAction

    gen = SignalGenerator()
    bug = LiveSignal(
        symbol="SPY",
        action=SignalAction.SELL,
        entry_price=738.95,
        stop_price=739.55,
        target_price=737.45,
        confidence=0.599,
        is_master_signal=True,
        is_actionable=True,
    )
    # InstitutionalContext-like object carrying walls/price (getattr path).
    inst = SimpleNamespace(
        spot_price=739.74,
        call_wall=734.0,
        put_wall=730.0,
        gex_regime="POSITIVE",
        vix=19.26,
        wall_status="held",
    )
    survivors = gen._gate_live_signals_with_langgraph([bug], context=inst)
    assert id(bug) not in [id(s) for s in survivors]


# ── 17. Batch gate reuses per-symbol hydrated pit_context ────────────────────

def test_batch_gate_reuses_per_symbol_hydrated_context(monkeypatch):
    from backend.app.graph.signal_deliberation import pipeline as pl
    from backend.app.graph.signal_deliberation import pit_context_node as pit_mod

    calls = {"n": 0}

    def _counting_hydrate(candidate):
        calls["n"] += 1
        return {
            "symbol": str(candidate.get("symbol") or "SPY").upper(),
            "spot_price": 735.2,
            "call_wall": 742.0,
            "put_wall": 733.0,
            "gex_regime": "POSITIVE",
            "vix": 17.5,
            "c059_macro_gate_pass": True,
            "kill_chain_confluence": "TRIPLE",
        }

    monkeypatch.setattr(pit_mod, "_hydrate_pit_context", _counting_hydrate)
    monkeypatch.setattr(pl, "_hydrate_pit_context", _counting_hydrate, raising=False)
    # Patch the import site used inside gate_signals_through_brutal_graph
    import backend.app.graph.signal_deliberation.pit_context_node as real_pit

    monkeypatch.setattr(real_pit, "_hydrate_pit_context", _counting_hydrate)

    signals = []
    for i in range(5):
        signals.append(
            {
                "id": f"batch-spy-{i}",
                "symbol": "SPY",
                "action": "LONG",
                "confidence": 84.0,
                "entry_price": 735.00,
                "stop_price": 733.50,
                "target_price": 739.50,
                "source": "Oracle",
            }
        )
    # Also mix in a second symbol once to prove cache is per-symbol.
    signals.append(
        {
            "id": "batch-qqq-0",
            "symbol": "QQQ",
            "action": "LONG",
            "confidence": 84.0,
            "entry_price": 500.00,
            "stop_price": 498.00,
            "target_price": 506.00,
            "source": "Oracle",
        }
    )

    survivors, counts = pl.gate_signals_through_brutal_graph(signals, pit_context=None, drop_killed=False)
    assert counts["gated"] == 6
    # SPY hydrated once + QQQ hydrated once == 2 (not 6).
    assert calls["n"] == 2
    assert len(survivors) == 6


# ── 18. Non-Oracle missing brackets still FATAL_GEOMETRY ─────────────────────

def test_non_oracle_missing_levels_still_fatal_geometry():
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    signal = {
        "id": "signalbrain-no-levels",
        "symbol": "SPY",
        "action": "LONG",
        "confidence": 90.0,
        "source": "SignalBrain",
        # entry/stop/target intentionally omitted
    }
    out = deliberate_signal_before_fire(
        signal,
        pit_context={
            "spot_price": 731.0,
            "put_wall": 730.0,
            "call_wall": 736.0,
            "vix": 18.0,
        },
    )
    gd = out["graph_deliberation"]
    assert gd["final_verdict"] == "KILLED_BY_GRAPH"
    assert "FATAL_GEOMETRY_INVALID_LEVELS" in gd["kill_reasons"]


# ── 20. allow_llm=True unwraps dict return from complete_chat cleanly ────────

def test_allow_llm_prosecutor_unwraps_complete_chat_dict(monkeypatch):
    from backend.app.graph import llm_client
    from backend.app.graph.llm_client import complete as complete_mod
    from backend.app.graph.llm_client import provider as provider_mod
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

    monkeypatch.setattr(provider_mod, "provider_configured", lambda _p=None: True)
    monkeypatch.setattr(
        complete_mod,
        "complete_chat",
        lambda *_a, **_k: {
            "content": "FATAL CONTRADICTION: shorting SPY +$5.74 above $734 Call Wall in positive GEX squeeze.",
            "provider": "openrouter",
            "model": "test-free-model",
            "error": None,
        },
    )
    _ = llm_client  # ensure package loaded
    out = deliberate_signal_before_fire(
        {
            "id": "SYNTHESIS_SPY_2026-12-01",
            "symbol": "SPY",
            "action": "SHORT",
            "confidence": 59.9,
            "entry_price": 738.95,
            "stop_price": 739.55,
            "target_price": 737.45,
            "source": "SignalBrain",
            "is_master": True,
        },
        pit_context={
            "spot_price": 739.74,
            "call_wall": 734.0,
            "put_wall": 730.0,
            "gex_regime": "POSITIVE",
            "vix": 19.26,
        },
        allow_llm=True,
    )
    gd = out["graph_deliberation"]
    assert gd["final_verdict"] == "KILLED_BY_GRAPH"
    assert gd["red_team_attack"]["llm_used"] is True
    assert "FATAL CONTRADICTION" in (gd["red_team_attack"]["llm_note"] or "")


def test_level_watcher_2026_12_04_real_bracket_deliberation_fire():
    """Real 2026-12-04 alert_1585 LEVEL_WATCHER_SIGNAL must parse directional SHORT + exact 2.0:1 bracket and survive brutal graph."""
    from backend.app.graph.signal_deliberation import deliberate_signal_before_fire
    from backend.app.signals.classifier import classify_alert

    desc = (
        "**SPY** approaching **$730.22** BATTLEGROUND level\n\n"
        "**Pattern Match:** touch_1 (97.9%), morning (71.0%), vol_2m_plus (92.5%)\n"
        "**Bounce Probability:** 87.1%\n"
        "**Touch Count:** 1 | **Time:** MORNING\n\n"
        "**Entry:** $729.72\n"
        "**Stop:** $733.22\n"
        "**Target:** $722.72\n"
        "**R:R:** 2.0:1\n\n"
        "Gate: ✅ PASS: SHORT SPY (3 gates passed | 1.0x size)\n"
        "Sizing: 1.0x"
    )
    action, conf = classify_alert("LEVEL_WATCHER_SIGNAL", desc)
    assert action == "SHORT"
    assert conf == 87

    out = deliberate_signal_before_fire(
        {
            "id": "alert_1585",
            "symbol": "SPY",
            "type": "LEVEL_WATCHER_SIGNAL",
            "action": action,
            "confidence": 77,
            "confidence_raw": conf,
            "entry_price": 729.72,
            "stop_price": 733.22,
            "target_price": 722.72,
            "source": "AlertDB:level_watcher",
            "dp_edge_evidence_tier": "UNPROVEN_BOUNCE_ARTIFACT",
            "is_master": True,
        },
        pit_context={
            "spot_price": 727.71,
            "call_wall": 735.0,
            "put_wall": 720.0,
            "gex_regime": "NEGATIVE",
            "vix": 20.81,
            "c059_macro_gate_pass": True,
            "kill_chain_confluence": "DOUBLE",
        },
        allow_llm=False,
    )
    gd = out["graph_deliberation"]
    assert gd["final_verdict"] == "FIRE_SIGNAL"
    assert gd["final_action"] == "SHORT"
    assert gd["master_eligible"] is True
    assert gd["quant_ev_gate"]["rr_ratio"] == 2.0
    assert gd["quant_ev_gate"]["net_ev_2x_bps"] > 20.0


