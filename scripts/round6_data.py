"""Two-stage downloads: never retrieve later dates before the sealed freeze."""
import time
import pandas as pd
from round6_common import ASSETS,SYMBOLS,work_dir,dump,sha,stamp,verify_freeze,CONTRACT

def build(stage):
    root=work_dir();bars={}
    for sym in SYMBOLS:
        name=sym.replace("^","")
        paths=[root/"raw_discovery"/f"{name}.csv"]
        if stage=="evaluation": paths.append(root/"raw_holdout"/f"{name}.csv")
        parts=[pd.read_csv(p) for p in paths]
        b=pd.concat(parts,ignore_index=True)
        b["day"]=pd.to_datetime(b.timestamp,utc=True).dt.strftime("%Y-%m-%d")
        assert not b.day.duplicated().any(),sym
        b=b.rename(columns={k:k.lower().replace(" ","_") for k in b.columns}).set_index("day").sort_index()
        b["dist"]=b.get("dividends",0.)+b.get("capital_gains",0.)
        bars[name]=b
    calendar=bars["SPY"].index
    for sym in (*ASSETS,"IEF","SHY"):
        assert calendar.isin(bars[sym].index).all(),f"Missing ETF sessions {sym}"
    credit=bars["HYG"].close.reindex(calendar)/bars["IEF"].close.reindex(calendar)
    credit20=(credit/credit.shift(20)-1)*100
    rate=bars["IEF"].close.reindex(calendar);rate20=(rate/rate.shift(20)-1)*100
    frames=[]
    for sym in ASSETS:
        b=bars[sym].reindex(calendar).copy();b["symbol"]=sym
        b["ret1"]=b.close.pct_change()*100;b["ret5"]=(b.close/b.close.shift(5)-1)*100
        b["sma20"]=b.close.rolling(20).mean();b["sma50"]=b.close.rolling(50).mean()
        b["vix"]=bars["VIX"].close.reindex(calendar);b["vix3m"]=bars["VIX3M"].close.reindex(calendar)
        b["vix_ratio"]=b.vix/b.vix3m;b["credit20"]=credit20;b["rate20"]=rate20
        b["gap_signal"]=(b.open/b.close.shift(1)-1)*100
        b["feature_asof"]=pd.to_datetime(b.index).tz_localize("America/New_York")+pd.Timedelta(hours=16,minutes=30)
        frames.append(b.reset_index())
    f=pd.concat(frames,ignore_index=True)
    if stage=="discovery": assert f.day.max()<"2017-01-01"
    f.to_csv(root/f"features_{stage}.csv",index=False)
    cash=bars["SHY"].reindex(calendar).copy()
    bil=bars["BIL"].reindex(calendar);use=bil.open.notna()
    cash.loc[use]=bil.loc[use];cash["cash_symbol"]="SHY";cash.loc[use,"cash_symbol"]="BIL"
    cash.reset_index().to_csv(root/f"cash_{stage}.csv",index=False)
    scored=f[f.day>=(CONTRACT["discovery_start"] if stage=="discovery" else CONTRACT["evaluation_start"])]
    coverage={"stage":stage,"rows":len(f),"max_day":f.day.max(),"scored_sessions":scored.day.nunique(),
        "missing_credit_rate_rows":int(scored[["credit20","rate20"]].isna().any(axis=1).sum()),
        "missing_vix_term_rows":int(scored[["vix","vix3m"]].isna().any(axis=1).sum()),
        "feature_sha256":sha(root/f"features_{stage}.csv")}
    assert coverage["missing_credit_rate_rows"]==coverage["missing_vix_term_rows"]==0,coverage
    dump(root/f"coverage_{stage}.json",coverage)
    return coverage

def run(stage="discovery",reuse=False):
    assert stage in ["discovery","evaluation"]
    root=work_dir();before=None
    if stage=="evaluation": _,before=verify_freeze()
    raw=root/("raw_discovery" if stage=="discovery" else "raw_holdout")
    raw.mkdir(parents=True,exist_ok=True)
    begin,end=("2006-01-01","2017-01-01") if stage=="discovery" else ("2017-01-01","2026-11-28")
    rows=[];started=stamp()
    for sym in SYMBOLS:
        path=raw/f"{sym.replace('^','')}.csv";t=time.monotonic()
        if not(reuse and path.exists()):
            import yfinance as yf
            q=yf.Ticker(sym).history(start=begin,end=end,auto_adjust=False,actions=True,raise_errors=True)
            if q.empty: raise ValueError(f"Empty {sym}, {stage}")
            q.index.name="timestamp";q.reset_index().to_csv(path,index=False)
        q=pd.read_csv(path);days=pd.to_datetime(q.timestamp,utc=True).dt.strftime("%Y-%m-%d")
        assert days.min()>=begin and days.max()<end and not days.duplicated().any()
        assert (q.Open.gt(0)&q.Close.gt(0)&q.High.ge(q[["Open","Close","Low"]].max(axis=1))&
                q.Low.le(q[["Open","Close","High"]].min(axis=1))).all(),sym
        rows.append({"symbol":sym,"rows":len(q),"first":days.min(),"last":days.max(),
            "sha256":sha(path),"seconds":time.monotonic()-t})
    dump(root/f"download_{stage}.json",{"stage":stage,"started_at_utc":started,"finished_at_utc":stamp(),
        "freeze_sha256_required_before_download":before,"source":"Yahoo Finance via yfinance, current revised history","series":rows})
    coverage=build(stage);print(coverage)
    return coverage

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser();p.add_argument("--stage",choices=["discovery","evaluation"],default="discovery")
    p.add_argument("--reuse",action="store_true");a=p.parse_args();run(a.stage,a.reuse)
