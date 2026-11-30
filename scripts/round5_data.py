"""Historical OHLC/distribution retrieval and past-only features, no discovery."""
import time
import pandas as pd
from round5_common import ASSETS,work_dir,dump,sha

def run(reuse=False):
    root=work_dir();raw=root/"raw";raw.mkdir(parents=True,exist_ok=True)
    rows=[]
    for sym in (*ASSETS,"^VIX","^VIX3M","BIL","SHY"):
        path=raw/f"{sym.replace('^','')}.csv";t=time.monotonic()
        if not(reuse and path.exists()):
            import yfinance as yf
            b=yf.Ticker(sym).history(start="2006-01-01",end="2026-11-28",interval="1d",
                auto_adjust=False,actions=True,raise_errors=True)
            if b.empty: raise ValueError(f"{sym}: empty download")
            b.index.name="timestamp";b.reset_index().to_csv(path,index=False)
        b=pd.read_csv(path);b["day"]=pd.to_datetime(b.timestamp,utc=True).dt.strftime("%Y-%m-%d")
        assert not b.day.duplicated().any()
        assert (b.Open.gt(0)&b.Close.gt(0)).all()
        rows.append({"symbol":sym,"rows":len(b),"first":b.day.min(),"last":b.day.max(),
                     "sha256":sha(path),"seconds":time.monotonic()-t})
        print(rows[-1],flush=True)
    dump(root/"download_manifest.json",{"source":"Yahoo Finance via yfinance; current vendor snapshot, not vintage history","series":rows})
    bars={}
    for sym in (*ASSETS,"VIX","VIX3M","BIL","SHY"):
        b=pd.read_csv(raw/f"{sym}.csv")
        b["day"]=pd.to_datetime(b.timestamp,utc=True).dt.strftime("%Y-%m-%d")
        b=b.rename(columns={k:k.lower().replace(" ","_") for k in b.columns}).set_index("day").sort_index()
        bars[sym]=b
    calendar=bars["SPY"].index
    for sym in (*ASSETS,"SHY"):
        assert calendar.isin(bars[sym].index).all(),f"Missing ETF sessions: {sym}"
    cash=bars["SHY"].reindex(calendar).copy()
    bil=bars["BIL"].reindex(calendar)
    use=bil.open.notna()
    cash.loc[use]=bil.loc[use]
    cash["cash_symbol"]="SHY";cash.loc[use,"cash_symbol"]="BIL"
    assert cash.open.notna().all()
    cash.reset_index().to_csv(root/"cash_proxy.csv",index=False)
    frames=[]
    for sym in ASSETS:
        b=bars[sym].reindex(calendar).copy();b["symbol"]=sym
        b["ret1"]=b.close.pct_change()*100;b["ret5"]=(b.close/b.close.shift(5)-1)*100
        b["sma20"]=b.close.rolling(20).mean();b["sma50"]=b.close.rolling(50).mean()
        b["vix"]=bars["VIX"].close.reindex(calendar)
        b["vix3m"]=bars["VIX3M"].close.reindex(calendar);b["vix_ratio"]=b.vix/b.vix3m
        dates=pd.Series(calendar,index=calendar)
        b["entry_day"]=dates.shift(-1);b["exit_day_1"]=dates.shift(-2)
        b["feature_asof"]=pd.to_datetime(b.index).tz_localize("America/New_York")+pd.Timedelta(hours=16,minutes=30)
        frames.append(b.reset_index())
    features=pd.concat(frames,ignore_index=True)
    features.to_csv(root/"features.csv",index=False)
    coverage={"rows":len(features),"first":features.day.min(),"last":features.day.max(),
        "vix3m_first_raw":bars["VIX3M"].index.min(),
        "missing_h1_term_rows_2008_onward":int(features.loc[features.day>="2008-01-02","vix_ratio"].isna().sum()),
        "cash_proxy_first_BIL":bars["BIL"].index.min(),"no_forward_fill":True,
        "prices":"Yahoo split-normalized, dividend-unadjusted OHLC; cash distributions handled separately; split actions not applied twice.",
        "raw_bytes":sum(p.stat().st_size for p in raw.glob("*.csv"))}
    dump(root/"coverage.json",coverage);print(coverage)
    return coverage

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser();p.add_argument("--reuse-market-data",action="store_true")
    run(p.parse_args().reuse_market_data)
