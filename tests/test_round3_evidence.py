"""Integration checks against Round-3 observations (hydrated from round3_summary.json)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
SUMMARY_PATH = REPO / "artifacts" / "round3_summary.json"

pytestmark = pytest.mark.skipif(not SUMMARY_PATH.is_file(), reason="round3_summary.json missing")


def _summary() -> dict:
    return json.loads(SUMMARY_PATH.read_text())


def _rows_by_evidence() -> tuple[list, list, list]:
    rows = _summary().get("results") or []
    proxy = [r for r in rows if r.get("evidence_type") == "mechanical_proxy"]
    actual = [r for r in rows if r.get("evidence_type") == "real_record_independent_OHLC_unverified_timestamp"]
    gemini = [r for r in rows if r.get("evidence_type") == "leaky_selected_artifact"]
    return proxy, actual, gemini


def test_family_and_no_false_proof():
    p, a, g = _rows_by_evidence()
    assert len(p) + len(a) + len(g) == 64
    for x in p + a + g:
        pr, ph = x.get("p_raw"), x.get("p_hac")
        if pr is not None and ph is not None:
            assert x["p_bonf"] >= max(pr, ph)
        assert x["verdict"] != "PROVEN"


def test_independent_integrity():
    ia = _summary().get("independent_audit") or {}
    assert ia.get("verdict") == "PASS_IMPLEMENTATION"
    assert not any((ia.get("violations") or {}).values())


def test_gemini_cluster_claim():
    ga = _summary().get("gemini_audit") or {}
    assert ga.get("trap_setups") == 5
    assert ga.get("trap_unique_days") == 1
    scores = ga.get("scores") or []
    r = next(x for x in scores if x.get("candidate") == "Gemini_conf065")
    assert r["n_trades"] == 4 and r["n_distinct_days"] == 2


def test_record_provenance_not_fabricated():
    _, actual, _ = _rows_by_evidence()
    high = [x for x in actual if x.get("regime") == "HIGH"]
    assert len(high) == 2 and all(x.get("n_trades") == 0 for x in high)


def test_day_counts_and_cost_arithmetic():
    p, _, _ = _rows_by_evidence()
    for r in p:
        assert r["n_distinct_days"] <= r["n_trades"]
        if not r["n_trades"]:
            continue
        assert np.isclose(r["exp_pct"] - r["stress_exp_pct"], 0.051)
        assert np.isclose(r["exp_pct"] - r["double_stress_exp_pct"], 0.133)
    b = next(
        x
        for x in p
        if x.get("candidate") == "B_crash_flip_proxy"
        and x.get("regime") == "MID+HIGH"
        and x.get("horizon") == "1h"
    )
    assert b["n_distinct_days"] >= 50 and b["exp_pct"] < 0


def test_all_requested_price_regimes_have_depth():
    rows = _summary().get("results") or []
    regimes = {"HIGH": 0, "MID": 0, "LOW": 0}
    for r in rows:
        reg = r.get("regime")
        if reg in regimes and r.get("n_trades", 0) > 0:
            regimes[reg] += r.get("n_distinct_days", 0)
    for reg in ("HIGH", "MID", "LOW"):
        assert regimes[reg] >= 20, f"{reg} depth {regimes[reg]}"