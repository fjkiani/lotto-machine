"""Single-capital daily execution, including deterministic H1-before-H3 union."""
import numpy as np
import pandas as pd
from round5_common import work_dir,RULES,HYPOTHESES,select

def load_market():
    root=work_dir();f=pd.read_csv(root/"features.csv")
    market={s:g.set_index("day").sort_index() for s,g in f.groupby("symbol")}
    cash=pd.read_csv(root/"cash_proxy.csv").set_index("day").sort_index()
    return f,market,cash

def signals(frame,assets,start,end,mode):
    f=frame[frame.symbol.isin(assets)&frame.day.ge(start)&frame.day.le(end)].copy()
    parts=[]
    for rank,(h,rule) in enumerate(RULES.items()):
        if mode!="UNIFIED" and mode!=h: continue
        q=f.loc[select(f,rule)].copy()
        q["signal_hypothesis"]=h;q["family_priority"]=rank
        q=q[q.entry_day.notna()&q.exit_day_1.notna()&q.exit_day_1.le(end)]
        q["priority"]=q.ret1.abs();parts.append(q)
    sig=pd.concat(parts,ignore_index=True)
    return sig.sort_values(["entry_day","family_priority","priority","symbol"],
        ascending=[True,True,False,True]).drop_duplicates(["entry_day","symbol"],keep="first")

def portfolio(frame,market,cash_proxy,assets,start,end,mode,cost,cash_mode="ZERO",initial=100000.):
    days=[d for d in market["SPY"].index if start<=d<=end]
    sig=signals(frame,assets,start,end,mode)
    candidates={d:q for d,q in sig.groupby("entry_day",sort=False)}
    cash=initial;previous_equity=initial;previous_day=None
    positions=[];ledger=[];daily=[];fills=[]
    for day in days:
        had_positions=bool(positions)
        if cash_mode=="BIL" and previous_day is not None:
            cash*=float((cash_proxy.at[day,"open"]+cash_proxy.at[day,"dividends"])/cash_proxy.at[previous_day,"close"])
        for p in positions:
            div=p["qty"]*float(market[p["symbol"]].at[day,"dividends"])
            cash+=div;p["dividend_cash"]+=div
        exits=[p for p in positions if p["exit_day"]==day]
        for p in exits:
            px=float(market[p["symbol"]].at[day,"open"])
            fee=p["qty"]*px*cost/2
            cash+=p["qty"]*px-fee
            pnl=p["qty"]*(px-p["entry_price"])+p["dividend_cash"]-p["entry_fee"]-fee
            ledger.append({**p,"exit_price":px,"exit_fee":fee,"net_pnl":pnl,
                "net_pct":100*pnl/p["notional"],"borrow_cash":0.,
                "direction":1,"mode":mode,"cost_bps":cost*10000,"cash_mode":cash_mode})
        positions=[p for p in positions if p["exit_day"]!=day]
        if day in candidates:
            for _,r in candidates[day].iterrows():
                if len(positions)>=3: break
                if any(p["symbol"]==r.symbol for p in positions): continue
                equity=cash+sum(p["qty"]*float(market[p["symbol"]].at[day,"open"]) for p in positions)
                notional=min(.333*equity,cash/(1+cost/2))
                if notional<100: continue
                price=float(market[r.symbol].at[day,"open"]);fee=notional*cost/2
                cash-=notional+fee
                p={"symbol":r.symbol,"signal_day":r.day,"entry_day":day,"exit_day":r.exit_day_1,
                    "qty":notional/price,"notional":notional,"entry_price":price,"entry_fee":fee,
                    "entry_equity":equity,"dividend_cash":0.,"signal_ret1":float(r.ret1),
                    "signal_vix":float(r.vix),"signal_vix_ratio":float(r.vix_ratio),
                    "signal_hypothesis":r.signal_hypothesis,"family_priority":int(r.family_priority)}
                positions.append(p)
                fills.append({"day":day,"symbol":r.symbol,"notional":notional,"entry_equity":equity,
                    "positions_after":len(positions),"cash_after":cash,
                    "signal_hypothesis":r.signal_hypothesis,"priority":float(r.priority)})
        if cash_mode=="BIL": cash*=float(cash_proxy.at[day,"close"]/cash_proxy.at[day,"open"])
        gross=sum(p["qty"]*float(market[p["symbol"]].at[day,"close"]) for p in positions)
        equity=cash+gross
        daily.append({"day":day,"equity":equity,"daily_return":equity/previous_equity-1,
            "cash":cash,"positions":len(positions),"gross_market_value":gross,
            "in_market":had_positions or bool(positions),"mode":mode,
            "cost_bps":cost*10000,"cash_mode":cash_mode})
        previous_day=day;previous_equity=equity
    assert not positions,"Scheduled wind-down failed"
    return pd.DataFrame(daily),pd.DataFrame(ledger),pd.DataFrame(fills)

def performance(daily,initial=100000.):
    r=daily.daily_return.to_numpy(float);e=np.r_[initial,daily.equity.to_numpy(float)]
    years=(pd.Timestamp(daily.day.iloc[-1])-pd.Timestamp(daily.day.iloc[0])).days/365.25
    dd=e/np.maximum.accumulate(e)-1;cagr=(e[-1]/initial)**(1/years)-1
    std=r.std(ddof=1);down=np.sqrt(np.mean(np.minimum(r,0)**2))
    t=daily.assign(year=daily.day.str[:4],month=daily.day.str[:7])
    yearly=t.groupby("year").daily_return.apply(lambda x:float(np.prod(1+x)-1)*100).to_dict()
    monthly=t.groupby("month").daily_return.apply(lambda x:float(np.prod(1+x)-1)*100)
    return {"ending_equity":float(e[-1]),"total_return_pct":100*(e[-1]/initial-1),
        "cagr_pct":100*cagr,"sharpe":float(r.mean()/std*np.sqrt(252)) if std>0 else 0.,
        "sortino":float(r.mean()/down*np.sqrt(252)) if down>0 else 0.,
        "max_dd_pct":float(dd.min()*100),"calmar":float(cagr/abs(dd.min())) if dd.min()<0 else None,
        "time_in_market_pct":float(daily.in_market.mean()*100),"worst_day_pct":float(r.min()*100),
        "worst_month_pct":float(monthly.min()),"worst_month":str(monthly.idxmin()),
        "yearly_returns_pct":yearly,"daily_observations":len(daily),
        "max_positions":int(daily.positions.max()),"minimum_cash":float(daily.cash.min())}

def benchmark(market,weights,name,start,end,cost,initial=100000.):
    days=[d for d in market["SPY"].index if start<=d<=end]
    positions={s:initial*w/(1+cost/2)/float(market[s].at[days[0],"open"]) for s,w in weights.items()}
    cash=0.;previous=initial;rows=[]
    for i,day in enumerate(days):
        if i: cash+=sum(q*float(market[s].at[day,"dividends"]) for s,q in positions.items())
        value=sum(q*float(market[s].at[day,"close"]) for s,q in positions.items())
        equity=cash+value-(value*cost/2 if day==days[-1] else 0.)
        rows.append({"day":day,"equity":equity,"daily_return":equity/previous-1,
            "cash":cash,"positions":len(positions),"in_market":True,"mode":name,
            "cost_bps":cost*10000,"cash_mode":"DIVIDEND_CASH_ZERO"})
        previous=equity
    return pd.DataFrame(rows)
