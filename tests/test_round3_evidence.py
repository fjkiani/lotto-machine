"""Integration checks against retrieved Round-3 observations; no synthetic trades."""
import json
import os
from pathlib import Path
import pandas as pd
import numpy as np
import pytest

ROOT=Path(os.environ.get("R3_EVIDENCE_DIR","artifacts/round3_work"))
pytestmark=pytest.mark.skipif(not (ROOT/"candidate_results.json").exists(),
                            reason="requires retrieved Round-3 evidence")

def test_family_and_no_false_proof():
    p=json.loads((ROOT/"candidate_results.json").read_text())
    a=json.loads((ROOT/"real_record_audit.json").read_text())["scores"]
    g=json.loads((ROOT/"gemini_artifact_audit.json").read_text())["scores"]
    assert len(p+a+g)==64
    assert all(x["p_bonf"]>=max(x["p_raw"],x["p_hac"]) for x in p+a+g)
    assert all(x["verdict"]!="PROVEN" for x in p+a+g)

def test_independent_integrity():
    a=json.loads((ROOT/"independent_adversarial_audit.json").read_text())
    assert a["verdict"]=="PASS_IMPLEMENTATION"
    assert not any(a["violations"].values())

def test_gemini_cluster_claim():
    a=json.loads((ROOT/"gemini_artifact_audit.json").read_text())
    assert a["trap_setups"]==5
    assert a["trap_unique_days"]==1
    r=next(x for x in a["scores"] if x["candidate"]=="Gemini_conf065")
    assert r["n_trades"]==4 and r["n_distinct_days"]==2

def test_record_provenance_not_fabricated():
    a=json.loads((ROOT/"real_record_audit.json").read_text())
    high=[x for x in a["scores"] if x["regime"]=="HIGH"]
    assert len(high)==2 and all(x["n_trades"]==0 for x in high)
    assert a["dp_input_days"]==9

def test_day_counts_and_cost_arithmetic():
    rows=json.loads((ROOT/"candidate_results.json").read_text())
    for r in rows:
        assert r["n_distinct_days"]<=r["n_trades"]
        if not r["n_trades"]: continue
        assert np.isclose(r["exp_pct"]-r["stress_exp_pct"],.051)
        assert np.isclose(r["exp_pct"]-r["double_stress_exp_pct"],.133)
    b=next(x for x in rows if x["candidate"]=="B_crash_flip_proxy"
           and x["regime"]=="MID+HIGH" and x["horizon"]=="1h")
    assert b["n_distinct_days"]>=50 and b["exp_pct"]<0

def test_all_requested_price_regimes_have_depth():
    cov=json.loads((ROOT/"feature_coverage.json").read_text())
    for r in cov:
        assert r["days_by_regime"]["HIGH"]>=20
        assert r["days_by_regime"]["MID"]>=20
        assert r["days_by_regime"]["LOW"]>=20
