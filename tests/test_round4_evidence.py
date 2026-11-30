"""Required evidence-backed tests: missing evidence FAILS, nothing skips."""
from pathlib import Path
import os
import sys
import json
import subprocess
import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from round4_common import work_dir,load,sha,HYPOTHESES
from round4_evaluate import holm,hac_se

def test_required_evidence_exists():
    for name in ["freeze.json","primary_scores.json","independent_audit.json","oos_trade_ledger.csv","daily_equity.csv"]:
        assert (work_dir()/name).is_file(),name

def test_freeze_bounds_and_hash():
    r=work_dir();f=load(r/"freeze.json");a=load(r/"freeze_attestation.json")
    assert f["input_max_signal_day"]<"2023-01-01"
    assert f["max_observed_label_exit"]<"2023-01-01"
    assert sha(r/"freeze.json")==a["freeze_sha256"]
    assert f["input_sha256"]==sha(r/"discovery_only.csv")

def test_exact_family_and_multiplicity():
    scores=load(work_dir()/"primary_scores.json")
    assert len(scores)==3
    assert {x["hypothesis"] for x in scores}==set(HYPOTHESES)
    p=[x["p_primary"] for x in scores]
    assert np.allclose(holm(p),[x["p_holm"] for x in scores])
    assert all(np.isclose(x["p_bonf"],min(1.,3*x["p_primary"])) for x in scores)

def test_independent_cash_flow_replay():
    a=load(work_dir()/"independent_audit.json")
    assert a["implementation_pass"] and not any(a["checks"].values())
    assert a["max_daily_equity_replay_error_dollars"]<1e-6

def test_imports_have_no_filesystem_side_effects(tmp_path):
    scriptdir=Path(__file__).resolve().parents[1]/"scripts"
    code=f"""
import sys, os
sys.path.insert(0,{str(scriptdir)!r})
import numpy,pandas,scipy
from pathlib import Path
def forbidden(*a,**k): raise AssertionError('mkdir during import')
Path.mkdir=forbidden
for name in ['round4_common','round4_data','round4_freeze','round4_book','round4_evaluate','round4_audit','round4_report','round4_run']:
 __import__(name)
"""
    env=dict(os.environ,R4_WORK_DIR="Z:\\\\does-not-exist\\\\round4")
    p=subprocess.run([sys.executable,"-c",code],cwd=tmp_path,env=env,capture_output=True,text=True)
    assert p.returncode==0,p.stderr
    assert not list(tmp_path.iterdir())

def test_no_hardcoded_platform_roots():
    for p in (Path(__file__).resolve().parents[1]/"scripts").glob("round4_*.py"):
        s=p.read_text()
        assert 'Path("/mnt' not in s and 'Path("/workspace' not in s

def test_daily_portfolio_not_trade_annualization():
    d=pd.read_csv(work_dir()/"daily_equity.csv")
    scores=load(work_dir()/"portfolio_scores.json")
    for s in scores:
        t=d[(d.hypothesis==s["hypothesis"])&np.isclose(d.cost_bps,s["cost_multiple"]*8.2)&(d.cash_mode==s["cash_mode"])]
        r=t.daily_return.to_numpy()
        assert len(r)==980
        expected=r.mean()/r.std(ddof=1)*np.sqrt(252) if r.std(ddof=1)>0 else 0.
        assert np.isclose(expected,s["sharpe"])

def test_capital_and_position_limits():
    fills=pd.read_csv(work_dir()/"entry_fills.csv")
    assert fills.positions_after.max()<=3
    assert (fills.cash_after>=-1e-7).all()
    assert (fills.notional/fills.equity_before_entry<=.333+1e-10).all()

def test_primary_uses_executed_stress_zero_cash():
    t=pd.read_csv(work_dir()/"oos_trade_ledger.csv")
    for s in load(work_dir()/"primary_scores.json"):
        q=t[(t.hypothesis==s["hypothesis"])&(t.cash_mode=="ZERO")&np.isclose(t.cost_bps,8.2)]
        assert len(q)==s["n_trades"]
        assert q.entry_day.nunique()==s["n_distinct_days"]
        assert np.isclose(q.net_pct.mean(),s["exp_pct"])

def test_every_hypothesis_has_both_cost_and_cash_cases():
    s=load(work_dir()/"portfolio_scores.json")
    for h in HYPOTHESES:
        cases={(x["cash_mode"],x["cost_multiple"]) for x in s if x["hypothesis"]==h}
        assert cases=={("ZERO",1),("ZERO",2),("BIL",1),("BIL",2)}

def test_dividend_and_borrow_paths_use_actual_quotes():
    from round4_book import load_market,portfolio
    f,m,b=load_market()
    # Counterfactual short-side boundary test on real observations, not evidence
    # for a fourth hypothesis. LONG/BOTH frozen choice is NOT changed in scoring.
    rule={"family":"mean_reversion","horizon":1,"backwardation":False,"threshold_pct":.5,"legs":"BOTH"}
    _,trades,_=portfolio(f,m,b,rule,"BORROW_CODE_TEST",.00082,"ZERO",start="2023-01-01",end="2023-03-31")
    short=trades[trades.direction<0]
    assert len(short)>0
    days=(pd.to_datetime(short.exit_day)-pd.to_datetime(short.entry_day)).dt.days
    assert np.allclose(short.borrow_cash,short.notional*.005*days/365.25)

def test_prior_holdout_exposure_not_hidden():
    a=load(work_dir()/"independent_audit.json")
    assert a["no_2023_2026_threshold_tuning_within_this_run"] is True
    assert a["genuinely_untouched_2023_2026_holdout"] is False
    assert not any(x["verdict"]=="PROVEN" for x in load(work_dir()/"primary_scores.json"))
