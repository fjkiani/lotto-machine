"""Portable Round 4 configuration. Importing any module creates no files."""
from pathlib import Path
import os
import json
import hashlib
import numpy as np
import pandas as pd

ASSETS=("SPY","QQQ","IWM","DIA","SMH","XLF","XLE","TLT")
HYPOTHESES=("H1_Capitulation_Long_1d","H2_Capitulation_Long_5d","H3_HighVIX_MeanRev_1d")
SOURCE_COMMIT="752d589"
STRESS=.00082

def work_dir():
    return Path(os.environ.get("R4_WORK_DIR","artifacts/round4_work")).resolve()

def dump(path,obj):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,indent=2,allow_nan=False,default=convert))

def convert(obj):
    if isinstance(obj,np.generic): return obj.item()
    if isinstance(obj,(pd.Timestamp,Path)): return str(obj)
    raise TypeError(type(obj).__name__)

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def load(path):
    return json.loads(Path(path).read_text())

def select(frame,rule):
    mask=frame.vix.gt(22)
    if rule["backwardation"]:
        mask &= frame.vix_ratio.gt(1.0)
    if rule["family"]=="capitulation":
        mask &= frame.sma20.lt(frame.sma50)&frame.ret5.lt(0)&frame.ret1.lt(0)
        direction=pd.Series(1,index=frame.index)
    else:
        mask &= frame.ret1.abs().ge(rule["threshold_pct"])
        if rule["legs"]=="LONG": mask &= frame.ret1.lt(0)
        direction=-np.sign(frame.ret1)
    return mask.fillna(False),direction

def candidate_trades(frame,rule):
    """All eligible, nonoverlapping per-symbol signals; no portfolio inference."""
    h=rule["horizon"]
    mask,direction=select(frame,rule)
    subset=frame.loc[mask&frame[f"gross_long_{h}"].notna()].copy()
    subset["direction"]=direction.loc[subset.index]
    keep=[]
    for sym,g in subset.groupby("symbol"):
        exit_day=None
        for i,r in g.sort_values("entry_day").iterrows():
            if exit_day is None or r.entry_day>=exit_day:
                keep.append(i);exit_day=r[f"exit_day_{h}"]
    subset=subset.loc[keep].copy()
    subset["exit_day"]=subset[f"exit_day_{h}"]
    subset["gross_pct"]=subset.direction*subset[f"gross_long_{h}"]
    days=(pd.to_datetime(subset.exit_day)-pd.to_datetime(subset.entry_day)).dt.days
    subset["borrow_pct"]=np.where(subset.direction.lt(0),.5*days/365.25,0.)
    subset["net_stress_pct"]=subset.gross_pct-.082-subset.borrow_pct
    return subset
