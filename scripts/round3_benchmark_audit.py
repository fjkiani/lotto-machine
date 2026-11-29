import os
"""Worker 1: independently reproduce artifact scores; quarantine leakage."""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from round3_inference import metrics

ROOT=Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))
REPO=Path(__file__).resolve().parents[1]

def run():
    art=json.loads((REPO/"artifacts/gemini_edge_benchmark.json").read_text())
    records=[]
    for r in art["rows"]:
        records.append({
            "id":r["id"],"suite":r["suite"],"symbol":r["symbol"],
            "timestamp":r["timestamp"],"entry_day":r["timestamp"][:10],
            "baseline":r["baseline"],"action":r["decision_1"]["action"],
            "confidence":r["decision_1"].get("confidence") or 0.,
            "forward_return_pct":r["forward_return_pct"]})
    df=pd.DataFrame(records)
    rules={"Gemini_raw":df.action.isin(["LONG","SHORT"]),
           "Gemini_conf055":df.action.isin(["LONG","SHORT"])&(df.confidence>=.55),
           "Gemini_conf065":df.action.isin(["LONG","SHORT"])&(df.confidence>=.65),
           "Gemini_flip":df.action.isin(["LONG","SHORT"])&(df.action!=df.baseline)}
    rows=[]
    for name, mask in rules.items():
        x=df.loc[mask].copy()
        x["gross"]=np.where(x.action=="LONG",1,-1)*x.forward_return_pct
        m=metrics(x)
        m.update(candidate=name,regime="MIXED",horizon="mixed/unverified",
                 evidence_type="leaky_selected_artifact",p_bonf=min(1.,max(m["p_raw"],m["p_hac"])*64),
                 verdict="KILLED",gross_sum_pct=float(x.gross.sum()),
                 gross_win_pct=float((x.gross>0).mean()*100) if len(x) else None,
                 suite_counts=x.suite.value_counts().to_dict())
        rows.append(m)
    traps=df[df.suite=="downtrend_trap"]
    audit={"source_commit":"dd6edfe14c16768f4ff6a03efbc84f304ff35b65",
           "artifact_setups":len(df),"distinct_dates":df.entry_day.nunique(),
           "suite_days":df.groupby("suite").entry_day.nunique().to_dict(),
           "trap_unique_days":traps.entry_day.nunique(),
           "trap_setups":len(traps),"scores":rows,
           "fatal_findings":[
               "DP sample selection uses future return magnitude/sign (outcome-stratified sampling).",
               "DP grades use unverified out-of-band bar_close_1h/next_close_1h.",
               "Trap features contain full-week realized return and whole-week post-hoc regime.",
               "Five trap setups are one trading date, not five independent crash tests.",
               "Trap exit timestamps are absent; multi_day grades cannot be aligned to equal holding periods.",
               "Confidence thresholds were explored on the same small selected sample; no calibration holdout.",
               "Historical dates are passed to models without controlling pretrained future-event knowledge.",
               "Sum of heterogeneous-horizon trade returns is not a portfolio cumulative return."
           ],
           "interpretation":"Scores reproduced for diagnosis only; none validate zero-leakage alpha."}
    (ROOT/"gemini_artifact_audit.json").write_text(json.dumps(audit,indent=2,allow_nan=False))
    print(json.dumps(audit,indent=2,allow_nan=False))
    return audit

if __name__=="__main__":
    run()
