"""Portable Round 6 specification; importing creates no directories."""
from pathlib import Path
import os,json,hashlib
import numpy as np
import pandas as pd

OLD=("SPY","QQQ","IWM","DIA","SMH","XLF","XLE","TLT")
NEW=("XLK","XLV","XLI","XLY","XLP","XLU","EEM","GLD")
ASSETS=OLD+NEW
SYMBOLS=ASSETS+("HYG","IEF","^VIX","^VIX3M","BIL","SHY")
UNIVERSES={"OLD_8":OLD,"NEW_8":NEW,"ALL_16":ASSETS}
HYPOTHESES=("R6_H1_CreditRateGated_VolScaled_24h",
            "R6_H2_PostPanic_Intraday_OpenToClose",
            "R6_H3_PostPanic")
SOURCE_COMMIT="28812f8d0d3fdcf08aca67596ffcf55b239f06f3"
STRESS=.00082
CONTRACT={"schema":"round6_contract/v1","hypotheses":list(HYPOTHESES),
    "confirmatory_universe":"ALL_16","m":3,"diagnostic_universes":["OLD_8","NEW_8"],
    "credit_floors_pct":[-4.,-2.,0.],"rate_floors_pct":[-3.,-1.5,0.],
    "gap_floors_pct":[None,-2.,-1.],"discovery_start":"2008-01-02","discovery_end":"2016-12-31",
    "evaluation_start":"2017-01-01","evaluation_end":"2026-11-27",
    "primary_outcome":"R_d = sum realized net_PnL of trades entered d / account equity immediately before first entry d; equals sum entry-notional weights times net trade returns.",
    "objective":"mean capital-weighted R_d minus 0.5*max-HAC-SE, ZERO cash 2x stress, >=50 entry days",
    "tie_break":"objective within 1e-12: permissive credit then rate floor; gap off,-2,-1; overnight before first_up; candidate ID",
    "fallback":"if no >=50-day candidate, most entry days then same objective/ties; flag insufficient discovery",
    "sizing":"0.3333*min(1,22/VIX_signal), three slots, cash constrained including fees",
    "gap_timing":"signal-day Open[t]/Close[t-1]-1 only",
    "h3_trigger":"same panic trigger as H2; credit/rate/gap selected only in discovery",
    "bootstrap":{"n":9999,"seed":441,"weights":"null-centered Rademacher by entry day"},
    "hac":{"lags":[0,5,20],"selection":"maximum Bartlett/Newey-West SE on event-day sequence"},
    "prior_exposure":"2018-2026 already examined under earlier rules; structural motivation is outcome-informed. Within-run freeze is not independent prospective validation.",
    "source_base_commit":SOURCE_COMMIT}

def work_dir(): return Path(os.environ.get("R6_WORK_DIR","artifacts/round6_work")).resolve()
def convert(x):
    if isinstance(x,np.generic): return x.item()
    if isinstance(x,(pd.Timestamp,Path)): return str(x)
    raise TypeError(type(x).__name__)
def dump(path,obj):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,indent=2,allow_nan=False,default=convert))
def load(path): return json.loads(Path(path).read_text())
def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def stamp(): return pd.Timestamp.now(tz="UTC").isoformat()
def verify_freeze():
    root=work_dir();h=sha(root/"freeze_round6.json")
    assert (root/"freeze_round6.sha256").read_text().strip()==h
    f=load(root/"freeze_round6.json")
    assert f["contract"]==CONTRACT
    return f,h

def candidates():
    rows=[]
    for hi,name in enumerate(HYPOTHESES):
        for credit in CONTRACT["credit_floors_pct"]:
            for rate in CONTRACT["rate_floors_pct"]:
                gaps=[None] if hi==0 else CONTRACT["gap_floors_pct"]
                for gap in gaps:
                    variants=["24h"] if hi==0 else (["intraday"] if hi==1 else ["overnight","first_up"])
                    for variant in variants:
                        rows.append({"hypothesis":name,"credit_floor":credit,"rate_floor":rate,
                            "gap_floor":gap,"variant":variant,"sizing":"inverse_vix",
                            "candidate_id":f"C{len(rows):03d}"})
    assert len(rows)==90
    return rows
