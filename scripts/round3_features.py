import os
"""Worker 2: point-in-time features and next-open, fixed-horizon return labels.

Prices are raw tradable ETF prices. No dividend/borrow financing is included;
this is an equity-return screen, not an options P&L backtest.
"""
from pathlib import Path
import json
import shutil
import numpy as np
import pandas as pd

ROOT=Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))
LOCAL=Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))

def read_bars(symbol, interval):
    x=pd.read_csv(ROOT/f"{symbol}_{interval}.csv")
    x["timestamp"]=pd.to_datetime(x.timestamp,utc=True).dt.tz_convert("America/New_York")
    x=x.rename(columns={c:c.lower().replace(" ","_") for c in x.columns})
    x=x.sort_values("timestamp").drop_duplicates("timestamp")
    ok=(x.open>0)&(x.close>0)&(x.high>=x[["open","close","low"]].max(axis=1))&(
        x.low<=x[["open","close","high"]].min(axis=1))
    if not ok.all():
        raise ValueError(f"{symbol}/{interval} invalid OHLC rows {int((~ok).sum())}")
    x["day"]=x.timestamp.dt.strftime("%Y-%m-%d")
    return x.reset_index(drop=True)

def build():
    vix=read_bars("VIX","1d").set_index("day").close
    frames=[]; coverage=[]
    for sym in ["SPY","QQQ","IWM"]:
        for iv, horizons in [("1d",[1,5]),("1h",[1,4])]:
            b=read_bars(sym,iv)
            if iv=="1h":
                b=b[(b.timestamp.dt.hour>=9)&(b.timestamp.dt.hour<16)].reset_index(drop=True)
            b["symbol"]=sym; b["interval"]=iv
            b["ret1"]=b.close.pct_change()*100
            b["ret5"]=(b.close/b.close.shift(5)-1)*100
            b["sma20"]=b.close.rolling(20,min_periods=20).mean()
            b["sma50"]=b.close.rolling(50,min_periods=50).mean()
            b["prior20high"]=b.high.shift(1).rolling(20,min_periods=20).max()
            b["volume_ratio"]=b.volume/b.volume.shift(1).rolling(20,min_periods=20).mean()
            if iv=="1d":
                b["feature_asof"]=b.timestamp.dt.normalize()+pd.Timedelta(hours=16,minutes=15)
                b["vix"]=b.day.map(vix)
                b["vix_asof_day"]=b.day
            else:
                b["feature_asof"]=b.timestamp+pd.Timedelta(hours=1)
                # yfinance's final regular-session bar is 15:30..16:00.
                last=b.timestamp.dt.hour==15
                b.loc[last,"feature_asof"]=b.loc[last,"timestamp"]+pd.Timedelta(minutes=30)
                daymap={day:vix.loc[vix.index<day].index[-1] for day in b.day.unique()
                        if len(vix.loc[vix.index<day])}
                b["vix_asof_day"]=b.day.map(daymap)
                b["vix"]=b.vix_asof_day.map(vix)
            b["regime"]=np.select([b.vix<16,b.vix<=22,b.vix>22],["LOW","MID","HIGH"],default="MISSING")
            b["downtrend"]=(b.sma20<b.sma50)&(b.ret5<0)
            b["entry_timestamp"]=b.timestamp.shift(-1)
            b["entry_open"]=b.open.shift(-1)
            b["entry_day"]=b.entry_timestamp.dt.strftime("%Y-%m-%d")
            for h in horizons:
                name=f"{h}{'d' if iv=='1d' else 'h'}"
                b[f"exit_{name}"]=b.timestamp.shift(-(h+1))
                b[f"fwd_{name}"]=(b.open.shift(-(h+1))/b.entry_open-1)*100
                if iv=="1h":
                    same=(b.entry_timestamp.dt.date==b[f"exit_{name}"].dt.date)&(
                        b.timestamp.dt.date==b.entry_timestamp.dt.date)
                    exact=(b[f"exit_{name}"]-b.entry_timestamp)==pd.Timedelta(hours=h)
                    b.loc[~(same&exact),f"fwd_{name}"]=np.nan
            b=b[(b.day>="2022-01-01")&(b.day<"2026-11-30")].copy()
            b["partition"]=np.where(b.day<"2023-01-01","DEVELOPMENT","EVALUATION")
            keep=b.entry_timestamp.notna()&b.vix.notna()&b.sma50.notna()
            b=b.loc[keep].copy()
            if not (b.entry_timestamp>b.feature_asof).all():
                # At intraday exact bar boundary, feature close precedes next open
                # conceptually; allow equality, never future features.
                if not (b.entry_timestamp>=b.feature_asof).all():
                    raise AssertionError("entry before feature availability")
            frames.append(b)
            coverage.append({"symbol":sym,"interval":iv,"rows":len(b),
                             "first":b.day.min(),"last":b.day.max(),
                             "days_by_regime":b.groupby("regime").day.nunique().to_dict()})
    all_data=pd.concat(frames,ignore_index=True)
    all_data.to_csv(LOCAL/"features_forward_returns.csv",index=False)
    shutil.copyfile(LOCAL/"features_forward_returns.csv",ROOT/"features_forward_returns.csv")
    (ROOT/"feature_coverage.json").write_text(json.dumps(coverage,indent=2))
    print("FEATURE_ROWS",len(all_data))
    print(json.dumps(coverage,indent=2))
    return all_data

if __name__=="__main__":
    build()
