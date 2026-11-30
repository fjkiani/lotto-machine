"""Worker 2: real daily market data, chronological features and purged labels."""
import time
import pandas as pd
import numpy as np
from round4_common import ASSETS,work_dir,dump,load,sha

def run(reuse=False):
    root=work_dir();root.mkdir(parents=True,exist_ok=True)
    raw=root/"raw";raw.mkdir(exist_ok=True)
    manifest=[]
    for sym in (*ASSETS,"^VIX","^VIX3M","BIL"):
        fp=raw/f"{sym.replace('^','')}.csv"
        started=time.monotonic()
        if not (reuse and fp.exists()):
            import yfinance as yf
            b=yf.Ticker(sym).history(start="2017-01-01",end="2026-11-28",
                interval="1d",auto_adjust=False,actions=True,raise_errors=True)
            if b.empty: raise ValueError(f"{sym}: empty market history")
            b.index.name="timestamp"
            b.reset_index().to_csv(fp,index=False)
        b=pd.read_csv(fp)
        b["day"]=pd.to_datetime(b.timestamp,utc=True).dt.strftime("%Y-%m-%d")
        if b.day.duplicated().any(): raise ValueError(f"{sym}: duplicate dates")
        invalid=(b.Open<=0)|(b.Close<=0)|(b.High<b[["Open","Close","Low"]].max(axis=1))|(
            b.Low>b[["Open","Close","High"]].min(axis=1))
        if invalid.any(): raise ValueError(f"{sym}: invalid OHLC")
        manifest.append({"symbol":sym,"rows":len(b),"first":b.day.min(),"last":b.day.max(),
            "sha256":sha(fp),"seconds":round(time.monotonic()-started,3),"source":"Yahoo Finance via yfinance"})
        print(manifest[-1],flush=True)
    dump(root/"download_manifest.json",manifest)
    bars={}
    for sym in (*ASSETS,"VIX","VIX3M","BIL"):
        b=pd.read_csv(raw/f"{sym}.csv")
        b["day"]=pd.to_datetime(b.timestamp,utc=True).dt.strftime("%Y-%m-%d")
        b=b.rename(columns={k:k.lower().replace(" ","_") for k in b.columns})
        b["dividends"]=b.get("dividends",0.)
        bars[sym]=b.sort_values("day").set_index("day")
    calendar=bars["SPY"].index
    for sym in (*ASSETS,"BIL"):
        if not calendar.isin(bars[sym].index).all(): raise ValueError(f"missing ETF session {sym}")
    frames=[]
    for sym in ASSETS:
        b=bars[sym].reindex(calendar).copy()
        b["symbol"]=sym
        b["ret1"]=b.close.pct_change()*100
        b["ret5"]=(b.close/b.close.shift(5)-1)*100
        b["sma20"]=b.close.rolling(20).mean()
        b["sma50"]=b.close.rolling(50).mean()
        b["vix"]=bars["VIX"].close.reindex(calendar)
        b["vix3m"]=bars["VIX3M"].close.reindex(calendar)
        b["vix_ratio"]=b.vix/b.vix3m
        dates=pd.Series(calendar,index=calendar)
        b["entry_day"]=dates.shift(-1)
        b["entry_open"]=b.open.shift(-1)
        for h in [1,5]:
            b[f"exit_day_{h}"]=dates.shift(-(h+1))
            # Dividends on ex-dates strictly after entry, through exit, inclusive.
            dividends=sum(b.dividends.shift(-k) for k in range(2,h+2))
            b[f"gross_long_{h}"]=(b.open.shift(-(h+1))+dividends-b.entry_open)/b.entry_open*100
        b=b.reset_index()
        b=b[(b.day>="2018-01-01")&(b.day<="2026-11-27")].copy()
        b["partition"]=np.where(b.day<="2022-12-31","DISCOVERY","EVALUATION")
        b["feature_asof"]=pd.to_datetime(b.day).dt.tz_localize("America/New_York")+pd.Timedelta(hours=16,minutes=30)
        frames.append(b)
    full=pd.concat(frames,ignore_index=True)
    full.to_csv(root/"features.csv",index=False)
    discovery=full[full.partition=="DISCOVERY"].copy()
    # Purge labels that could see 2023 even if their signals originated in 2022.
    for h in [1,5]:
        discovery.loc[discovery[f"exit_day_{h}"]>"2022-12-31",f"gross_long_{h}"]=np.nan
    discovery.to_csv(root/"discovery_only.csv",index=False)
    coverage={"rows":len(full),"discovery_rows":len(discovery),
        "dates_by_partition":full.groupby("partition").day.nunique().to_dict(),
        "vix_missing_signal_rows":int(full.vix.isna().sum()),
        "term_structure_missing_signal_rows":int(full.vix_ratio.isna().sum()),
        "purging":"Discovery labels whose exits exceed 2022-12-31 set to missing.",
        "prices":"Yahoo split-normalized, dividend-unadjusted open/close; cash ex-date dividends included in trading P&L. Split actions are NOT applied twice.",
        "last_market_day":full.day.max()}
    dump(root/"data_coverage.json",coverage)
    print(coverage)

if __name__=="__main__":
    run()
