"""Independent execution replay from raw-feature signals and quote cash flows."""
import numpy as np
import pandas as pd
from scipy import stats
from round5_common import work_dir,load,dump,sha,RULES,STRATA,UNIFIED,ASSETS

def audit_features():
    root=work_dir();f=pd.read_csv(root/"features.csv");raw={};errors={}
    for sym in (*ASSETS,"VIX","VIX3M","BIL","SHY"):
        q=pd.read_csv(root/f"raw/{sym}.csv")
        q["day"]=pd.to_datetime(q.timestamp,utc=True).dt.strftime("%Y-%m-%d")
        raw[sym]=q.set_index("day").sort_index()
    for sym in ASSETS:
        q=raw[sym];g=f[f.symbol==sym].set_index("day")
        expected={"ret1":q.Close.pct_change()*100,"ret5":(q.Close/q.Close.shift(5)-1)*100,
            "sma20":q.Close.rolling(20).mean(),"sma50":q.Close.rolling(50).mean(),
            "vix":raw["VIX"].Close.reindex(q.index),"vix3m":raw["VIX3M"].Close.reindex(q.index)}
        expected["vix_ratio"]=expected["vix"]/expected["vix3m"]
        for key,value in expected.items():
            count=int((~np.isclose(value.reindex(g.index),g[key],rtol=1e-10,atol=1e-10,equal_nan=True)).sum())
            if count: errors[sym+":"+key]=count
    assert not errors,errors
    for item in load(root/"download_manifest.json")["series"]:
        assert sha(root/"raw"/(item["symbol"].replace("^","")+".csv"))==item["sha256"]
    result={"feature_reconstruction_mismatches":errors,"all_raw_hashes_pass":True,"rows":len(f),
        "symbols":len(ASSETS),"test_missing_vix3m_rows":int(f.loc[f.day>="2008-01-02","vix3m"].isna().sum()),
        "BIL_complete_all_scored_dates":bool(raw["SPY"].loc["2008-01-02":].index.isin(raw["BIL"].index).all())}
    dump(root/"feature_audit.json",result)
    return result

def expected_signals(frame,spec,mode):
    x=frame[frame.symbol.isin(spec["assets"])&frame.day.ge(spec["start"])&frame.day.le(spec["end"])].copy()
    h1=(x.vix>22)&(x.vix/x.vix3m>1)&(x.sma20<x.sma50)&(x.ret5<0)&(x.ret1<0)
    h3=(x.vix>22)&(x.ret1<=-1.5)
    parts=[]
    for rank,(name,mask) in enumerate(zip(RULES,[h1,h3])):
        if mode!="UNIFIED" and name!=mode: continue
        q=x.loc[mask].copy();q["audit_hypothesis"]=name;q["audit_rank"]=rank
        q["audit_abs"]=q.ret1.abs();parts.append(q)
    q=pd.concat(parts)
    q=q[q.exit_day_1.notna()&q.exit_day_1.le(spec["end"])]
    q=q.sort_values(["entry_day","audit_rank","audit_abs","symbol"],ascending=[True,True,False,True])
    q=q.drop_duplicates(["entry_day","symbol"])
    return {d:list(g.itertuples()) for d,g in q.groupby("entry_day",sort=False)}

def run():
    root=work_dir();lock=load(root/"lock.json")
    assert lock["rules"]==RULES
    assert sha(root/"lock.json")==load(root/"lock_attestation.json")["sha256"]
    for part in ["primary","unified"]:
        a=load(root/f"{part}_attestation.json")
        assert a["lock_sha256_before"]==a["lock_sha256_after"]==sha(root/"lock.json")
    f=pd.read_csv(root/"features.csv")
    market={s:g.set_index("day") for s,g in f.groupby("symbol")}
    cashbars=pd.read_csv(root/"cash_proxy.csv").set_index("day")
    checks={k:0 for k in ["daily_equity","daily_return","daily_cash","position_count","entry_order",
        "entry_notional","entry_price","exit_price","fees","trade_pnl","dividends","signal_identity",
        "horizon","cash_or_cap","daily_metrics","family","hac_p"]}
    max_error=0.;books=0;signal_cache={}
    for part in ["primary","unified"]:
        ledger=pd.read_csv(root/f"{part}_trade_ledger.csv")
        curves=pd.read_csv(root/f"{part}_daily_equity.csv")
        metrics=load(root/f"{part}_portfolio_scores.json")
        for score in metrics:
            context,mode,cm,mult=(score[k] for k in ["context","mode","cash_mode","cost_multiple"])
            cost=8.2*mult/10000
            d=curves[(curves.context==context)&(curves["mode"]==mode)&(curves.cash_mode==cm)&
                     np.isclose(curves.cost_bps,cost*10000)].set_index("day")
            spec=(STRATA if part=="primary" else UNIFIED)[context]
            days=list(d.index);cash=100000.;prev=100000.;previous_day=None;positions={}
            if mode in ["SPY_buy_hold","SPY_TLT_60_40"]:
                weights={"SPY":1.} if mode=="SPY_buy_hold" else {"SPY":.6,"TLT":.4}
                qty={s:100000*w/(1+cost/2)/float(market[s].at[days[0],"open"]) for s,w in weights.items()}
                cash=0.
                for i,day in enumerate(days):
                    if i: cash+=sum(q*float(market[s].at[day,"dividends"]) for s,q in qty.items())
                    value=sum(q*float(market[s].at[day,"close"]) for s,q in qty.items())
                    equity=cash+value-(value*cost/2 if day==days[-1] else 0.)
                    err=abs(equity-d.at[day,"equity"]);max_error=max(max_error,err)
                    checks["daily_equity"]+=int(err>1e-6)
                    checks["daily_return"]+=int(abs(equity/prev-1-d.at[day,"daily_return"])>1e-11)
                    prev=equity
            else:
                cachekey=(context,mode)
                if cachekey not in signal_cache: signal_cache[cachekey]=expected_signals(f,spec,mode)
                candidates=signal_cache[cachekey]
                t=ledger[(ledger.context==context)&(ledger["mode"]==mode)&(ledger.cash_mode==cm)&
                         np.isclose(ledger.cost_bps,cost*10000)]
                actual={day:list(g.itertuples()) for day,g in t.groupby("entry_day",sort=False)}
                for day in days:
                    if cm=="BIL" and previous_day is not None:
                        cash*=float((cashbars.at[day,"open"]+cashbars.at[day,"dividends"])/cashbars.at[previous_day,"close"])
                    for sym,p in positions.items():
                        div=p["qty"]*float(market[sym].at[day,"dividends"])
                        cash+=div;p["div"]+=div
                    for sym,p in list(positions.items()):
                        if p["row"].exit_day!=day: continue
                        r=p["row"];price=float(market[sym].at[day,"open"]);fee=p["qty"]*price*cost/2
                        cash+=p["qty"]*price-fee
                        pnl=p["qty"]*(price-r.entry_price)+p["div"]-r.entry_fee-fee
                        checks["exit_price"]+=int(not np.isclose(price,r.exit_price,atol=1e-9))
                        checks["fees"]+=int(not np.isclose(fee,r.exit_fee,atol=1e-8))
                        checks["trade_pnl"]+=int(not np.isclose(pnl,r.net_pnl,atol=1e-6,rtol=0))
                        checks["dividends"]+=int(not np.isclose(p["div"],r.dividend_cash,atol=1e-8))
                        del positions[sym]
                    choices=[r for r in candidates.get(day,[]) if r.symbol not in positions][:3-len(positions)]
                    rows=actual.get(day,[])
                    checks["entry_order"]+=int([r.symbol for r in choices]!=[r.symbol for r in rows])
                    for signal,r in zip(choices,rows):
                        equity=cash+sum(p["qty"]*float(market[s].at[day,"open"]) for s,p in positions.items())
                        notional=min(.333*equity,cash/(1+cost/2));price=float(market[r.symbol].at[day,"open"])
                        checks["entry_notional"]+=int(abs(notional-r.notional)>1e-6)
                        checks["entry_price"]+=int(abs(price-r.entry_price)>1e-9)
                        checks["fees"]+=int(abs(notional*cost/2-r.entry_fee)>1e-7)
                        checks["signal_identity"]+=int(signal.audit_hypothesis!=r.signal_hypothesis or signal.day!=r.signal_day)
                        index=market[r.symbol].index
                        checks["horizon"]+=int(index.get_loc(r.exit_day)-index.get_loc(r.entry_day)!=1 or
                            index[index.get_loc(r.entry_day)-1]!=r.signal_day)
                        cash-=notional*(1+cost/2)
                        positions[r.symbol]={"qty":notional/price,"row":r,"div":0.}
                        checks["cash_or_cap"]+=int(cash<-.000001 or notional/equity>.333+1e-10)
                    if cm=="BIL": cash*=float(cashbars.at[day,"close"]/cashbars.at[day,"open"])
                    equity=cash+sum(p["qty"]*float(market[s].at[day,"close"]) for s,p in positions.items())
                    err=abs(equity-d.at[day,"equity"]);max_error=max(max_error,err)
                    checks["daily_equity"]+=int(err>1e-6)
                    checks["daily_cash"]+=int(abs(cash-d.at[day,"cash"])>1e-6)
                    checks["position_count"]+=int(len(positions)>3 or len(positions)!=d.at[day,"positions"])
                    checks["daily_return"]+=int(abs(equity/prev-1-d.at[day,"daily_return"])>1e-11)
                    prev=equity;previous_day=day
                assert not positions
            returns=d.daily_return.to_numpy(float);equity=np.r_[100000.,d.equity.to_numpy(float)]
            years=(pd.Timestamp(days[-1])-pd.Timestamp(days[0])).days/365.25
            derived={"sharpe":returns.mean()/returns.std(ddof=1)*np.sqrt(252),
                "cagr_pct":100*((equity[-1]/100000)**(1/years)-1),
                "max_dd_pct":100*(equity/np.maximum.accumulate(equity)-1).min()}
            checks["daily_metrics"]+=sum(not np.isclose(v,score[k],atol=1e-10) for k,v in derived.items())
            books+=1
    scores=load(root/"primary_scores.json")
    t=pd.read_csv(root/"primary_trade_ledger.csv")
    for context in STRATA:
        group=[s for s in scores if s["context"]==context]
        checks["family"]+=int(len(group)!=2 or {s["hypothesis"] for s in group}!=set(RULES))
        for s in group:
            q=t[(t.context==context)&(t["mode"]==s["hypothesis"])&(t.cash_mode=="ZERO")&np.isclose(t.cost_bps,8.2)]
            day=q.groupby("entry_day").net_pct.mean().to_numpy();n=len(day);e=day-day.mean()
            autocov=np.correlate(e,e,"full")[n-1:]/n;variances=[]
            for lag in [0,5,20]:
                k=min(lag,n-1)
                lrv=autocov[0]+sum(2*(1-j/(k+1))*autocov[j] for j in range(1,k+1))
                variances.append(max(0,lrv)/(n-1))
            se=np.sqrt(max(variances));p=float(stats.t.sf(day.mean()/se,n-1))
            checks["hac_p"]+=int(abs(p-s["p_hac"])>1e-12)
    result={"worker":"r4-adversary","checks":checks,"implementation_pass":not any(checks.values()),
        "books_reconciled":books,"max_daily_equity_error_dollars":max_error,
        "lock_sha256":sha(root/"lock.json"),"rules_unchanged":True,
        "notes":["Replay independently derives triggers, priority, sizing and cash flows.",
                 "Shared data and same assistant-authored code are not external independent replication.",
                 "Feature reconstruction is separately checked from raw vendor quotes.",
                 "All positions are long by the locked contract; borrow is exactly zero.",
                 "No externally guaranteed virgin-holdout provenance or prospective observations."]}
    dump(root/"independent_audit.json",result);print(result)
    assert result["implementation_pass"],result
    return result

if __name__=="__main__": run()
