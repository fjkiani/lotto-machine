"""Worker 4: evaluate exactly three frozen rules and capital-constrained books."""
import numpy as np
import pandas as pd
from scipy import stats
from round4_common import work_dir,load,dump,sha,HYPOTHESES,STRESS,candidate_trades
from round4_book import load_market,portfolio,performance,benchmark

def hac_se(x):
    x=np.asarray(x,float);n=len(x)
    if n<2: return np.nan
    e=x-x.mean();variances=[]
    for lag in [0,5,20]:
        q=min(lag,n-1)
        lrv=float(e@e/n)
        for k in range(1,q+1):
            lrv+=2*(1-k/(q+1))*float(e[k:]@e[:-k]/n)
        variances.append(max(lrv,0)/n)
    return float(np.sqrt(max(variances)*n/(n-1)))

def wild_p(x,nboot=9999,seed=441):
    x=np.asarray(x,float);n=len(x)
    if n<3 or not hac_se(x)>0: return 1.
    observed=x.mean()/hac_se(x)
    e=x-x.mean();rng=np.random.default_rng(seed);hits=0
    for first in range(0,nboot,500):
        k=min(500,nboot-first)
        boot=e*rng.choice([-1.,1.],size=(k,n))
        centered=boot-boot.mean(axis=1,keepdims=True)
        candidates=[]
        for lag in [0,5,20]:
            q=min(lag,n-1)
            lrv=np.mean(centered**2,axis=1)
            for j in range(1,q+1):
                lrv+=2*(1-j/(q+1))*np.sum(centered[:,j:]*centered[:,:-j],axis=1)/n
            candidates.append(np.maximum(lrv,0)/n*n/(n-1))
        se=np.sqrt(np.max(candidates,axis=0))
        t=np.divide(boot.mean(axis=1),se,out=np.zeros(k),where=se>0)
        hits+=int((t>=observed).sum())
    return (hits+1)/(nboot+1)

def trade_metrics(t):
    if t.empty: return {"n_trades":0,"n_distinct_days":0,"exp_pct":None,"pf":None,
        "win_pct":None,"stress_day_jk_min_pct":None,"p_hac":1.,"p_wild":1.,"p_primary":1.}
    x=t.net_pct.to_numpy(float)
    day=t.groupby("entry_day").net_pct.mean()
    se=hac_se(day)
    p=float(stats.t.sf(day.mean()/se,len(day)-1)) if se>0 else 1.
    pw=wild_p(day)
    sums=t.groupby("entry_day").net_pct.sum();counts=t.groupby("entry_day").size()
    jk=(t.net_pct.sum()-sums)/(len(t)-counts) if len(day)>1 else None
    win=x[x>0].sum();loss=-x[x<0].sum()
    return {"n_trades":len(t),"n_distinct_days":len(day),"exp_pct":float(x.mean()),
       "win_pct":float((x>0).mean()*100),"pf":float(win/loss) if loss>0 else "INF",
       "stress_day_jk_min_pct":float(jk.min()) if jk is not None else None,
       "p_hac":p,"p_wild":pw,"p_primary":max(p,pw),
       "p_day_t":float(stats.ttest_1samp(day,0,alternative="greater").pvalue) if len(day)>1 else 1.,
       "cluster_unit":"entry day; all ETF trades on that date form one cluster",
       "bootstrap":"9999 null-centered Rademacher wild entry-day-cluster samples; studentized with max SE across HAC lags 0/5/20"}

def holm(ps):
    order=np.argsort(ps);adjusted=[None]*len(ps);last=0.
    for rank,index in enumerate(order):
        last=max(last,min(1.,(len(ps)-rank)*ps[index]));adjusted[index]=last
    return adjusted

def run():
    root=work_dir();freeze=load(root/"freeze.json");attest=load(root/"freeze_attestation.json")
    before=sha(root/"freeze.json")
    assert before==attest["freeze_sha256"] and freeze["m"]==3
    assert tuple(freeze["rules"])==HYPOTHESES
    frame,market,bil=load_market()
    portfolio_rows=[];ledgers=[];curves=[];fills=[];scores=[]
    for name,rule in freeze["rules"].items():
        primary=None
        for cash_mode in ["ZERO","BIL"]:
            for multiple in [1,2]:
                daily,t,entry=portfolio(frame,market,bil,rule,name,STRESS*multiple,cash_mode)
                perf=performance(daily)
                portfolio_rows.append({"hypothesis":name,"cost_multiple":multiple,"cash_mode":cash_mode,**perf})
                if len(t): ledgers.append(t)
                curves.append(daily)
                if len(entry):
                    fills.append(entry.assign(hypothesis=name,cost_multiple=multiple,cash_mode=cash_mode))
                if cash_mode=="ZERO" and multiple==1:
                    primary=trade_metrics(t)
                if cash_mode=="ZERO" and multiple==2:
                    stress2=trade_metrics(t)
        m={**primary,"hypothesis":name,"frozen_rule":rule,
           "double_stress_exp_pct":stress2["exp_pct"],
           "double_stress_n_trades":stress2["n_trades"],
           "oos_start":"2023-01-01","oos_end":"2026-11-27"}
        all_signals=candidate_trades(frame[frame.day>="2023-01-01"],rule)
        m["unconstrained_eligible_signal_trades"]=len(all_signals)
        scores.append(m)
    ps=[x["p_primary"] for x in scores];hp=holm(ps)
    for i,s in enumerate(scores):
        s["p_holm"]=hp[i];s["p_bonf"]=min(1.,3*ps[i])
        s["m"]=3
        s["portfolio_sharpe_stress"]=next(x["sharpe"] for x in portfolio_rows if x["hypothesis"]==s["hypothesis"] and x["cost_multiple"]==1 and x["cash_mode"]=="ZERO")
        numerical=(s["n_distinct_days"]>=10 and s["p_holm"]<.05 and s["exp_pct"] is not None and s["exp_pct"]>0 and
                   s["double_stress_exp_pct"] is not None and s["double_stress_exp_pct"]>0 and
                   s["stress_day_jk_min_pct"] is not None and s["stress_day_jk_min_pct"]>0 and s["portfolio_sharpe_stress"]>0)
        s["passes_requested_numeric_gates"]=bool(numerical)
        s["independent_untouched_holdout"]=False
        s["verdict"]="LEAD" if numerical else ("KILLED" if s["exp_pct"] is not None and s["exp_pct"]<=0 else "UNPROVEN")
        s["verdict_note"]="Numeric pass is conditional historical evidence, not independent proof: 2023–2026 was exposed in Round 3."
    for multiple in [1,2]:
        for weights,name in [({"SPY":1.},"SPY_buy_hold"),({"SPY":.6,"TLT":.4},"SPY_TLT_60_40_buy_hold")]:
            daily=benchmark(market,weights,name,STRESS*multiple)
            curves.append(daily)
            portfolio_rows.append({"hypothesis":name,"cost_multiple":multiple,"cash_mode":"DIVIDEND_CASH_ZERO",**performance(daily)})
    pd.concat(ledgers,ignore_index=True).to_csv(root/"oos_trade_ledger.csv",index=False)
    pd.concat(curves,ignore_index=True).to_csv(root/"daily_equity.csv",index=False)
    pd.concat(fills,ignore_index=True).to_csv(root/"entry_fills.csv",index=False)
    dump(root/"primary_scores.json",scores)
    dump(root/"portfolio_scores.json",portfolio_rows)
    after=sha(root/"freeze.json")
    assert after==before
    dump(root/"evaluation_attestation.json",{"freeze_sha256_before":before,"freeze_sha256_after":after,
        "m":3,"formal_inference":"three hypotheses, ZERO-cash, 1xSTRESS executed book trades only; other books are descriptive sensitivities, no alternative-rule selection",
        "evaluated_at_utc":pd.Timestamp.now(tz="UTC").isoformat()})
    for s in scores: print(s)
    return scores

if __name__=="__main__":
    run()
