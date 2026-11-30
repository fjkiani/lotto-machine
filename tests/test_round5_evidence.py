"""Round 5 evidence-backed tests: absent evidence fails, no skipped cases."""
from pathlib import Path
import sys
import os
import subprocess
import numpy as np
import pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from round5_common import work_dir,load,sha,RULES,STRATA,UNIFIED
from round5_statistics import holm

def test_required_evidence_exists():
    for name in ["lock.json","lock_attestation.json","primary_scores.json","feature_audit.json",
                 "independent_audit.json","primary_daily_equity.csv","unified_daily_equity.csv"]:
        assert (work_dir()/name).is_file(),name

def test_rules_exactly_round4_no_h2():
    assert RULES=={
        "H1_Capitulation_Long_1d":{"family":"capitulation","horizon":1,"backwardation":True},
        "H3_HighVIX_MeanRev_1d":{"family":"mean_reversion","horizon":1,"backwardation":False,"threshold_pct":1.5,"legs":"LONG"}}
    assert load(work_dir()/"lock.json")["rules"]==RULES

def test_lock_immutable_and_precedes_evaluation():
    root=work_dir();h=sha(root/"lock.json")
    assert h==load(root/"lock_attestation.json")["sha256"]
    for part in ["primary","unified"]:
        a=load(root/f"{part}_attestation.json")
        assert a["lock_sha256_before"]==a["lock_sha256_after"]==h
        assert pd.Timestamp(load(root/"lock.json")["sealed_at_utc"])<pd.Timestamp(a["finished_at_utc"])

def test_exact_m2_per_holdout():
    scores=load(work_dir()/"primary_scores.json")
    assert len(scores)==6
    for context in STRATA:
        g=[s for s in scores if s["context"]==context]
        assert len(g)==2 and {s["hypothesis"] for s in g}==set(RULES)
        assert np.allclose(holm([s["p_primary"] for s in g]),[s["p_holm"] for s in g])
        assert all(s["m"]==2 and np.isclose(s["p_bonf"],min(1,2*s["p_primary"])) for s in g)

def test_global_six_selection_guard():
    s=load(work_dir()/"primary_scores.json")
    assert np.allclose(holm([q["p_primary"] for q in s]),[q["p_holm_global6"] for q in s])
    assert all(q["p_primary"]==max(q["p_hac"],q["p_wild"]) for q in s)

def test_requested_gates_no_automatic_proof():
    for s in load(work_dir()/"primary_scores.json"):
        gate=(s["n_distinct_days"]>=50 and s["p_holm"]<.05 and s["exp_pct"]>0 and
              s["double_stress_exp_pct"]>0 and s["stress_day_jk_min_pct"]>0)
        assert bool(gate)==s["passes_requested_gates"]
        assert (s["verdict"]=="PROVEN")==bool(gate)

def test_no_import_side_effects(tmp_path):
    scripts=Path(__file__).resolve().parents[1]/"scripts"
    code=f"""
import sys,os
sys.path.insert(0,{str(scripts)!r})
import pandas,numpy,scipy
from pathlib import Path
def forbidden(*a,**k): raise AssertionError('directory created during import')
Path.mkdir=forbidden
os.mkdir=forbidden
for name in ['round5_common','round5_data','round5_book','round5_statistics','round5_evaluate','round5_audit','round5_report','round5_run']:
 __import__(name)
"""
    p=subprocess.run([sys.executable,"-c",code],cwd=tmp_path,
        env=dict(os.environ,R5_WORK_DIR=r"Z:\nonexistent\round5"),capture_output=True,text=True)
    assert p.returncode==0,p.stderr
    assert not list(tmp_path.iterdir())

def test_no_hardcoded_platform_paths_or_discovery_imports():
    for p in (Path(__file__).resolve().parents[1]/"scripts").glob("round5_*.py"):
        text=p.read_text()
        assert 'Path("/mnt' not in text and 'Path("/workspace' not in text
        for module in ["round4_freeze","round5_freeze"]:
            assert "import "+module not in text and "from "+module not in text

def test_independent_cent_reconciliation():
    a=load(work_dir()/"independent_audit.json")
    assert a["implementation_pass"] and not any(a["checks"].values())
    assert a["books_reconciled"]==56
    assert a["max_daily_equity_error_dollars"]<.005

def test_raw_feature_reconstruction_and_term_coverage():
    a=load(work_dir()/"feature_audit.json")
    assert not a["feature_reconstruction_mismatches"]
    assert a["all_raw_hashes_pass"] and a["test_missing_vix3m_rows"]==0
    assert a["BIL_complete_all_scored_dates"]

def test_portfolio_caps_and_long_only():
    for part in ["primary","unified"]:
        t=pd.read_csv(work_dir()/f"{part}_trade_ledger.csv")
        fills=pd.read_csv(work_dir()/f"{part}_entry_fills.csv")
        assert t.direction.eq(1).all() and t.borrow_cash.eq(0).all()
        assert fills.positions_after.max()<=3
        assert fills.cash_after.min()>=-1e-6
        assert (fills.notional/fills.entry_equity<=.333+1e-10).all()

def test_primary_inference_uses_actual_executed_zero_cash_trades():
    t=pd.read_csv(work_dir()/"primary_trade_ledger.csv")
    for s in load(work_dir()/"primary_scores.json"):
        q=t[(t.context==s["context"])&(t["mode"]==s["hypothesis"])&(t.cash_mode=="ZERO")&np.isclose(t.cost_bps,8.2)]
        assert len(q)==s["n_trades"] and q.entry_day.nunique()==s["n_distinct_days"]
        assert np.isclose(q.net_pct.mean(),s["exp_pct"])

def test_all_cash_cost_cases_exist():
    for part,contexts,modes in [("primary",STRATA,RULES),("unified",UNIFIED,["UNIFIED"])]:
        s=load(work_dir()/f"{part}_portfolio_scores.json")
        for context in contexts:
            for mode in modes:
                assert {(p["cash_mode"],p["cost_multiple"]) for p in s if
                    p["context"]==context and p["mode"]==mode}=={("ZERO",1),("ZERO",2),("BIL",1),("BIL",2)}

def test_true_daily_sharpe_and_calendar_windows():
    for part in ["primary","unified"]:
        d=pd.read_csv(work_dir()/f"{part}_daily_equity.csv")
        for s in load(work_dir()/f"{part}_portfolio_scores.json"):
            q=d[(d.context==s["context"])&(d["mode"]==s["mode"])&(d.cash_mode==s["cash_mode"])&
                np.isclose(d.cost_bps,8.2*s["cost_multiple"])]
            r=q.daily_return.to_numpy()
            assert len(r)==s["daily_observations"]
            assert np.isclose(r.mean()/r.std(ddof=1)*np.sqrt(252),s["sharpe"])
            assert q.day.is_unique

def test_unified_signals_do_not_double_count_symbols():
    t=pd.read_csv(work_dir()/"unified_trade_ledger.csv")
    assert not t.duplicated(["context","cash_mode","cost_bps","entry_day","symbol"]).any()
    assert set(t.signal_hypothesis)<=set(RULES)

def test_novelty_and_descriptive_history_are_distinguished():
    c=load(work_dir()/"lock.json")
    assert "not independent" in c["holdout_status"]["NEW_RECENT"]
    assert "Descriptive only" in c["holdout_status"]["ALL_FULL"]
    assert not c["discovery_or_tuning_permitted"]
