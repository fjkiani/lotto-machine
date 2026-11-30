"""Entry-cohort capital outcomes and frozen HAC/wild inference."""
import numpy as np
from scipy import stats

def hac_se(x):
    x=np.asarray(x,float);n=len(x)
    if n<2: return np.nan
    e=x-x.mean();variances=[]
    for lag in [0,5,20]:
        k=min(lag,n-1);v=float(e@e/n)
        for j in range(1,k+1): v+=2*(1-j/(k+1))*float(e[j:]@e[:-j]/n)
        variances.append(max(v,0)/(n-1))
    return float(np.sqrt(max(variances)))

def wild_p(x,nboot=9999,seed=441):
    x=np.asarray(x,float);n=len(x)
    if n<3 or not hac_se(x)>0: return 1.
    observed=x.mean()/hac_se(x);e=x-x.mean();rng=np.random.default_rng(seed);hits=0
    for first in range(0,nboot,500):
        k=min(500,nboot-first);boot=e*rng.choice([-1.,1.],size=(k,n))
        centered=boot-boot.mean(axis=1,keepdims=True);vv=[]
        for lag in [0,5,20]:
            q=min(lag,n-1);v=np.mean(centered**2,axis=1)
            for j in range(1,q+1): v+=2*(1-j/(q+1))*np.sum(centered[:,j:]*centered[:,:-j],axis=1)/n
            vv.append(np.maximum(v,0)/(n-1))
        se=np.sqrt(np.max(vv,axis=0));t=np.divide(boot.mean(axis=1),se,out=np.zeros(k),where=se>0)
        hits+=int((t>=observed).sum())
    return (hits+1)/(nboot+1)

def holm(ps):
    order=np.argsort(ps);out=[None]*len(ps);last=0.
    for rank,i in enumerate(order):
        last=max(last,min(1.,(len(ps)-rank)*ps[i]));out[i]=last
    return out

def cohorts(trades):
    if trades.empty: return None
    g=trades.groupby("entry_day",sort=True)
    assert (g.entry_day_equity.max()-g.entry_day_equity.min()).abs().max()<1e-7
    return g.net_pnl.sum()/g.entry_day_equity.first()*100

def metrics(trades,inference=True):
    if trades.empty:
        return {"n_trades":0,"n_entry_days":0,"capital_mean_pct":None,"equal_trade_exp_pct":None,
            "equal_day_mean_pct":None,"capital_jk_min_pct":None,"equal_trade_jk_min_pct":None,
            "p_hac":1.,"p_wild":1.,"p_primary":1.}
    c=cohorts(trades);g=trades.groupby("entry_day");day=g.net_pct.mean();n=len(c)
    capjk=(c.sum()-c)/(n-1) if n>1 else None
    eqjk=(trades.net_pct.sum()-g.net_pct.sum())/(len(trades)-g.size()) if n>1 else None
    result={"n_trades":len(trades),"n_entry_days":n,"capital_mean_pct":float(c.mean()),
        "equal_trade_exp_pct":float(trades.net_pct.mean()),"equal_day_mean_pct":float(day.mean()),
        "capital_jk_min_pct":float(capjk.min()) if capjk is not None else None,
        "equal_trade_jk_min_pct":float(eqjk.min()) if eqjk is not None else None,
        "capital_hac_se_pct":float(hac_se(c)) if n>1 else None,
        "win_pct":float((trades.net_pct>0).mean()*100)}
    if inference:
        def p_hac(x):
            se=hac_se(x)
            return float(stats.t.sf(np.mean(x)/se,len(x)-1)) if se>0 else 1.
        p=p_hac(c);pw=wild_p(c)
        result.update(p_hac=p,p_wild=pw,p_primary=max(p,pw),
            diagnostic_unweighted_day_p_hac=p_hac(day),diagnostic_unweighted_day_p_wild=wild_p(day))
    return result
