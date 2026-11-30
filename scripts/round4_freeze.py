"""Worker 3: access only discovery_only.csv, never evaluation observations."""
from itertools import product
import numpy as np
import pandas as pd
from round4_common import work_dir,dump,sha,HYPOTHESES,candidate_trades

def objective(t):
    d=t.groupby("entry_day").net_stress_pct.mean()
    if len(d)<20: return None
    # Locked discovery score: pessimistic day-level mean, no annualization.
    return float(d.mean()-.5*d.std(ddof=1)/np.sqrt(len(d)))

def run():
    root=work_dir()
    source=root/"discovery_only.csv"
    d=pd.read_csv(source)
    assert d.day.min()>="2018-01-01" and d.day.max()<="2022-12-31"
    for h in [1,5]:
        assert d.loc[d[f"gross_long_{h}"].notna(),f"exit_day_{h}"].max()<="2022-12-31"
    grid=[]
    # H1/H2 MUST share their frozen trigger. Select the shared term gate jointly.
    choices=[]
    for back in [False,True]:
        s=[];stats=[]
        for h in [1,5]:
            rule={"family":"capitulation","horizon":h,"backwardation":back}
            t=candidate_trades(d,rule)
            val=objective(t);s.append(val)
            stats.append({"horizon":h,"trades":len(t),"days":t.entry_day.nunique(),
                          "stress_mean_pct":float(t.net_stress_pct.mean()) if len(t) else None})
        score=float(np.mean(s)) if all(x is not None for x in s) else None
        rec={"family":"shared_capitulation","backwardation":back,"score":score,"samples":stats}
        grid.append(rec)
        if score is not None: choices.append((score,not back,back))
    if not choices: raise ValueError("no eligible discovery capitulation variant")
    selected_back=max(choices)[2]
    h3choices=[]
    for back,threshold,legs in product([False,True],[.5,1.,1.5,2.],["LONG","BOTH"]):
        rule={"family":"mean_reversion","horizon":1,"backwardation":back,"threshold_pct":threshold,"legs":legs}
        t=candidate_trades(d,rule);score=objective(t)
        grid.append({**rule,"score":score,"trades":len(t),"days":t.entry_day.nunique(),
                     "stress_mean_pct":float(t.net_stress_pct.mean()) if len(t) else None})
        if score is not None:
            h3choices.append((score,not back,legs=="LONG",-threshold,rule))
    h3=max(h3choices,key=lambda z:z[:4])[-1]
    rules={
      HYPOTHESES[0]:{"family":"capitulation","horizon":1,"backwardation":selected_back},
      HYPOTHESES[1]:{"family":"capitulation","horizon":5,"backwardation":selected_back},
      HYPOTHESES[2]:h3}
    freeze={"schema":"round4_freeze/v1","frozen_at_utc":pd.Timestamp.now(tz="UTC").isoformat(),
       "m":3,"rules":rules,"input_file":source.name,"input_sha256":sha(source),
       "input_min_signal_day":d.day.min(),"input_max_signal_day":d.day.max(),
       "max_observed_label_exit":max(d.loc[d[f"gross_long_{h}"].notna(),f"exit_day_{h}"].max() for h in [1,5]),
       "objective":"day-mean STRESS expectancy minus 0.5*cluster-day standard error, min20days; H1/H2 share jointly selected backwardation; ties prefer no term gate, LONG, smaller threshold.",
       "grid":grid,"discovery_grid_variants":18,
       "registration_status":"Frozen within this run before evaluation execution, not independent external preregistration.",
       "holdout_exposure":"2023-2026 already examined in Round 3; the promoted H1/H2 idea was selected from those results. This is not a virgin holdout."}
    dump(root/"freeze.json",freeze)
    dump(root/"freeze_attestation.json",{"freeze_sha256":sha(root/"freeze.json"),
        "written_before_evaluation":True,"discovery_csv_sha256":sha(source)})
    print("FROZEN",rules,"SHA",sha(root/"freeze.json"))
    return freeze

if __name__=="__main__":
    run()
