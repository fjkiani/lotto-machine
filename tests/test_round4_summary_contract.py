"""Unified Round 3/4/5 + Gemini overlay artifact contracts (fast, no skips)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.app.signals import high_vix_regime_engine as hve

REPO = Path(__file__).resolve().parents[1]
ROUND3_PATH = REPO / "artifacts" / "round3_summary.json"
ROUND4_PATH = REPO / "artifacts" / "round4_summary.json"
ROUND5_PATH = REPO / "artifacts" / "round5_summary.json"
GEMINI_PATH = REPO / "artifacts" / "gemini_clean_overlay_round4.json"

H2_KILL_STRESS_EXP_PCT = -0.2586


def _load(path: Path) -> dict:
    assert path.is_file(), f"missing artifact: {path.name}"
    return json.loads(path.read_text(encoding="utf-8"))


def test_round4_summary_file_exists_and_schema():
    data = _load(ROUND4_PATH)
    assert data.get("schema") == "round4_complete/v1"
    primary = data.get("primary_scores") or []
    assert len(primary) == 3
    assert {r["hypothesis"] for r in primary} == {
        "H1_Capitulation_Long_1d",
        "H2_Capitulation_Long_5d",
        "H3_HighVIX_MeanRev_1d",
    }


def test_round4_primary_h1_h3_numeric_contract():
    data = _load(ROUND4_PATH)
    by_hyp = {r["hypothesis"]: r for r in data["primary_scores"]}
    h1 = by_hyp["H1_Capitulation_Long_1d"]
    h3 = by_hyp["H3_HighVIX_MeanRev_1d"]
    assert h1["exp_pct"] == pytest.approx(0.7635489547139956, rel=1e-4)
    assert h1["p_holm"] == pytest.approx(0.1737353976573693, rel=1e-4)
    assert h3["exp_pct"] == pytest.approx(0.7947387618679754, rel=1e-4)
    assert h3["p_holm"] == pytest.approx(0.07134832524984348, rel=1e-4)


def test_round4_zero_proven_and_round3_no_proven_edge():
    r4 = _load(ROUND4_PATH)
    assert all(r.get("verdict") == "UNPROVEN" for r in r4["primary_scores"])
    r3 = _load(ROUND3_PATH)
    assert r3.get("verdict") == "NO_PROVEN_EDGE"
    rows = r3.get("results") or []
    assert rows, "round3 results empty"
    for row in rows:
        if "verdict" in row:
            assert row["verdict"] != "PROVEN"


def test_h2_short_rip_veto_matches_round4_kill_receipt():
    """H2 fade kill — veto card cites frozen Round-4 OOS 1×STRESS expectancy."""
    features = {
        "regime": "HIGH",
        "vix": 24.0,
        "ret1": 0.02,
        "sma20": 100,
        "sma50": 99,
    }
    veto = hve.h2_short_rip_veto(features, "SHORT")
    assert veto is not None
    assert veto["veto_type"] == "H2_SHORT_RIP_KILLED_ROUND4"
    assert str(H2_KILL_STRESS_EXP_PCT) in veto["reason"]
    assert "1xSTRESS" in veto["reason"] or "1×STRESS" in veto["reason"]
    assert hve.ROUND4_H2_HYPOTHESIS in veto["reason"]


def test_round5_and_gemini_unified_no_proven():
    r5 = _load(ROUND5_PATH)
    assert r5.get("schema") == "round5_complete/v1"
    assert all(r.get("verdict") == "UNPROVEN" for r in r5.get("primary_scores") or [])

    gemini = _load(GEMINI_PATH)
    assert gemini.get("schema") == "gemini_clean_overlay_round4_v1"
    assert gemini.get("leaked_prompts") == 0
    tier_calls = sum(
        int((gemini.get(key) or {}).get("n_prompts") or 0)
        for key in ("tier1_decision", "tier2_flash", "tier3_hydrogen_B_only")
    )
    assert tier_calls == 536

    audit = hve.build_gemini_overlay_audit()
    assert audit.get("n_total_live_calls") == 536
    assert audit.get("gating_policy") == hve.GEMINI_GATING_POLICY
    assert audit.get("overall_verdict") == gemini.get("overall_verdict")

    holdout = hve.build_round5_holdout_audit()
    assert holdout.get("overall_verdict") == hve.ROUND5_OVERALL_VERDICT
    assert all(r.get("verdict") == "UNPROVEN" for r in holdout.get("primary_scores") or [])


def test_regime_portfolio_payload_wires_all_rounds():
    payload = hve.load_regime_portfolio_payload()
    assert payload.get("schema") == "round4_complete/v1"
    assert payload.get("gemini_overlay_audit", {}).get("n_total_live_calls") == 536
    assert payload.get("round5_holdout_audit", {}).get("overall_verdict") == hve.ROUND5_OVERALL_VERDICT
    h3 = next(p for p in payload["primary_scores"] if p["hypothesis"] == "H3_HighVIX_MeanRev_1d")
    assert h3["p_holm"] == pytest.approx(0.07134832524984348, rel=1e-4)