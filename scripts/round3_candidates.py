import os
"""Worker 4: frozen candidate tests; selection never consults forward returns."""
from pathlib import Path
import json
import shutil
import numpy as np
import pandas as pd
from round3_inference import metrics

ROOT=Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))
LOCAL=Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))
FAMILY=64  # 48 proxy tests + 6 real-DP cuts + 4 artifact gates + 6 reserved audit cuts.

def nonoverlap(frame, exit_col):
    kept=[]
    for sym,b in frame.groupby("symbol",sort=False):
        end=None
        for idx,r in b.sort_values("entry_timestamp").iterrows():
            if end is None or r.entry_timestamp>=end:
                kept.append(idx)
                end=r[exit_col]
    return frame.loc[kept].copy()

def run():
    d=pd.read_csv(ROOT/"features_forward_returns.csv")
    for col in ["timestamp","feature_asof","entry_timestamp","exit_1d","exit_5d","exit_1h","exit_4h"]:
        d[col]=pd.to_datetime(d[col],utc=True,errors="coerce")
    d=d[d.partition=="EVALUATION"].copy()
    rows=[]; alltrades=[]
    for iv,horizons in [("1d",["1d","5d"]),("1h",["1h","4h"])]:
        b=d[d.interval==iv].copy()
        threshold=1. if iv=="1d" else .3
        proposal=(b.ret1<=-threshold)
        rules={
          "A_mean_reversion_proxy": (b.ret1.abs()>=threshold, -np.sign(b.ret1)),
          "A_resistance_proxy": ((b.high>=b.prior20high)&(b.close<b.prior20high),pd.Series(-1,index=b.index)),
          "B_crash_flip_proxy": (proposal&(b.sma20<b.sma50)&(b.ret5<0)&(b.vix>=16),pd.Series(-1,index=b.index)),
          "B_matched_long_control": (proposal&(b.sma20<b.sma50)&(b.ret5<0)&(b.vix>=16),pd.Series(1,index=b.index))
        }
        for candidate,(mask,direction) in rules.items():
            for h in horizons:
                for regime in ["LOW","MID","HIGH"]:
                    x=b[mask&(b.regime==regime)&b[f"fwd_{h}"].notna()].copy()
                    x["direction"]=direction.loc[x.index]
                    x=nonoverlap(x,f"exit_{h}")
                    x["gross"]=x.direction*x[f"fwd_{h}"]
                    x["candidate"]=candidate; x["horizon"]=h
                    m=metrics(x)
                    m.update(candidate=candidate,regime=regime,horizon=h,
                             hypothesis_family_size=FAMILY, evidence_type="mechanical_proxy",
                             p_bonf=min(1.,max(m["p_raw"],m["p_hac"])*FAMILY))
                    min_days=50 if candidate.startswith("B") else 20
                    ci=m["day_block_ci_stress"][0]
                    pos=m["exp_pct"] is not None and m["exp_pct"]>0
                    stress=m["stress_exp_pct"] is not None and m["stress_exp_pct"]>0
                    jk=m["stress_day_jackknife_min_exp_pct"]
                    robust_years=[z for z in m.get("yearly",[]) if z["n"]>=10]
                    crossyear=len(robust_years)>=2 and all(z["gross_mean"]>.082 for z in robust_years)
                    gate=m["n_trades"]>=30 and m["n_distinct_days"]>=min_days and stress and jk is not None and jk>0 and m["p_bonf"]<.05 and ci is not None and ci>0 and crossyear
                    # Historical proxy can pass a screen, not prove actual DP/Gemini.
                    m["screen_pass"]=bool(gate)
                    if candidate.endswith("control"):
                        verdict="LEAD" if gate else ("KILLED" if not pos and m["n_distinct_days"]>=min_days else "UNPROVEN")
                    else:
                        verdict="LEAD" if (gate or (pos and stress and m["n_distinct_days"]>=min_days and jk is not None and jk>0)) else (
                            "KILLED" if not pos and m["n_distinct_days"]>=min_days else "UNPROVEN")
                    m["verdict"]=verdict
                    rows.append(m)
                    if len(x): alltrades.append(x)
    # The frozen B rule includes BOTH MID and HIGH. Test its actual unified
    # event stream, re-applying non-overlap across regime boundaries.
    for iv, horizons in [("1d",["1d","5d"]),("1h",["1h","4h"])]:
        b=d[d.interval==iv].copy()
        threshold=1. if iv=="1d" else .3
        mask=(b.ret1<=-threshold)&(b.sma20<b.sma50)&(b.ret5<0)&(b.vix>=16)
        for h in horizons:
            x=b[mask&b[f"fwd_{h}"].notna()].copy()
            x=nonoverlap(x,f"exit_{h}")
            x["direction"]=-1
            x["gross"]=-x[f"fwd_{h}"]
            x["candidate"]="B_crash_flip_proxy"; x["horizon"]=h
            x["regime"]="MID+HIGH"
            m=metrics(x)
            m.update(candidate="B_crash_flip_proxy",regime="MID+HIGH",horizon=h,
                     hypothesis_family_size=FAMILY,evidence_type="mechanical_proxy",
                     p_bonf=min(1.,max(m["p_raw"],m["p_hac"])*FAMILY))
            enough=m["n_distinct_days"]>=50
            m["screen_pass"]=False
            m["verdict"]="KILLED" if enough and m["exp_pct"]<=0 else "UNPROVEN"
            rows.append(m)
            if len(x): alltrades.append(x)
    (LOCAL/"candidate_results.json").write_text(json.dumps(rows,indent=2,allow_nan=False))
    shutil.copyfile(LOCAL/"candidate_results.json",ROOT/"candidate_results.json")
    pd.concat(alltrades,ignore_index=True).to_csv(LOCAL/"candidate_trade_ledger.csv",index=False)
    shutil.copyfile(LOCAL/"candidate_trade_ledger.csv",ROOT/"candidate_trade_ledger.csv")
    print("hypotheses",len(rows),"family",FAMILY)
    for r in rows:
        if r["regime"]=="HIGH" or r["screen_pass"]:
            print(r["candidate"],r["regime"],r["horizon"],r["n_trades"],r["n_distinct_days"],r["exp_pct"],r["stress_exp_pct"],r["p_bonf"],r["verdict"])
    return rows

if __name__=="__main__":
    run()
