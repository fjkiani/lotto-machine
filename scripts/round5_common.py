"""Locked Round 5 contract and portable shared helpers; no import side effects."""
from pathlib import Path
import os
import json
import hashlib
import numpy as np
import pandas as pd

OLD=("SPY","QQQ","IWM","DIA","SMH","XLF","XLE","TLT")
NEW=("XLK","XLV","XLI","XLY","XLP","XLU","EEM","GLD")
ASSETS=OLD+NEW
HYPOTHESES=("H1_Capitulation_Long_1d","H3_HighVIX_MeanRev_1d")
RULES={HYPOTHESES[0]:{"family":"capitulation","horizon":1,"backwardation":True},
       HYPOTHESES[1]:{"family":"mean_reversion","horizon":1,"backwardation":False,
                      "threshold_pct":1.5,"legs":"LONG"}}
STRATA={
    "OLD_CRISIS":{"assets":list(OLD),"start":"2008-01-02","end":"2016-12-31"},
    "NEW_CRISIS":{"assets":list(NEW),"start":"2008-01-02","end":"2016-12-31"},
    "NEW_RECENT":{"assets":list(NEW),"start":"2023-01-01","end":"2026-11-27"}}
UNIFIED={**STRATA,
    "ALL_CRISIS":{"assets":list(ASSETS),"start":"2008-01-02","end":"2016-12-31"},
    "ALL_FULL":{"assets":list(ASSETS),"start":"2008-01-02","end":"2026-11-27"}}
STRESS=.00082
SOURCE_COMMIT="1f84a86bac3f62cea73fb9a90d93f4d55c1d663d"

def work_dir():
    return Path(os.environ.get("R5_WORK_DIR","artifacts/round5_work")).resolve()

def convert(x):
    if isinstance(x,np.generic): return x.item()
    if isinstance(x,(Path,pd.Timestamp)): return str(x)
    raise TypeError(type(x).__name__)

def dump(path,obj):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,indent=2,allow_nan=False,default=convert))

def load(path): return json.loads(Path(path).read_text())
def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def select(frame,rule):
    mask=frame.vix.gt(22)
    if rule["backwardation"]: mask &= frame.vix_ratio.gt(1)
    if rule["family"]=="capitulation":
        mask &= frame.sma20.lt(frame.sma50)&frame.ret5.lt(0)&frame.ret1.lt(0)
    else: mask &= frame.ret1.le(-1.5)
    return mask.fillna(False)

def seal(prior_freeze=None):
    root=work_dir()
    if prior_freeze:
        previous=load(prior_freeze)
        assert {h:previous["rules"][h] for h in HYPOTHESES}==RULES
    contract={"schema":"round5_lock/v1","sealed_at_utc":pd.Timestamp.now(tz="UTC").isoformat(),
        "source_base_commit":SOURCE_COMMIT,"rules":RULES,"m_per_stratum":2,
        "strata":STRATA,"unified_books":UNIFIED,"discovery_or_tuning_permitted":False,
        "primary_inference":"Executed ZERO-cash 1xSTRESS trade percentages; entry-day cluster means; max(HAC,wild) p; Holm and Bonferroni m=2 separately in each requested stratum.",
        "overall_inference":"Also Holm-correct all six hypothesis-by-stratum tests; an overall selected-holdout PROVEN claim requires this global6 check in addition to requested per-stratum gates.",
        "requested_gates":["p_holm_m2 < .05","exp_1x > 0","exp_2x > 0","day_jk_1x_min > 0","entry_days >= 50"],
        "unified_priority":"H1 first descending abs(ret1), then H3 descending abs(ret1), symbol ascending ties; duplicate symbols belong to H1.",
        "holdout_status":{"OLD_CRISIS":"New evaluation period relative to Round 3/4, per user provenance.",
            "NEW_CRISIS":"New assets and period relative to Round 3/4, per user provenance.",
            "NEW_RECENT":"New asset series, but shared dates and correlated market shocks previously observed; not independent temporal replication.",
            "ALL_FULL":"Descriptive only; includes Round 4 discovery and previously evaluated dates."},
        "limits":"Dropping H2 is outcome-informed family selection. No threshold/leg/horizon changes. Historical novelty does not establish prospective performance. No claim of external preregistration.",
        "coverage_policy":"No VIX3M backfill or proxy. H1 can trade only dates with actual VIX3M. BIL when available; SHY fallback only before BIL inception. No forward fill.",
        "conventions":"Separate $100k books, 3 risky slots, .333 entry cap, fractional shares, no rebalance; BIL frictionless sensitivity. Deterministic scheduled-exit wind-down; signal days must be within each evaluation window.",
        "market_observation_end":"2026-11-27"}
    fp=root/"lock.json"
    if fp.exists():
        old=load(fp)
        for k in ["rules","strata","unified_books","primary_inference","overall_inference"]:
            assert old[k]==contract[k]
        return old
    dump(fp,contract)
    dump(root/"lock_attestation.json",{"sha256":sha(fp),"prior_round4_freeze_sha256":sha(prior_freeze) if prior_freeze else None})
    return contract
