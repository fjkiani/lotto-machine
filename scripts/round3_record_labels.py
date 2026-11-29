import os
"""Worker 3: audit PIT-eligible record fields and independently relabel real DP.

No outcome/bounce/backfilled return or same-week summary is a feature.
Off-session timestamps and grossly inconsistent prices are not rolled forward.
"""
from pathlib import Path
import json
import shutil
import numpy as np
import pandas as pd
from round3_features import read_bars
from round3_inference import metrics

ROOT=Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))
LOCAL=Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))

def run():
    dp=pd.read_csv(ROOT/"dp_records.csv")
    vix=read_bars("VIX","1d").set_index("day").close
    bars={s:read_bars(s,"1h") for s in ["SPY","QQQ","IWM"]}
    kept=[]; excluded=[]; event_rows=[]
    # Normalize every recognizable timestamped signal from the full extraction.
    for filename in ["repo_sqlite_records.jsonl","repo_json_records.jsonl"]:
        with (ROOT/filename).open() as f:
            for line in f:
                obj=json.loads(line); r=obj["record"]
                ts=next((r.get(k) for k in ["timestamp","created_at","signal_time","date"] if r.get(k)),None)
                sym=next((r.get(k) for k in ["symbol","ticker"] if r.get(k)),None)
                if sym is None and "spy_price" in r:
                    sym="SPY"
                if ts is None or sym is None or not isinstance(sym,str): continue
                if sym not in ["SPY","QQQ","IWM"]: continue
                p=pd.to_datetime(ts,errors="coerce",utc=True)
                if pd.isna(p) or not ("2022-01-01"<=str(p.date())<"2026-11-30"): continue
                event_rows.append({"source":obj["source"],"table":obj.get("table"),
                                   "timestamp_raw":str(ts),"symbol":sym,
                                   "direction":str(r.get("direction",r.get("action","UNKNOWN"))),
                                   "price_raw":r.get("approach_price",r.get("spy_price",r.get("entry_price"))),
                                   "provenance":"source timestamp retained; not certified point-in-time"})
    pd.DataFrame(event_rows).drop_duplicates().to_csv(LOCAL/"normalized_record_events.csv",index=False)
    shutil.copyfile(LOCAL/"normalized_record_events.csv",ROOT/"normalized_record_events.csv")
    for _,r in dp.iterrows():
        reason=None
        try:
            ts=pd.Timestamp(r.timestamp)
            assumed_naive=ts.tzinfo is None
            ts=ts.tz_localize("America/New_York") if assumed_naive else ts.tz_convert("America/New_York")
            b=bars[r.symbol]
            i=int(b.timestamp.searchsorted(ts))
            # Entry at first whole bar open strictly AFTER the recorded signal.
            if i<len(b) and b.timestamp.iloc[i]<=ts: i+=1
            if i==0 or i>=len(b) or b.day.iloc[i]!=str(ts.date()) or not (9*60+30<=ts.hour*60+ts.minute<16*60):
                reason="off_session_or_no_same_day_next_bar"
            else:
                contain=b.iloc[i-1]
                # Only retain real-price-compatible signals; never reuse stale fixture entry.
                price=float(r.approach_price)
                if not np.isfinite(price) or price<=0: reason="invalid_approach_price"
                elif not contain.low*.99 <= price <= contain.high*1.01: reason="approach_price_mismatch_gt_1pct"
            if reason:
                excluded.append({"id":int(r.id),"reason":reason}); continue
            vprior=vix.loc[vix.index<str(ts.date())]
            if len(vprior)==0:
                excluded.append({"id":int(r.id),"reason":"missing_prior_vix"}); continue
            vv=float(vprior.iloc[-1])
            regime="LOW" if vv<16 else ("MID" if vv<=22 else "HIGH")
            direction=1 if r.level_type=="SUPPORT" else -1
            for h in [1,4]:
                j=i+h
                if (j>=len(b) or b.day.iloc[j]!=b.day.iloc[i] or
                    b.timestamp.iloc[j]-b.timestamp.iloc[i]!=pd.Timedelta(hours=h)):
                    excluded.append({"id":int(r.id),"horizon":h,"reason":"incomplete_same_session_horizon"}); continue
                kept.append({"id":int(r.id),"symbol":r.symbol,"signal_timestamp":ts.isoformat(),
                             "entry_timestamp":b.timestamp.iloc[i].isoformat(),
                             "exit_timestamp":b.timestamp.iloc[j].isoformat(),
                             "entry_day":b.day.iloc[i],"regime":regime,"vix":vv,
                             "horizon":f"{h}h","direction":direction,
                             "level_type":r.level_type,
                             "gross":direction*(float(b.open.iloc[j])/float(b.open.iloc[i])-1)*100,
                             "naive_timestamp_assumed_eastern":assumed_naive})
        except Exception as e:
            excluded.append({"id":int(r.id),"reason":str(e)})
    lab=pd.DataFrame(kept)
    if len(lab):
        lab=lab.sort_values(["signal_timestamp","id"]).drop_duplicates(["symbol","entry_timestamp","horizon"])
    lab.to_csv(LOCAL/"dp_relabelled.csv",index=False)
    shutil.copyfile(LOCAL/"dp_relabelled.csv",ROOT/"dp_relabelled.csv")
    rows=[]
    for h in ["1h","4h"]:
        for rg in ["LOW","MID","HIGH","VIX>=16.48_DIAGNOSTIC"]:
            sub=(lab[(lab.horizon==h)&((lab.vix>=16.48) if rg=="VIX>=16.48_DIAGNOSTIC"
                  else (lab.regime==rg))].copy() if len(lab) else pd.DataFrame())
            # No overlapping same-symbol trades counted as independent capital.
            if len(sub):
                indices=[]
                for sym,b in sub.groupby("symbol"):
                    end=None
                    for idx,r in b.sort_values("entry_timestamp").iterrows():
                        if end is None or r.entry_timestamp>=end:
                            indices.append(idx);end=r.exit_timestamp
                sub=sub.loc[indices]
            m=metrics(sub)
            m.update(candidate="A_real_DP_fade",regime=rg,horizon=h,
                     evidence_type="real_record_independent_OHLC_unverified_timestamp",
                     p_bonf=min(1.,max(m["p_raw"],m["p_hac"])*64),verdict="UNPROVEN")
            rows.append(m)
    summary={"dp_input_rows":len(dp),"dp_input_days":int(pd.to_datetime(dp.timestamp,format="mixed").dt.date.nunique()),
             "retained_label_rows":len(lab),"retained_days":int(lab.entry_day.nunique()) if len(lab) else 0,
             "normalized_event_rows":len(pd.DataFrame(event_rows).drop_duplicates()),
             "exclusion_counts":pd.Series([r["reason"] for r in excluded]).value_counts().to_dict(),
             "assumptions":["Naive DP timestamps assumed Eastern; actual production timezone provenance unverified.",
                            "Recorded VIX/outcome/backfill fields not used.",
                            "Bars independent of DP DB; duplicated same-symbol/hour/horizon events collapsed.",
                            "Non-PIT-verified JSON/DB rows preserved but not invented into historical signals."],
             "exclusions":excluded,"scores":rows}
    (ROOT/"real_record_audit.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    print(json.dumps({k:v for k,v in summary.items() if k not in ["exclusions","scores"]},indent=2))
    for x in rows: print(x["regime"],x["horizon"],x["n_trades"],x["n_distinct_days"],x["exp_pct"])
    return summary

if __name__=="__main__":
    run()
