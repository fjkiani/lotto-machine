"""Capital-constrained open-to-open strategy, marked to actual daily closes.

Cash dividends credited for holdings carried across an ex-date. Yahoo's raw
quotes are already split-normalized, so split actions must not be applied twice.
Short proceeds remain segregated collateral, never extra spendable cash.
"""
import numpy as np
import pandas as pd
from round4_common import work_dir,ASSETS,select

def load_market():
    root=work_dir()
    f=pd.read_csv(root/"features.csv")
    market={s:g.set_index("day").sort_index() for s,g in f.groupby("symbol")}
    b=pd.read_csv(root/"raw/BIL.csv")
    b["day"]=pd.to_datetime(b.timestamp,utc=True).dt.strftime("%Y-%m-%d")
    bil=b.set_index("day").rename(columns={k:k.lower().replace(" ","_") for k in b.columns})
    return f,market,bil

def position_value(p,price):
    return p["notional"]+p["direction"]*p["qty"]*(price-p["entry_price"])

def portfolio(frame,market,bil,rule,hypothesis,cost,cash_mode="ZERO",
              start="2023-01-01",end="2026-11-27",initial=100000.):
    days=[d for d in market["SPY"].index if start<=d<=end]
    sig=frame[(frame.day>=start)&(frame.day<=end)].copy()
    mask,direction=select(sig,rule)
    sig=sig.loc[mask].copy();sig["direction"]=direction.loc[sig.index]
    h=rule["horizon"]
    # End-of-study wind-down: only known scheduled exits within the window.
    sig=sig[sig[f"exit_day_{h}"].notna()&(sig[f"exit_day_{h}"]<=end)].copy()
    candidates={d:g.assign(priority=g.ret1.abs()).sort_values(
        ["priority","symbol"],ascending=[False,True]) for d,g in sig.groupby("entry_day")}
    cash=initial;previous_equity=initial;positions=[];ledger=[];daily=[];fills=[]
    previous_day=None
    for day in days:
        before=[dict(p) for p in positions]
        if cash_mode=="BIL" and previous_day is not None:
            ix=bil.index.get_loc(day)
            if ix>0:
                cash*=float((bil.loc[day,"open"]+bil.loc[day,"dividends"])/bil.iloc[ix-1].close)
        # Only old holdings earn today's distribution or overnight borrow charge.
        for p in positions:
            distribution=p["direction"]*p["qty"]*float(market[p["symbol"]].loc[day,"dividends"])
            cash+=distribution;p["dividend_cash"]+=distribution
            if p["direction"]<0 and previous_day is not None:
                caldays=(pd.Timestamp(day)-pd.Timestamp(previous_day)).days
                charge=p["notional"]*.005*caldays/365.25
                cash-=charge;p["borrow_cash"]+=charge
        for p in list(positions):
            if p["exit_day"]!=day: continue
            px=float(market[p["symbol"]].loc[day,"open"])
            exit_fee=p["qty"]*px*cost/2
            cash+=position_value(p,px)-exit_fee
            pnl=p["direction"]*p["qty"]*(px-p["entry_price"])+p["dividend_cash"]-p["borrow_cash"]-p["entry_fee"]-exit_fee
            ledger.append({**p,"exit_price":px,"exit_fee":exit_fee,"net_pnl":pnl,
                "net_pct":100*pnl/p["notional"],
                "gross_pct":100*(pnl+p["entry_fee"]+exit_fee+p["borrow_cash"])/p["notional"],
                "hypothesis":hypothesis,"cost_bps":cost*10000,"cash_mode":cash_mode})
            positions.remove(p)
        if day in candidates:
            for _,r in candidates[day].iterrows():
                if len(positions)>=3: break
                if any(p["symbol"]==r.symbol for p in positions): continue
                equity_open=cash+sum(position_value(p,float(market[p["symbol"]].loc[day,"open"])) for p in positions)
                notional=min(.333*equity_open,cash/(1+cost/2))
                if notional<100.: continue
                price=float(market[r.symbol].loc[day,"open"])
                fee=notional*cost/2
                cash-=notional+fee
                p={"symbol":r.symbol,"direction":int(r.direction),"entry_day":day,
                    "signal_day":r.day,"exit_day":r[f"exit_day_{h}"],
                    "entry_price":price,"qty":notional/price,"notional":notional,
                    "entry_fee":fee,"dividend_cash":0.,"borrow_cash":0.,
                    "entry_equity":equity_open,"entry_weight":notional/equity_open,
                    "signal_ret1":float(r.ret1),"signal_vix":float(r.vix),
                    "signal_vix_ratio":float(r.vix_ratio)}
                positions.append(p)
                fills.append({"day":day,"symbol":r.symbol,"priority":float(abs(r.ret1)),
                    "notional":notional,"equity_before_entry":equity_open,"cash_after":cash,
                    "positions_after":len(positions)})
        if cash_mode=="BIL":
            cash*=float(bil.loc[day,"close"]/bil.loc[day,"open"])
        equity=cash+sum(position_value(p,float(market[p["symbol"]].loc[day,"close"])) for p in positions)
        gross=sum(p["qty"]*float(market[p["symbol"]].loc[day,"close"]) for p in positions)
        daily.append({"day":day,"equity":equity,"daily_return":equity/previous_equity-1,
            "cash":cash,"positions":len(positions),"gross_market_value":gross,
            "in_market":bool(before or positions),"hypothesis":hypothesis,
            "cost_bps":cost*10000,"cash_mode":cash_mode})
        previous_equity=equity;previous_day=day
    if positions: raise AssertionError("unliquidated positions at planned end")
    return pd.DataFrame(daily),pd.DataFrame(ledger),pd.DataFrame(fills)

def performance(daily,initial=100000.):
    r=daily.daily_return.to_numpy(float)
    years=(pd.Timestamp(daily.day.iloc[-1])-pd.Timestamp(daily.day.iloc[0])).days/365.25
    e=np.r_[initial,daily.equity.to_numpy(float)]
    dd=e/np.maximum.accumulate(e)-1
    std=np.std(r,ddof=1)
    down=np.sqrt(np.mean(np.minimum(r,0)**2))
    cagr=(e[-1]/initial)**(1/years)-1 if years>0 else 0.
    temp=daily.assign(year=daily.day.str[:4],month=daily.day.str[:7])
    yearly=temp.groupby("year").daily_return.apply(lambda x:float(np.prod(1+x)-1)*100).to_dict()
    monthly=temp.groupby("month").daily_return.apply(lambda x:float(np.prod(1+x)-1)*100)
    return {"total_return_pct":100*(e[-1]/initial-1),"ending_equity":float(e[-1]),
      "sharpe":float(np.mean(r)/std*np.sqrt(252)) if std>0 else 0.,
      "sortino":float(np.mean(r)/down*np.sqrt(252)) if down>0 else 0.,
      "cagr_pct":float(cagr*100),"max_dd_pct":float(dd.min()*100),
      "calmar":float(cagr/abs(dd.min())) if dd.min()<0 else None,
      "time_in_market_pct":float(daily.in_market.mean()*100),
      "worst_day_pct":float(r.min()*100),"worst_month_pct":float(monthly.min()),
      "worst_month":str(monthly.idxmin()),"yearly_returns_pct":yearly,
      "daily_observations":len(daily),"max_positions":int(daily.positions.max()),
      "minimum_cash":float(daily.cash.min()),
      "exposure_cap_definition":"33.3% of contemporaneous equity at entry; no forced rebalancing of subsequent price drift"}

def benchmark(market,weights,name,cost,start="2023-01-01",end="2026-11-27",initial=100000.):
    days=[d for d in market["SPY"].index if start<=d<=end]
    cash=0.;positions={}
    for sym,w in weights.items():
        notional=initial*w/(1+cost/2)
        positions[sym]=notional/float(market[sym].loc[days[0],"open"])
    prev=initial;rows=[]
    for i,day in enumerate(days):
        if i:
            cash+=sum(qty*float(market[sym].loc[day,"dividends"]) for sym,qty in positions.items())
        equity=cash+sum(qty*float(market[sym].loc[day,"close"]) for sym,qty in positions.items())
        if day==days[-1]:
            equity-=cost/2*sum(qty*float(market[sym].loc[day,"close"]) for sym,qty in positions.items())
        rows.append({"day":day,"equity":equity,"daily_return":equity/prev-1,
                     "in_market":True,"positions":len(positions),"cash":cash,"hypothesis":name,
                     "cost_bps":cost*10000,"cash_mode":"DIVIDEND_CASH_ZERO"})
        prev=equity
    return pd.DataFrame(rows)
