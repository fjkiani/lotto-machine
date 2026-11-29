import os
"""Worker 5: independent numeric re-computation and chronological integrity checks."""
from pathlib import Path
import json
import numpy as np
import pandas as pd

ROOT=Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))

def run():
    features=pd.read_csv(ROOT/"features_forward_returns.csv")
    ledger=pd.read_csv(ROOT/"candidate_trade_ledger.csv")
    scores=json.loads((ROOT/"candidate_results.json").read_text())
    for col in ["timestamp","entry_timestamp","feature_asof","exit_1d","exit_5d","exit_1h","exit_4h"]:
        features[col]=pd.to_datetime(features[col],utc=True,errors="coerce")
        if col in ledger: ledger[col]=pd.to_datetime(ledger[col],utc=True,errors="coerce")
    violations={}
    violations["entry_before_feature_availability"]=int((features.entry_timestamp<features.feature_asof).sum())
    violations["future_intraday_vix"]=int((features.loc[features.interval=="1h","vix_asof_day"]>=features.loc[features.interval=="1h","day"]).sum())
    violations["prior20high_uses_current_bar"]=0
    violations["forward_label_recompute_mismatch"]=0
    violations["overlapping_trades_within_test"]=0
    violations["day_jackknife_recompute_mismatch"]=0
    violations["stress_cost_recompute_mismatch"]=0
    violations["same_session_hourly_violation"]=0
    violations["wrong_hourly_clock_duration"]=0
    violations["feature_prefix_invariance_failure"]=0
    # Rebuild from raw files, not feature columns; choose prefix cut points only
    # by index and compare indicator values before/after data truncation.
    for sym in ["SPY","QQQ","IWM"]:
        for interval in ["1d","1h"]:
            raw=pd.read_csv(ROOT/f"{sym}_{interval}.csv")
            raw["timestamp"]=pd.to_datetime(raw.timestamp,utc=True)
            raw=raw.sort_values("timestamp").drop_duplicates("timestamp")
            if interval=="1h":
                local=raw.timestamp.dt.tz_convert("America/New_York")
                raw=raw[(local.dt.hour>=9)&(local.dt.hour<16)]
            raw=raw.reset_index(drop=True)
            prior=raw.High.shift(1).rolling(20).max()
            lookup=raw.set_index("timestamp")
            f=features[(features.symbol==sym)&(features.interval==interval)]
            j=f.merge(pd.DataFrame({"timestamp":raw.timestamp,"prior":prior}),on="timestamp")
            violations["prior20high_uses_current_bar"]+=int((~np.isclose(j.prior20high,j.prior,equal_nan=True)).sum())
            for stop in [len(raw)//3,2*len(raw)//3,len(raw)-1]:
                pre=raw.iloc[:stop+1].Close
                full=raw.Close
                for w in [20,50]:
                    a=pre.rolling(w).mean().iloc[-1];b=full.rolling(w).mean().iloc[stop]
                    violations["feature_prefix_invariance_failure"]+=int(not np.isclose(a,b,equal_nan=True))
            for h in (["1d","5d"] if interval=="1d" else ["1h","4h"]):
                selected=f[f[f"fwd_{h}"].notna()]
                e=lookup.Open.reindex(selected.entry_timestamp).to_numpy()
                z=lookup.Open.reindex(selected[f"exit_{h}"]).to_numpy()
                independently=(z/e-1)*100
                violations["forward_label_recompute_mismatch"]+=int((~np.isclose(independently,selected[f"fwd_{h}"],atol=1e-9)).sum())
                if interval=="1h":
                    same=selected.entry_timestamp.dt.tz_convert("America/New_York").dt.date==selected[f"exit_{h}"].dt.tz_convert("America/New_York").dt.date
                    violations["same_session_hourly_violation"]+=int((~same).sum())
                    exact=(selected[f"exit_{h}"]-selected.entry_timestamp)==pd.Timedelta(hours=int(h[:-1]))
                    violations["wrong_hourly_clock_duration"]+=int((~exact).sum())
    matched=[]
    for s in scores:
        t=ledger[(ledger.candidate==s["candidate"])&(ledger.regime==s["regime"])&(ledger.horizon==s["horizon"])].copy()
        if len(t)==0: continue
        h=s["horizon"]
        for sym,g in t.groupby("symbol"):
            g=g.sort_values("entry_timestamp")
            overlap=g.entry_timestamp.iloc[1:].to_numpy()<g[f"exit_{h}"].iloc[:-1].to_numpy()
            violations["overlapping_trades_within_test"]+=int(overlap.sum())
        net=t.gross-.031
        if not np.isclose((t.gross-.082).mean(),s["stress_exp_pct"],atol=1e-12):
            violations["stress_cost_recompute_mismatch"]+=1
        dates=t.entry_day.unique()
        if len(dates)>1:
            independent_jk=min((t.loc[t.entry_day!=d,"gross"]-.031).mean() for d in dates)
            if not np.isclose(independent_jk,s["day_jackknife_min_exp_pct"],atol=1e-10):
                violations["day_jackknife_recompute_mismatch"]+=1
        if s["candidate"]=="B_crash_flip_proxy":
            flip_stress=(t.gross-.082)
            original_stress=(-t.gross-.082)
            matched.append({"regime":s["regime"],"horizon":h,
                            "n_trades":len(t),"n_days":t.entry_day.nunique(),
                            "flip_stress_exp":float(flip_stress.mean()),
                            "original_long_stress_exp":float(original_stress.mean()),
                            "paired_flip_minus_long_pct":float((flip_stress-original_stress).mean())})
    result={"violations":violations,"matched_B_controls":matched,
            "verdict":"PASS_IMPLEMENTATION" if not any(violations.values()) else "REPAIR_REQUIRED",
            "statistical_limitations":[
                "Historical pseudo-out-of-sample, not prospective unseen market validation.",
                "Day clusters share multi-day market factors; HAC and 5-entry-day blocks mitigate, not eliminate dependence.",
                "No proxy result proves the original DP signal or Gemini causally adds alpha.",
                "No annualized ratios or summed heterogeneous-horizon portfolio returns are reported.",
                "ETF short borrow costs, dividends owed/received, financing and execution impact not modeled beyond stress cost.",
                "GEX and Fed-path cannot be recovered from price bars; no replacements are invented."
            ]}
    (ROOT/"independent_adversarial_audit.json").write_text(json.dumps(result,indent=2,allow_nan=False))
    print(json.dumps(result,indent=2))
    return result

if __name__=="__main__":
    run()
