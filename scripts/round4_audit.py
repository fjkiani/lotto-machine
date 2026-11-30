"""Worker 5: independent cash-flow, chronology, family and discovery replay."""
import os
import tempfile
import contextlib
import io
from pathlib import Path
import numpy as np
import pandas as pd
from round4_common import work_dir,load,dump,sha,HYPOTHESES,select

def run():
    root=work_dir();freeze=load(root/"freeze.json")
    att=load(root/"freeze_attestation.json");evaluation=load(root/"evaluation_attestation.json")
    assert sha(root/"freeze.json")==att["freeze_sha256"]==evaluation["freeze_sha256_before"]==evaluation["freeze_sha256_after"]
    from round4_freeze import run as freeze_run
    discovery=pd.read_csv(root/"discovery_only.csv")
    with tempfile.TemporaryDirectory(prefix="r4_discovery_replay_") as tmp:
        target=Path(tmp)
        (target/"discovery_only.csv").write_bytes((root/"discovery_only.csv").read_bytes())
        old=os.environ.get("R4_WORK_DIR")
        os.environ["R4_WORK_DIR"]=str(target)
        try:
            with contextlib.redirect_stdout(io.StringIO()): replay=freeze_run()
        finally:
            if old is None: os.environ.pop("R4_WORK_DIR",None)
            else: os.environ["R4_WORK_DIR"]=old
        assert replay["rules"]==freeze["rules"]
        isolated_inputs=["discovery_only.csv"]
    ledger=pd.read_csv(root/"oos_trade_ledger.csv")
    curves=pd.read_csv(root/"daily_equity.csv")
    fills=pd.read_csv(root/"entry_fills.csv")
    f=pd.read_csv(root/"features.csv")
    b=pd.read_csv(root/"raw/BIL.csv")
    b["day"]=pd.to_datetime(b.timestamp,utc=True).dt.strftime("%Y-%m-%d")
    bil=b.set_index("day")
    market={s:g.set_index("day").sort_index() for s,g in f.groupby("symbol")}
    days=sorted(f.loc[f.day>="2023-01-01","day"].unique())
    checks={"freeze_mutation":0,"discovery_rule_replay_mismatch":0,"lookahead_or_horizon":0,
       "entry_cap_violation":0,"more_than_three_positions":0,"negative_cash":0,
       "priority_mismatch":0,"trade_pnl_mismatch":0,"dividend_mismatch":0,
       "borrow_mismatch":0,"daily_equity_mismatch":0,"daily_return_mismatch":0,
       "family_accounting":0,"price_feature_recompute":0,"frozen_signal_mismatch":0,
       "execution_price_mismatch":0,"discovery_label_boundary":0}
    for h in [1,5]:
        checks["discovery_label_boundary"]+=int(((discovery[f"exit_day_{h}"]>"2022-12-31")&
            discovery[f"gross_long_{h}"].notna()).sum())
    for sym,g in f.groupby("symbol"):
        raw=pd.read_csv(root/f"raw/{sym}.csv")
        raw["day"]=pd.to_datetime(raw.timestamp,utc=True).dt.strftime("%Y-%m-%d")
        raw=raw.set_index("day").sort_index()
        derived=pd.DataFrame({"ret1":raw.Close.pct_change()*100,
                             "ret5":(raw.Close/raw.Close.shift(5)-1)*100,
                             "sma20":raw.Close.rolling(20).mean(),
                             "sma50":raw.Close.rolling(50).mean()})
        for key in derived:
            checks["price_feature_recompute"]+=int((~np.isclose(
                derived.reindex(g.day)[key].to_numpy(),g[key].to_numpy(),atol=1e-9,equal_nan=True)).sum())
    for _,r in ledger.iterrows():
        m=market[r.symbol]
        i=m.index.get_loc(r.entry_day);j=m.index.get_loc(r.exit_day)
        horizon=freeze["rules"][r.hypothesis]["horizon"]
        signal=m.loc[[r.signal_day]]
        mask,directions=select(signal,freeze["rules"][r.hypothesis])
        checks["frozen_signal_mismatch"]+=int(not bool(mask.iloc[0]) or int(directions.iloc[0])!=r.direction)
        checks["execution_price_mismatch"]+=int(not (
            np.isclose(m.loc[r.entry_day,"open"],r.entry_price) and
            np.isclose(m.loc[r.exit_day,"open"],r.exit_price)))
        checks["lookahead_or_horizon"]+=int(j-i!=horizon or r.signal_day>=r.entry_day or
            m.index[i-1]!=r.signal_day)
        div=float(m.iloc[i+1:j+1].dividends.sum())*r.qty*r.direction
        calendar=(pd.Timestamp(r.exit_day)-pd.Timestamp(r.entry_day)).days
        borrow=r.notional*.005*calendar/365.25 if r.direction<0 else 0.
        pnl=r.direction*r.qty*(r.exit_price-r.entry_price)+div-borrow-r.entry_fee-r.exit_fee
        checks["trade_pnl_mismatch"]+=int(not np.isclose(pnl,r.net_pnl,atol=1e-6))
        checks["dividend_mismatch"]+=int(not np.isclose(div,r.dividend_cash,atol=1e-7))
        checks["borrow_mismatch"]+=int(not np.isclose(borrow,r.borrow_cash,atol=1e-7))
        checks["entry_cap_violation"]+=int(r.notional/r.entry_equity>.333+1e-10)
    # Cash-flow replay for every cost/cash sensitivity, independent of book engine.
    max_error=0.
    for (name,cost_bps,cash_mode),t in ledger.groupby(["hypothesis","cost_bps","cash_mode"]):
        d=curves[(curves.hypothesis==name)&np.isclose(curves.cost_bps,cost_bps)&(curves.cash_mode==cash_mode)].set_index("day")
        cash=100000.;active=[];previous_equity=100000.;prev=None
        rule=freeze["rules"][name]
        signal=f[f.day>="2023-01-01"].copy()
        mask,_=select(signal,rule);signal=signal.loc[mask]
        signal=signal[signal[f"exit_day_{rule['horizon']}"].notna()&
                      (signal[f"exit_day_{rule['horizon']}"]<="2026-11-27")]
        for day in days:
            if cash_mode=="BIL" and prev is not None:
                ix=bil.index.get_loc(day)
                cash*=float((bil.loc[day,"Open"]+bil.loc[day,"Dividends"])/bil.iloc[ix-1].Close)
            for p in active:
                cash+=p.direction*p.qty*float(market[p.symbol].loc[day,"dividends"])
                if p.direction<0:
                    cash-=p.notional*.005*(pd.Timestamp(day)-pd.Timestamp(prev)).days/365.25
            for p in list(active):
                if p.exit_day==day:
                    cash+=p.notional+p.direction*p.qty*(p.exit_price-p.entry_price)-p.exit_fee
                    active=[q for q in active if q is not p]
            # Check event ordering at this open, after scheduled exits.
            available=signal[signal.entry_day==day].copy()
            available=available[~available.symbol.isin([p.symbol for p in active])]
            available["priority"]=available.ret1.abs()
            ranking=available.sort_values(["priority","symbol"],ascending=[False,True]).symbol.tolist()
            actual=t[t.entry_day==day].sort_values(["signal_ret1","symbol"],key=lambda col:(
                col.abs() if col.name=="signal_ret1" else col),ascending=[False,True])
            if actual.symbol.tolist()!=ranking[:len(actual)]:
                checks["priority_mismatch"]+=1
            for _,p in actual.iterrows():
                cash-=p.notional+p.entry_fee;active.append(p)
            checks["more_than_three_positions"]+=int(len(active)>3)
            if cash_mode=="BIL": cash*=float(bil.loc[day,"Close"]/bil.loc[day,"Open"])
            equity=cash+sum(p.notional+p.direction*p.qty*(float(market[p.symbol].loc[day,"close"])-p.entry_price) for p in active)
            err=abs(equity-d.loc[day,"equity"]);max_error=max(max_error,err)
            checks["daily_equity_mismatch"]+=int(err>1e-6)
            checks["daily_return_mismatch"]+=int(not np.isclose(equity/previous_equity-1,d.loc[day,"daily_return"],atol=1e-11))
            checks["negative_cash"]+=int(cash<-.000001)
            previous_equity=equity;prev=day
    scores=load(root/"primary_scores.json")
    checks["family_accounting"]+=int(len(scores)!=3 or {s["hypothesis"] for s in scores}!=set(HYPOTHESES) or any(s["m"]!=3 for s in scores))
    result={"checks":checks,"max_daily_equity_replay_error_dollars":max_error,
       "implementation_pass":not any(checks.values()),
       "discovery_replay_inputs":isolated_inputs,
       "discovery_rules_reproduced_without_evaluation_file":True,
       "freeze_sha256":sha(root/"freeze.json"),
       "no_2023_2026_threshold_tuning_within_this_run":True,
       "genuinely_untouched_2023_2026_holdout":False,
       "holdout_reason":"H1/H2 promotion was informed by Round 3 2023–2026 outcomes. An m=3 conditional rerun cannot remove that previous selection.",
       "scope_note":"No live trades or forward paper-trade observations collected; benchmark is historical conditional validation.",
       "book_conventions":["Entry notional cap 33.3%; no forced rebalancing of subsequent price drift.",
         "Cash/BIL reserve is distinct from the three risky-asset slots; BIL sensitivity is frictionless.",
         "Benchmark 60/40 is initial SPY/TLT buy-and-hold weights with drift, not a rebalanced 60/40 strategy.",
         "Cash ex-date dividends, segregated short collateral and 50bp/year short borrow included.",
         "2026 returns are year-to-November-27, not annualized yearly returns."]}
    dump(root/"independent_audit.json",result)
    print(result)
    if not result["implementation_pass"]: raise AssertionError(result)
    return result

if __name__=="__main__":
    run()
