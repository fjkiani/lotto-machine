"""Evidence-backed Round 6 tests; missing artifacts fail, no skips."""
from pathlib import Path
import os,sys,subprocess
import numpy as np
import pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from round6_common import work_dir,load,sha,verify_freeze,HYPOTHESES,CONTRACT
from round6_statistics import holm

def test_required_evidence_exists():
    for name in ["freeze_round6.json","freeze_round6.sha256","freeze_integrity_audit.json",
        "primary_scores.json","independent_audit.json","entry_cohort_returns.csv","primary_daily_equity.csv",
        "controls_daily_equity.csv","feature_audit_discovery.json","feature_audit_evaluation.json"]:
        assert (work_dir()/name).is_file(),name

def test_discovery_physical_scope_and_grid():
    f,h=verify_freeze()
    assert f["input_max_day"]<"2017-01-01" and len(f["grid"])==90
    assert f["holdout_files_present_at_freeze"] is False
    a=load(work_dir()/"freeze_integrity_audit.json")
    assert a["no_holdout_files_before_verification"] and a["selected_discovery_replay_pass"]
    assert all(x["max_possible_exit_day"]<"2017-01-01" for x in a["selected"])
    assert f["discovery_features_sha256"]==sha(work_dir()/"features_discovery.csv")

def test_download_starts_only_after_seal_and_audit():
    root=work_dir();f,h=verify_freeze()
    a=load(root/"download_evaluation.json");v=load(root/"freeze_integrity_audit.json")
    assert a["freeze_sha256_required_before_download"]==h
    assert pd.Timestamp(a["started_at_utc"])>pd.Timestamp(f["frozen_at_utc"])
    assert pd.Timestamp(a["started_at_utc"])>pd.Timestamp(v["verified_at_utc"])
    assert all(x["last"]<"2017-01-01" for x in load(root/"download_discovery.json")["series"])
    assert all(x["first"]>="2017-01-01" for x in a["series"])

def test_discovery_code_unchanged_since_freeze():
    f,h=verify_freeze();scripts=Path(__file__).resolve().parents[1]/"scripts"
    for name,digest in f["discovery_source_sha256"].items(): assert sha(scripts/name)==digest,name

def test_exact_confirmatory_m3():
    s=load(work_dir()/"primary_scores.json");g=[x for x in s if x["confirmatory"]]
    assert len(g)==3 and {x["hypothesis"] for x in g}==set(HYPOTHESES)
    assert all(x["universe"]=="ALL_16" and x["m_confirmatory"]==3 for x in g)
    assert np.allclose(holm([x["p_primary"] for x in g]),[x["p_holm"] for x in g])
    assert all(np.isclose(x["p_bonf"],min(1,3*x["p_primary"])) for x in g)

def test_diagnostic_baskets_do_not_award_proof():
    s=load(work_dir()/"primary_scores.json")
    assert len(s)==9
    assert all(x["verdict"]=="DIAGNOSTIC_ONLY" and "p_holm" not in x for x in s if not x["confirmatory"])
    assert np.allclose(holm([x["p_primary"] for x in s]),[x["p_holm_global9"] for x in s])

def test_primary_cohort_identity_and_common_equity():
    root=work_dir();t=pd.read_csv(root/"primary_trade_ledger.csv");c=pd.read_csv(root/"entry_cohort_returns.csv")
    for keys,g in t[t.cash_mode=="ZERO"].groupby(["universe","hypothesis","cost_multiple"]):
        universe,hyp,multiple=keys;byday=g.groupby("entry_day")
        assert (byday.entry_day_equity.max()-byday.entry_day_equity.min()).max()<1e-7
        capital=byday.net_pnl.sum()/byday.entry_day_equity.first()*100
        weighted=g.assign(v=g.notional/g.entry_day_equity*g.net_pct).groupby("entry_day").v.sum()
        q=c[(c.universe==universe)&(c.hypothesis==hyp)&(c.cost_multiple==multiple)].set_index("entry_day")
        assert np.allclose(capital,weighted,atol=1e-11,rtol=0)
        assert np.allclose(capital,q.reindex(capital.index).capital_return_pct,atol=1e-11,rtol=0)

def test_secondary_expectancy_remains_separate():
    t=pd.read_csv(work_dir()/"primary_trade_ledger.csv")
    for s in load(work_dir()/"primary_scores.json"):
        q=t[(t.universe==s["universe"])&(t.hypothesis==s["hypothesis"])&(t.cash_mode=="ZERO")&(t.cost_multiple==1)]
        assert np.isclose(q.net_pct.mean(),s["equal_trade_exp_pct"])
        assert np.isclose(q.groupby("entry_day").net_pct.mean().mean(),s["equal_day_mean_pct"])
        assert s["p_primary"]==max(s["p_hac"],s["p_wild"])

def test_inverse_vix_weights_and_capital_limits():
    for part in ["primary","controls"]:
        t=pd.read_csv(work_dir()/f"{part}_trade_ledger.csv")
        flat=t.hypothesis.isin(["R5_UNGUARDED","GATES_ONLY"])
        weights=np.where(flat,.333,.3333*np.minimum(1,22/t.signal_vix))
        assert np.allclose(weights,t.target_weight,atol=1e-12)
        assert (t.notional/t.sizing_equity<=t.target_weight+1e-10).all()
        fills=pd.read_csv(work_dir()/f"{part}_entry_fills.csv")
        assert fills.positions_after.max()<=3 and fills.cash_unreserved_after.min()>-1e-6
        assert t.direction.eq(1).all() and t.borrow_cash.eq(0).all()

def test_entry_phase_and_no_same_close_selection():
    t=pd.read_csv(work_dir()/"primary_trade_ledger.csv")
    assert (t.signal_day<t.entry_day).all()
    assert t.order_commit_day.eq(t.entry_day).all() and t.order_commit_phase.eq("open").all()
    intra=t[t.variant=="intraday"]
    assert intra.entry_phase.eq("open").all() and intra.exit_phase.eq("close").all()
    assert intra.entry_day.eq(intra.exit_day).all()
    for variant in ["24h","first_up"]:
        q=t[t.variant==variant]
        assert q.entry_phase.eq("open").all() and q.exit_phase.eq("open").all()
        assert (q.exit_day<=q.maximum_exit_day).all()

def test_overnight_reserved_cash_path_independently_checked():
    a=load(work_dir()/"independent_audit.json")
    assert a["additional_overnight_discovery_validation"]
    assert a["checks"]["close_precommit"]==0

def test_raw_features_and_regime_coverage():
    for stage in ["discovery","evaluation"]:
        a=load(work_dir()/f"feature_audit_{stage}.json")
        assert a["all_pass"] and not a["mismatches"] and a["raw_hashes_pass"]
        c=load(work_dir()/f"coverage_{stage}.json")
        assert c["missing_credit_rate_rows"]==c["missing_vix_term_rows"]==0

def test_all_76_books_reconcile_below_one_cent():
    a=load(work_dir()/"independent_audit.json")
    assert a["implementation_pass"] and not any(a["checks"].values())
    assert a["books_reconciled"]==76 and a["max_daily_equity_error_dollars"]<.01

def test_daily_sharpe_uses_all_real_sessions():
    for part in ["primary","controls"]:
        d=pd.read_csv(work_dir()/f"{part}_daily_equity.csv")
        for s in load(work_dir()/f"{part}_portfolio_scores.json"):
            q=d[(d.universe==s["universe"])&(d.hypothesis==s["hypothesis"])&
                (d.cash_mode==s["cash_mode"])&(d.cost_multiple==s["cost_multiple"])]
            r=q.daily_return.to_numpy()
            assert len(q)==s["daily_observations"]==2490 and q.day.is_unique
            assert np.isclose(r.mean()/r.std(ddof=1)*np.sqrt(252),s["sharpe"])

def test_both_cash_and_cost_cases_present():
    for part,names in [("primary",HYPOTHESES),("controls",["R5_UNGUARDED","VOL_ONLY","GATES_ONLY"])]:
        metrics=load(work_dir()/f"{part}_portfolio_scores.json")
        for universe in ["OLD_8","NEW_8","ALL_16"]:
            for name in names:
                assert {(x["cash_mode"],x["cost_multiple"]) for x in metrics if
                    x["universe"]==universe and x["hypothesis"]==name}=={("ZERO",1),("ZERO",2),("BIL",1),("BIL",2)}

def test_verdict_cannot_ignore_preregistered_gates():
    for s in load(work_dir()/"primary_scores.json"):
        if not s["confirmatory"]: continue
        positive=all(s[k] is not None and s[k]>0 for k in ["capital_mean_pct","equal_trade_exp_pct",
            "double_stress_capital_mean_pct","double_stress_equal_trade_exp_pct","capital_jk_min_pct","equal_trade_jk_min_pct"])
        passed=s["p_holm"]<.05 and s["n_entry_days"]>=50 and positive
        assert bool(passed)==s["passes_requested_numeric_gates"]==(s["verdict"]=="PROVEN")

def test_decomposition_compounding_identity():
    for stage in ["discovery","evaluation"]:
        q=pd.read_csv(work_dir()/f"decomposition_{stage}.csv")
        expected=q.intraday_gross_pct+q.overnight_gross_pct+q.intraday_gross_pct*q.overnight_gross_pct/100
        assert np.allclose(expected,q.open_open_gross_pct,atol=1e-10,rtol=0)

def test_prior_exposure_and_partial_2026_not_hidden():
    f,h=verify_freeze()
    assert f["contract"]["prior_exposure"]==CONTRACT["prior_exposure"]
    assert all(not x["independently_untouched_holdout"] for x in load(work_dir()/"primary_scores.json"))
    assert CONTRACT["evaluation_end"]=="2026-11-27"

def test_portable_imports_do_not_create_directories(tmp_path):
    scripts=Path(__file__).resolve().parents[1]/"scripts"
    code=f"""
import os,sys
sys.path.insert(0,{str(scripts)!r})
import numpy,pandas,scipy
from pathlib import Path
def forbidden(*a,**k): raise AssertionError('mkdir during import')
Path.mkdir=forbidden
os.mkdir=forbidden
for name in ['round6_common','round6_data','round6_book','round6_statistics','round6_freeze','round6_evaluate','round6_audit','round6_report','round6_run']:
 __import__(name)
"""
    p=subprocess.run([sys.executable,"-c",code],cwd=tmp_path,capture_output=True,text=True,
        env=dict(os.environ,R6_WORK_DIR=r"Z:\does-not-exist\round6"))
    assert p.returncode==0,p.stderr
    assert not list(tmp_path.iterdir())

def test_no_hardcoded_platform_work_roots():
    for p in (Path(__file__).resolve().parents[1]/"scripts").glob("round6_*.py"):
        s=p.read_text()
        assert 'Path("/mnt' not in s and 'Path("/workspace' not in s
