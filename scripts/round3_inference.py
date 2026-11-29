import os
"""Day-clustered inference without trade-count annualization."""
import numpy as np
import pandas as pd
from scipy import stats

def nw_pvalue(x, lag=5):
    x=np.asarray(x,dtype=float)
    n=len(x)
    if n<3: return 1.
    e=x-x.mean()
    lrv=float(e@e/n)
    for k in range(1,min(lag,n-1)+1):
        lrv+=2*(1-k/(lag+1))*float(e[k:]@e[:-k]/n)
    se=np.sqrt(max(lrv,0)/n)
    return float(stats.t.sf(x.mean()/se,n-1)) if se>0 else (0. if x.mean()>0 else 1.)

def day_bootstrap_ci(values, seed=173):
    x=np.asarray(values,float)
    if len(x)<2: return [None,None]
    rng=np.random.default_rng(seed)
    # Resample 5 adjacent entry-day clusters; conservative serial-dependence check.
    n=len(x); block=min(5,n)
    starts=rng.integers(0,n,size=(4000,int(np.ceil(n/block))))
    idx=(starts[:,:,None]+np.arange(block))%n
    samples=x[idx.reshape(4000,-1)[:,:n]].mean(axis=1)
    return [float(v) for v in np.quantile(samples,[.025,.975])]

def metrics(trades):
    if len(trades)==0:
        return {"n_trades":0,"n_distinct_days":0,"win_pct":None,"exp_pct":None,
                "pf":None,"stress_exp_pct":None,"double_stress_exp_pct":None,
                "day_jackknife_min_exp_pct":None,"stress_day_jackknife_min_exp_pct":None,
                "p_raw":1.,"p_hac":1.,"day_block_ci_stress":[None,None]}
    t=trades.copy()
    gross=t.gross.astype(float)
    net=gross-.031
    t["net"]=net; t["stress"]=gross-.082
    groups=t.groupby("entry_day",sort=True)
    daily=groups.net.mean()
    stress_daily=groups.stress.mean()
    nday=len(daily)
    wins=net[net>0].sum(); losses=-net[net<0].sum()
    # Jackknife retains original per-trade weights, drops all symbols on a day.
    sums=groups.net.sum(); counts=groups.net.size()
    jk=(net.sum()-sums)/(len(t)-counts) if nday>1 else pd.Series([np.nan])
    stress_sums=groups.stress.sum()
    sjk=(t.stress.sum()-stress_sums)/(len(t)-counts) if nday>1 else pd.Series([np.nan])
    raw=float(stats.ttest_1samp(daily,0,alternative="greater").pvalue) if nday>1 and daily.std()>0 else 1.
    phac=max(nw_pvalue(daily,5),nw_pvalue(daily,20))
    return {"n_trades":len(t),"n_distinct_days":nday,
            "win_pct":float((net>0).mean()*100),"exp_pct":float(net.mean()),
            "pf":float(wins/losses) if losses>0 else "INF",
            "stress_exp_pct":float((gross-.082).mean()),
            "double_stress_exp_pct":float((gross-.164).mean()),
            "day_jackknife_min_exp_pct":float(jk.min()) if nday>1 else None,
            "stress_day_jackknife_min_exp_pct":float(sjk.min()) if nday>1 else None,
            "p_raw":raw if np.isfinite(raw) else 1.,"p_hac":phac,
            "day_block_ci_stress":day_bootstrap_ci(stress_daily),
            "yearly":t.assign(year=t.entry_day.str[:4]).groupby("year").agg(
                n=("gross","size"),gross_mean=("gross","mean")).reset_index().to_dict("records")}
