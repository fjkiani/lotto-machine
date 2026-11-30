"""Chronological open/close execution, including precommitted close budgets."""
import numpy as np
import pandas as pd
from round6_common import work_dir,ASSETS

def load_market(stage):
    root=work_dir();f=pd.read_csv(root/f"features_{stage}.csv")
    market={s:g.set_index("day").sort_index() for s,g in f.groupby("symbol")}
    cash=pd.read_csv(root/f"cash_{stage}.csv").set_index("day").sort_index()
    return f,market,cash

def signals(frame,market,assets,start,end,rule):
    f=frame[frame.symbol.isin(assets)&frame.day.ge(start)&frame.day.le(end)].copy()
    h1=(f.vix>22)&(f.vix_ratio>1)&(f.sma20<f.sma50)&(f.ret5<0)&(f.ret1<0)
    panic=(f.vix>22)&(f.ret1<=-1.5)
    union=rule.get("trigger","union" if rule["variant"]=="24h" else "panic")=="union"
    mask=(h1|panic) if union else panic
    if rule.get("credit_floor") is not None: mask &= f.credit20.ge(rule["credit_floor"])
    if rule.get("rate_floor") is not None: mask &= f.rate20.ge(rule["rate_floor"])
    if rule.get("gap_floor") is not None: mask &= f.gap_signal.ge(rule["gap_floor"])
    f["family_priority"]=np.where(h1,0,1) if union else 0
    f=f.loc[mask].copy()
    calendar=list(market["SPY"].index);ix={d:i for i,d in enumerate(calendar)}
    rows=[]
    for r in f.to_dict("records"):
        entry=ix[r["day"]]+1
        maximum=entry+(0 if rule["variant"]=="intraday" else (3 if rule["variant"]=="first_up" else 1))
        if maximum>=len(calendar) or calendar[maximum]>end: continue
        r["entry_day"]=calendar[entry];r["maximum_exit_day"]=calendar[maximum]
        r["entry_index"]=entry;r["priority"]=abs(r["ret1"]);rows.append(r)
    if not rows: return pd.DataFrame()
    return pd.DataFrame(rows).sort_values(["entry_day","family_priority","priority","symbol"],
        ascending=[True,True,False,True]).drop_duplicates(["entry_day","symbol"])

def portfolio(frame,market,cashbars,assets,start,end,rule,cost,cash_mode="ZERO",initial=100000.):
    calendar=list(market["SPY"].index);ix={d:i for i,d in enumerate(calendar)}
    days=[d for d in calendar if start<=d<=end]
    sig=signals(frame,market,assets,start,end,rule)
    candidates={} if sig.empty else {d:q for d,q in sig.groupby("entry_day",sort=False)}
    positions=[];daily=[];trades=[];fills=[];cash=initial;previous_equity=initial;previous_day=None
    variant=rule["variant"]
    def value(day,phase): return sum(p["qty"]*float(market[p["symbol"]].at[day,phase]) for p in positions)
    def sell(p,day,phase):
        nonlocal cash
        price=float(market[p["symbol"]].at[day,phase]);fee=p["qty"]*price*cost/2
        cash+=p["qty"]*price-fee
        pnl=p["qty"]*(price-p["entry_price"])+p["distribution_cash"]-p["entry_fee"]-fee
        trades.append({**p,"exit_day":day,"exit_phase":phase,"exit_price":price,"exit_fee":fee,
            "net_pnl":pnl,"net_pct":100*pnl/p["notional"],"direction":1,"borrow_cash":0.})
        positions.remove(p)
    for day in days:
        had_positions=bool(positions);pending=[];reserve=0.;opened=False
        if cash_mode=="BIL" and previous_day is not None:
            ratio=1. if cashbars.at[day,"cash_symbol"]!=cashbars.at[previous_day,"cash_symbol"] else (
                cashbars.at[day,"open"]+cashbars.at[day,"dist"])/cashbars.at[previous_day,"close"]
            cash*=float(ratio)
        for p in positions:
            div=p["qty"]*float(market[p["symbol"]].at[day,"dist"])
            cash+=div;p["distribution_cash"]+=div
        for p in list(positions):
            if p["scheduled_exit_day"]==day and p["scheduled_exit_phase"]=="open": sell(p,day,"open")
        first_equity=cash+value(day,"open");maximum_positions=len(positions)
        if day in candidates:
            for _,r in candidates[day].iterrows():
                if len(positions)+len(pending)>=3: break
                if any(p["symbol"]==r.symbol for p in positions+pending): continue
                sizing_equity=(first_equity if variant=="overnight" else cash+value(day,"open"))
                target=.333 if rule.get("sizing")=="flat" else .3333*min(1.,22./r.vix)
                notional=min(target*sizing_equity,cash/(1+cost/2))
                if notional<100: continue
                fee=notional*cost/2;cash-=notional+fee
                p={"symbol":r.symbol,"signal_day":r.day,"entry_day":day,
                    "entry_phase":"close" if variant=="overnight" else "open",
                    "order_commit_phase":"open","order_commit_day":day,
                    "entry_index":int(r.entry_index),"maximum_exit_day":r.maximum_exit_day,
                    "notional":notional,"entry_fee":fee,"sizing_equity":sizing_equity,
                    "entry_day_equity":first_equity,"target_weight":float(target),
                    "signal_vix":float(r.vix),"signal_ret1":float(r.ret1),
                    "signal_credit20":float(r.credit20),"signal_rate20":float(r.rate20),
                    "signal_gap":float(r.gap_signal),"family_priority":int(r.family_priority),
                    "distribution_cash":0.,"variant":variant,
                    "scheduled_exit_day":None,"scheduled_exit_phase":"open","exit_reason":"fixed"}
                if variant=="overnight":
                    reserve+=notional+fee;pending.append(p)
                else:
                    p["entry_price"]=float(market[r.symbol].at[day,"open"]);p["qty"]=notional/p["entry_price"]
                    if variant=="intraday":
                        p["scheduled_exit_day"]=day;p["scheduled_exit_phase"]="close"
                    elif variant=="24h": p["scheduled_exit_day"]=calendar[ix[day]+1]
                    positions.append(p)
                opened=True;maximum_positions=max(maximum_positions,len(positions)+len(pending))
                fills.append({"day":day,"symbol":r.symbol,"phase":p["entry_phase"],
                    "notional":notional,"sizing_equity":sizing_equity,"entry_day_equity":first_equity,
                    "target_weight":float(target),"positions_after":len(positions)+len(pending),
                    "cash_unreserved_after":cash,"reserved_cash":reserve})
        if cash_mode=="BIL": cash*=float(cashbars.at[day,"close"]/cashbars.at[day,"open"])
        for p in list(positions):
            if p["scheduled_exit_day"]==day and p["scheduled_exit_phase"]=="close": sell(p,day,"close")
        if variant=="first_up":
            for p in positions:
                sym=p["symbol"];up=float(market[sym].at[day,"close"])>float(market[sym].at[calendar[ix[day]-1],"close"])
                cap=ix[day]-p["entry_index"]+1>=3
                if up or cap:
                    p["scheduled_exit_day"]=calendar[ix[day]+1];p["exit_reason"]="up_close" if up else "three_session_cap"
        if pending:
            closing_entry_equity=cash+reserve+value(day,"close")
            for p in pending:
                p["entry_day_equity"]=closing_entry_equity
                p["entry_price"]=float(market[p["symbol"]].at[day,"close"]);p["qty"]=p["notional"]/p["entry_price"]
                p["scheduled_exit_day"]=calendar[ix[day]+1];positions.append(p)
            reserve=0.
        equity=cash+value(day,"close")
        daily.append({"day":day,"equity":equity,"daily_return":equity/previous_equity-1,"cash":cash,
            "positions":len(positions),"maximum_positions":maximum_positions,
            "in_market":had_positions or opened,"gross_market_value":value(day,"close")})
        previous_day=day;previous_equity=equity
    assert not positions,"Unliquidated positions after deterministic wind-down"
    return pd.DataFrame(daily),pd.DataFrame(trades),pd.DataFrame(fills)

def performance(daily,initial=100000.):
    r=daily.daily_return.to_numpy(float);e=np.r_[initial,daily.equity.to_numpy(float)]
    years=(pd.Timestamp(daily.day.iloc[-1])-pd.Timestamp(daily.day.iloc[0])).days/365.25
    dd=e/np.maximum.accumulate(e)-1;cagr=(e[-1]/initial)**(1/years)-1
    down=np.sqrt(np.mean(np.minimum(r,0)**2));std=r.std(ddof=1)
    t=daily.assign(year=daily.day.str[:4],month=daily.day.str[:7])
    yearly=t.groupby("year").daily_return.apply(lambda x:float(np.prod(1+x)-1)*100).to_dict()
    monthly=t.groupby("month").daily_return.apply(lambda x:float(np.prod(1+x)-1)*100)
    episodes={}
    for label,start,end in [("COVID_2020_03","2020-03-01","2020-03-31"),("YEAR_2022","2022-01-01","2022-12-31")]:
        q=daily[daily.day.between(start,end)]
        if len(q):
            before=float(daily.loc[daily.index<q.index[0],"equity"].iloc[-1]) if q.index[0]>daily.index[0] else initial
            path=np.r_[before,q.equity.to_numpy()]
            episodes[label]={"return_pct":100*(path[-1]/before-1),
                "within_window_max_dd_pct":float(100*(path/np.maximum.accumulate(path)-1).min()),"sessions":len(q)}
    return {"ending_equity":float(e[-1]),"total_return_pct":100*(e[-1]/initial-1),"cagr_pct":100*cagr,
        "sharpe":float(r.mean()/std*np.sqrt(252)) if std>0 else 0.,
        "sortino":float(r.mean()/down*np.sqrt(252)) if down>0 else 0.,
        "max_dd_pct":float(dd.min()*100),"calmar":float(cagr/abs(dd.min())) if dd.min()<0 else None,
        "time_in_market_pct":float(daily.in_market.mean()*100),"worst_day_pct":float(r.min()*100),
        "worst_month_pct":float(monthly.min()),"worst_month":str(monthly.idxmin()),
        "yearly_returns_pct":yearly,"daily_observations":len(daily),
        "max_positions":int(daily.maximum_positions.max()),"minimum_cash":float(daily.cash.min()),
        "episodes":episodes}

def benchmark(market,weights,start,end,cost,initial=100000.):
    days=[d for d in market["SPY"].index if start<=d<=end]
    qty={s:initial*w/(1+cost/2)/float(market[s].at[days[0],"open"]) for s,w in weights.items()}
    cash=0.;prev=initial;rows=[]
    for i,day in enumerate(days):
        if i: cash+=sum(q*float(market[s].at[day,"dist"]) for s,q in qty.items())
        value=sum(q*float(market[s].at[day,"close"]) for s,q in qty.items())
        equity=cash+value-(value*cost/2 if day==days[-1] else 0.)
        rows.append({"day":day,"equity":equity,"daily_return":equity/prev-1,"cash":cash,"positions":len(qty),
            "maximum_positions":len(qty),"in_market":True,"gross_market_value":value})
        prev=equity
    return pd.DataFrame(rows)
