"""Independent raw-feature, phase-aware cash-flow and capital-cohort audit."""
import numpy as np
import pandas as pd
from scipy import stats
from round6_common import work_dir,load,dump,sha,stamp,verify_freeze,ASSETS,UNIVERSES,CONTRACT,HYPOTHESES,STRESS

def verify_discovery_freeze():
    root=work_dir();freeze,h=verify_freeze()
    assert not (root/"raw_holdout").exists()
    from round6_book import load_market,portfolio
    from round6_statistics import metrics
    f,m,b=load_market("discovery");records=[]
    assert f.day.max()<"2017-01-01"
    for name,item in freeze["selected"].items():
        d,t,e=portfolio(f,m,b,ASSETS,CONTRACT["discovery_start"],CONTRACT["discovery_end"],item["rule"],2*STRESS)
        assert t.exit_day.max()<"2017-01-01" and t.maximum_exit_day.max()<"2017-01-01"
        result=metrics(t,False)
        for k,v in result.items():
            if isinstance(v,float): assert np.isclose(v,item["discovery_metrics"][k],atol=1e-12,rtol=0)
            else: assert v==item["discovery_metrics"][k]
        records.append({"hypothesis":name,"rule":item["rule"],"max_exit_day":t.exit_day.max(),
            "max_possible_exit_day":t.maximum_exit_day.max(),"capital_mean_2x_pct":result["capital_mean_pct"],
            "n_entry_days":result["n_entry_days"]})
    result={"verified_at_utc":stamp(),"freeze_sha256":h,"no_holdout_files_before_verification":True,
        "selected_discovery_replay_pass":True,"input_max_day":f.day.max(),"selected":records}
    dump(root/"freeze_integrity_audit.json",result)
    return result

def audit_features(stage="evaluation"):
    root=work_dir()
    if stage=="evaluation": verify_freeze()
    f=pd.read_csv(root/f"features_{stage}.csv");raw={}
    for sym in (*ASSETS,"HYG","IEF","VIX","VIX3M"):
        paths=[root/"raw_discovery"/f"{sym}.csv"]
        if stage=="evaluation": paths.append(root/"raw_holdout"/f"{sym}.csv")
        q=pd.concat([pd.read_csv(p) for p in paths],ignore_index=True)
        q["day"]=pd.to_datetime(q.timestamp,utc=True).dt.strftime("%Y-%m-%d")
        raw[sym]=q.set_index("day").sort_index()
    calendar=raw["SPY"].index
    credit=raw["HYG"].Close.reindex(calendar)/raw["IEF"].Close.reindex(calendar)
    c20=(credit/credit.shift(20)-1)*100
    r20=(raw["IEF"].Close/raw["IEF"].Close.shift(20)-1)*100
    mismatches={}
    for sym,g in f.groupby("symbol"):
        q=raw[sym]
        expected={"ret1":q.Close.pct_change()*100,"ret5":(q.Close/q.Close.shift(5)-1)*100,
            "sma20":q.Close.rolling(20).mean(),"sma50":q.Close.rolling(50).mean(),
            "gap_signal":(q.Open/q.Close.shift(1)-1)*100,"credit20":c20,"rate20":r20,
            "vix":raw["VIX"].Close,"vix3m":raw["VIX3M"].Close}
        expected["vix_ratio"]=expected["vix"]/expected["vix3m"]
        for key,value in expected.items():
            count=int((~np.isclose(g[key],value.reindex(g.day),atol=1e-10,rtol=1e-10,equal_nan=True)).sum())
            if count: mismatches[sym+":"+key]=count
        dist=q.get("Dividends",0.)+q.get("Capital Gains",0.)
        assert np.allclose(g.dist,dist.reindex(g.day),atol=1e-10)
    for partition in ["discovery"]+(["evaluation"] if stage=="evaluation" else []):
        manifest=load(root/f"download_{partition}.json")
        folder="raw_discovery" if partition=="discovery" else "raw_holdout"
        for item in manifest["series"]:
            assert sha(root/folder/(item["symbol"].replace("^","")+".csv"))==item["sha256"]
    result={"stage":stage,"mismatches":mismatches,"raw_hashes_pass":True,"rows":len(f),
        "maximum_day":f.day.max(),"all_pass":not bool(mismatches)}
    dump(root/f"feature_audit_{stage}.json",result)
    assert result["all_pass"],result
    return result

def expected_signals(f,market,assets,start,end,rule):
    x=f[f.symbol.isin(assets)&f.day.between(start,end)].copy()
    capit=(x.vix>22)&(x.vix_ratio>1)&(x.sma20<x.sma50)&(x.ret5<0)&(x.ret1<0)
    panic=(x.vix>22)&(x.ret1<=-1.5)
    union=rule.get("trigger","union" if rule["variant"]=="24h" else "panic")=="union"
    keep=capit|panic if union else panic
    for field,threshold in [("credit20",rule.get("credit_floor")),("rate20",rule.get("rate_floor")),
                            ("gap_signal",rule.get("gap_floor"))]:
        if threshold is not None: keep &= x[field]>=threshold
    x["rank"]=np.where(capit,0,1) if union else 0
    dates=list(market["SPY"].index);ix={d:i for i,d in enumerate(dates)};rows=[]
    for r in x.loc[keep].to_dict("records"):
        entry=ix[r["day"]]+1
        horizon={"intraday":0,"24h":1,"overnight":1,"first_up":3}[rule["variant"]]
        if entry+horizon>=len(dates) or dates[entry+horizon]>end: continue
        r["entry"]=dates[entry];r["priority"]=abs(r["ret1"]);rows.append(r)
    q=pd.DataFrame(rows).sort_values(["entry","rank","priority","symbol"],ascending=[True,True,False,True])
    q=q.drop_duplicates(["entry","symbol"])
    return {d:list(g.itertuples()) for d,g in q.groupby("entry",sort=False)}

def replay(d,t,entries,rule,assets,f,market,bars,start,end,cost,cash_mode,checks):
    dates=list(market["SPY"].index);ix={day:i for i,day in enumerate(dates)}
    candidates=expected_signals(f,market,assets,start,end,rule)
    trades={(r.entry_day,r.symbol):r for r in t.itertuples()}
    entry_order={day:g.symbol.tolist() for day,g in entries.groupby("day",sort=False)}
    cash=100000.;prev_equity=100000.;previous_day=None;positions={};max_error=0.;yield_cash=0.
    variant=rule["variant"]
    def mark(day,phase): return sum(p["qty"]*float(market[s].at[day,phase]) for s,p in positions.items())
    def exit_position(sym,day,phase):
        nonlocal cash
        p=positions[sym];r=p["row"];price=float(market[sym].at[day,phase]);fee=p["qty"]*price*cost/2
        cash+=p["qty"]*price-fee
        pnl=p["qty"]*(price-p["entry_price"])+p["dist"]-p["entry_fee"]-fee
        checks["exit_timing"]+=int(r.exit_day!=day or r.exit_phase!=phase)
        checks["execution_prices"]+=int(abs(price-r.exit_price)>1e-9)
        checks["fees_pnl_distributions"]+=int(abs(fee-r.exit_fee)>1e-7 or abs(pnl-r.net_pnl)>1e-6 or abs(p["dist"]-r.distribution_cash)>1e-7)
        del positions[sym]
    for day,row in d.iterrows():
        if cash_mode=="BIL" and previous_day is not None:
            ratio=1. if bars.at[day,"cash_symbol"]!=bars.at[previous_day,"cash_symbol"] else (
                bars.at[day,"open"]+bars.at[day,"dist"])/bars.at[previous_day,"close"]
            increment=cash*(float(ratio)-1);cash+=increment;yield_cash+=increment
        for sym,p in positions.items():
            div=p["qty"]*float(market[sym].at[day,"dist"]);cash+=div;p["dist"]+=div
        for sym,p in list(positions.items()):
            if p["exit_day"]==day and p["exit_phase"]=="open": exit_position(sym,day,"open")
        first_equity=cash+mark(day,"open");pending=[];reserved=0.
        choices=[r for r in candidates.get(day,[]) if r.symbol not in positions][:3-len(positions)]
        actual=entry_order.get(day,[])
        checks["entry_priority"]+=int([r.symbol for r in choices]!=actual)
        for signal,sym in zip(choices,actual):
            r=trades[(day,sym)]
            sizing_equity=first_equity if variant=="overnight" else cash+mark(day,"open")
            weight=.333 if rule.get("sizing")=="flat" else .3333*min(1.,22./signal.vix)
            notional=min(weight*sizing_equity,cash/(1+cost/2));fee=notional*cost/2
            checks["sizing"]+=int(abs(notional-r.notional)>1e-6 or abs(weight-r.target_weight)>1e-12 or
                                  abs(sizing_equity-r.sizing_equity)>1e-6)
            checks["signal_timing"]+=int(r.signal_day!=signal.day or dates[ix[day]-1]!=r.signal_day)
            checks["cash_slots"]+=int(notional/sizing_equity>weight+1e-10)
            cash-=notional+fee
            p={"row":r,"notional":notional,"entry_fee":fee,"dist":0.,
                "entry_index":ix[day],"entry_equity":first_equity,"exit_day":None,"exit_phase":"open"}
            if variant=="overnight":
                pending.append((sym,p));reserved+=notional+fee
                checks["close_precommit"]+=int(r.order_commit_day!=day or r.order_commit_phase!="open" or r.entry_phase!="close")
            else:
                p["entry_price"]=float(market[sym].at[day,"open"]);p["qty"]=notional/p["entry_price"]
                if variant=="24h": p["exit_day"]=dates[ix[day]+1]
                elif variant=="intraday": p["exit_day"]=day;p["exit_phase"]="close"
                checks["execution_prices"]+=int(abs(p["entry_price"]-r.entry_price)>1e-9 or r.entry_phase!="open")
                checks["cohort_equity"]+=int(abs(first_equity-r.entry_day_equity)>1e-6)
                positions[sym]=p
            checks["cash_slots"]+=int(cash<-.000001 or len(positions)+len(pending)>3)
        if cash_mode=="BIL":
            increment=cash*(float(bars.at[day,"close"]/bars.at[day,"open"])-1);cash+=increment;yield_cash+=increment
        for sym,p in list(positions.items()):
            if p["exit_day"]==day and p["exit_phase"]=="close": exit_position(sym,day,"close")
        if variant=="first_up":
            for sym,p in positions.items():
                up=float(market[sym].at[day,"close"])>float(market[sym].at[dates[ix[day]-1],"close"])
                if up or ix[day]-p["entry_index"]+1>=3: p["exit_day"]=dates[ix[day]+1]
        closing_equity=cash+reserved+mark(day,"close")
        for sym,p in pending:
            r=p["row"];p["entry_price"]=float(market[sym].at[day,"close"]);p["qty"]=p["notional"]/p["entry_price"]
            p["exit_day"]=dates[ix[day]+1];positions[sym]=p
            checks["execution_prices"]+=int(abs(p["entry_price"]-r.entry_price)>1e-9)
            checks["cohort_equity"]+=int(abs(closing_equity-r.entry_day_equity)>1e-6)
        equity=cash+mark(day,"close");error=abs(equity-row.equity);max_error=max(max_error,error)
        checks["daily_equity"]+=int(error>1e-6)
        checks["daily_cash_returns"]+=int(abs(cash-row.cash)>1e-6 or abs(equity/prev_equity-1-row.daily_return)>1e-11)
        checks["cash_slots"]+=int(cash<-.000001 or len(positions)>3 or len(positions)!=row.positions)
        previous_day=day;prev_equity=equity
    assert not positions
    checks["wealth_conservation"]+=int(abs(float(d.equity.iloc[-1])-100000.-t.net_pnl.sum()-yield_cash)>1e-6)
    return max_error

def run():
    root=work_dir();freeze,h=verify_freeze()
    assert sha(root/"features_discovery.csv")==freeze["discovery_features_sha256"]
    retrieval=load(root/"download_evaluation.json")
    assert pd.Timestamp(retrieval["started_at_utc"])>pd.Timestamp(freeze["frozen_at_utc"])
    assert pd.Timestamp(retrieval["started_at_utc"])>pd.Timestamp(load(root/"freeze_integrity_audit.json")["verified_at_utc"])
    from round6_book import load_market,portfolio
    f,m,b=load_market("evaluation")
    checks={k:0 for k in ["entry_priority","sizing","signal_timing","cash_slots","execution_prices",
        "exit_timing","fees_pnl_distributions","close_precommit","cohort_equity","daily_equity",
        "daily_cash_returns","wealth_conservation","capital_identity","hac_p","m3_membership","daily_metrics"]}
    maximum=0.;books=0
    h1=freeze["selected"][HYPOTHESES[0]]["rule"]
    baseline={"variant":"24h","trigger":"union","sizing":"flat","credit_floor":None,"rate_floor":None,"gap_floor":None}
    rules={k:v["rule"] for k,v in freeze["selected"].items()}
    rules.update(R5_UNGUARDED=baseline,VOL_ONLY={**baseline,"sizing":"inverse_vix"},
        GATES_ONLY={**baseline,"credit_floor":h1["credit_floor"],"rate_floor":h1["rate_floor"]})
    for part in ["primary","controls"]:
        curves=pd.read_csv(root/f"{part}_daily_equity.csv")
        ledger=pd.read_csv(root/f"{part}_trade_ledger.csv");fills=pd.read_csv(root/f"{part}_entry_fills.csv")
        for score in load(root/f"{part}_portfolio_scores.json"):
            u,name,cm,mult=(score[k] for k in ["universe","hypothesis","cash_mode","cost_multiple"])
            cost=STRESS*mult
            mask=lambda x:(x.universe==u)&(x.hypothesis==name)&(x.cash_mode==cm)&(x.cost_multiple==mult)
            d=curves.loc[mask(curves)].set_index("day")
            if u=="BENCHMARK":
                weights={"SPY":1.} if name=="SPY_buy_hold" else {"SPY":.6,"TLT":.4}
                qty={s:100000*w/(1+cost/2)/float(m[s].at[d.index[0],"open"]) for s,w in weights.items()}
                cash=0.;prev=100000.
                for i,(day,row) in enumerate(d.iterrows()):
                    if i: cash+=sum(q*float(m[s].at[day,"dist"]) for s,q in qty.items())
                    value=sum(q*float(m[s].at[day,"close"]) for s,q in qty.items())
                    equity=cash+value-(value*cost/2 if day==d.index[-1] else 0.)
                    error=abs(equity-row.equity);maximum=max(maximum,error)
                    checks["daily_equity"]+=int(error>1e-6)
                    checks["daily_cash_returns"]+=int(abs(equity/prev-1-row.daily_return)>1e-11);prev=equity
            else:
                t=ledger.loc[mask(ledger)];e=fills.loc[mask(fills)]
                error=replay(d,t,e,rules[name],UNIVERSES[u],f,m,b,CONTRACT["evaluation_start"],
                    CONTRACT["evaluation_end"],cost,cm,checks);maximum=max(maximum,error)
            r=d.daily_return.to_numpy();eq=np.r_[100000.,d.equity.to_numpy()]
            checks["daily_metrics"]+=int(abs(r.mean()/r.std(ddof=1)*np.sqrt(252)-score["sharpe"])>1e-10 or
                abs(100*(eq/np.maximum.accumulate(eq)-1).min()-score["max_dd_pct"])>1e-10)
            books+=1
    # Ensure the unselected overnight implementation is tested on actual discovery quotes.
    fd,md,bd=load_market("discovery")
    rule={**freeze["selected"][HYPOTHESES[1]]["rule"],"variant":"overnight"}
    d,t,e=portfolio(fd,md,bd,ASSETS,CONTRACT["discovery_start"],CONTRACT["discovery_end"],rule,STRESS,"BIL")
    maximum=max(maximum,replay(d.set_index("day"),t,e,rule,ASSETS,fd,md,bd,CONTRACT["discovery_start"],
        CONTRACT["discovery_end"],STRESS,"BIL",checks))
    scores=load(root/"primary_scores.json");ledger=pd.read_csv(root/"primary_trade_ledger.csv")
    recorded=pd.read_csv(root/"entry_cohort_returns.csv")
    for s in scores:
        q=ledger[(ledger.universe==s["universe"])&(ledger.hypothesis==s["hypothesis"])&
                 (ledger.cash_mode=="ZERO")&(ledger.cost_multiple==1)]
        g=q.groupby("entry_day");cap=g.net_pnl.sum()/g.entry_day_equity.first()*100
        identity=q.assign(c=q.notional/q.entry_day_equity*q.net_pct).groupby("entry_day").c.sum()
        checks["capital_identity"]+=int(not np.allclose(cap,identity,atol=1e-11,rtol=0))
        rr=recorded[(recorded.universe==s["universe"])&(recorded.hypothesis==s["hypothesis"])&
                    (recorded.cost_multiple==1)].set_index("entry_day").capital_return_pct
        checks["capital_identity"]+=int(not np.allclose(cap,rr.reindex(cap.index),atol=1e-11,rtol=0))
        a=cap.to_numpy();n=len(a);v=a-a.mean();cov=np.correlate(v,v,"full")[n-1:]/n;vv=[]
        for lag in [0,5,20]:
            k=min(lag,n-1);vv.append(max(0,cov[0]+sum(2*(1-j/(k+1))*cov[j] for j in range(1,k+1)))/(n-1))
        p=float(stats.t.sf(a.mean()/np.sqrt(max(vv)),n-1))
        checks["hac_p"]+=int(abs(p-s["p_hac"])>1e-12)
    primary=[s for s in scores if s["confirmatory"]]
    checks["m3_membership"]+=int(len(primary)!=3 or {s["hypothesis"] for s in primary}!=set(HYPOTHESES) or
        any(s["universe"]!="ALL_16" for s in primary) or any(s["verdict"]!="DIAGNOSTIC_ONLY" for s in scores if not s["confirmatory"]))
    assert sha(root/"freeze_round6.json")==h
    result={"verified_at_utc":stamp(),"checks":checks,"implementation_pass":not any(checks.values()),
        "books_reconciled":books,"additional_overnight_discovery_validation":True,
        "max_daily_equity_error_dollars":maximum,"freeze_sha256":h,
        "scope":"Independent reconstruction paths on shared data, not external market replication."}
    dump(root/"independent_audit.json",result);print(result)
    assert result["implementation_pass"],result
    return result

if __name__=="__main__": run()
