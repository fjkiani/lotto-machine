"""Frozen Round 4 inference, now m=2 within each predeclared holdout."""
import numpy as np
from scipy import stats

def hac_se(x):
    x=np.asarray(x,float);n=len(x)
    if n<2: return np.nan
    e=x-x.mean();variances=[]
    for lag in [0,5,20]:
        q=min(lag,n-1);lrv=float(e@e/n)
        for k in range(1,q+1): lrv+=2*(1-k/(q+1))*float(e[k:]@e[:-k]/n)
        variances.append(max(lrv,0)/n)
    return float(np.sqrt(max(variances)*n/(n-1)))

def wild_p(x,nboot=9999,seed=441):
    x=np.asarray(x,float);n=len(x)
    if n<3 or not hac_se(x)>0: return 1.
    observed=x.mean()/hac_se(x);e=x-x.mean();rng=np.random.default_rng(seed);hits=0
    for first in range(0,nboot,500):
        k=min(500,nboot-first);boot=e*rng.choice([-1.,1.],size=(k,n))
        centered=boot-boot.mean(axis=1,keepdims=True);candidates=[]
        for lag in [0,5,20]:
            q=min(lag,n-1);lrv=np.mean(centered**2,axis=1)
            for j in range(1,q+1):
                lrv+=2*(1-j/(q+1))*np.sum(centered[:,j:]*centered[:,:-j],axis=1)/n
            candidates.append(np.maximum(lrv,0)/n*n/(n-1))
        se=np.sqrt(np.max(candidates,axis=0))
        t=np.divide(boot.mean(axis=1),se,out=np.zeros(k),where=se>0)
        hits+=int((t>=observed).sum())
    return (hits+1)/(nboot+1)

def holm(ps):
    order=np.argsort(ps);out=[None]*len(ps);last=0.
    for rank,index in enumerate(order):
        last=max(last,min(1.,(len(ps)-rank)*ps[index]));out[index]=last
    return out

def trade_metrics(t):
    if t.empty: return {"n_trades":0,"n_distinct_days":0,"exp_pct":None,
        "win_pct":None,"pf":None,"stress_day_jk_min_pct":None,"p_hac":1.,"p_wild":1.,"p_primary":1.}
    x=t.net_pct.to_numpy(float);day=t.groupby("entry_day").net_pct.mean();se=hac_se(day)
    p=float(stats.t.sf(day.mean()/se,len(day)-1)) if se>0 else 1.;pw=wild_p(day)
    sums=t.groupby("entry_day").net_pct.sum();counts=t.groupby("entry_day").size()
    jk=(t.net_pct.sum()-sums)/(len(t)-counts) if len(day)>1 else None
    loss=-x[x<0].sum()
    return {"n_trades":len(t),"n_distinct_days":len(day),"exp_pct":float(x.mean()),
        "day_weighted_exp_pct":float(day.mean()),"win_pct":float((x>0).mean()*100),
        "pf":float(x[x>0].sum()/loss) if loss>0 else "INF",
        "stress_day_jk_min_pct":float(jk.min()) if jk is not None else None,
        "p_hac":p,"p_wild":pw,"p_primary":max(p,pw)}
