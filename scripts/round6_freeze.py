"""Discovery-only finite selection. Never imports an evaluation-data reader."""
import math
from pathlib import Path
from round6_common import work_dir,load,dump,sha,stamp,CONTRACT,candidates,HYPOTHESES,ASSETS,STRESS
from round6_book import load_market,portfolio
from round6_statistics import metrics

def run():
    root=work_dir()
    assert not (root/"raw_holdout").exists(),"Holdout data must not exist before freezing"
    f,m,cash=load_market("discovery")
    assert f.day.max()<"2017-01-01"
    registration=load(root/"discovery_registration.json")
    assert registration["contract"]==CONTRACT and registration["grid"]==candidates()
    grid=[]
    for rule in candidates():
        d,t,_=portfolio(f,m,cash,ASSETS,CONTRACT["discovery_start"],CONTRACT["discovery_end"],rule,2*STRESS)
        x=metrics(t,inference=False)
        score=x["capital_mean_pct"]-.5*x["capital_hac_se_pct"] if x["n_entry_days"]>1 else None
        grid.append({"rule":rule,"metrics":x,"objective":score,"eligible":x["n_entry_days"]>=50})
    selected={}
    for h in HYPOTHESES:
        group=[x for x in grid if x["rule"]["hypothesis"]==h]
        eligible=[x for x in group if x["eligible"]]
        fallback=not bool(eligible)
        if fallback:
            maximum=max(x["metrics"]["n_entry_days"] for x in group)
            eligible=[x for x in group if x["metrics"]["n_entry_days"]==maximum]
        top=max(x["objective"] if x["objective"] is not None else -math.inf for x in eligible)
        tied=[x for x in eligible if x["objective"] is not None and abs(x["objective"]-top)<=1e-12]
        if not tied: tied=eligible
        def tie(x):
            r=x["rule"]
            return (r["credit_floor"],r["rate_floor"],[None,-2.,-1.].index(r["gap_floor"]),
                    0 if r["variant"]=="overnight" else 1,r["candidate_id"])
        winner=min(tied,key=tie)
        selected[h]={"rule":winner["rule"],"discovery_metrics":winner["metrics"],
            "objective":winner["objective"],"insufficient_discovery_days":fallback}
    freeze={"schema":"round6_freeze/v1","frozen_at_utc":stamp(),"contract":CONTRACT,
        "selected":selected,"grid":grid,"input_max_day":f.day.max(),
        "discovery_features_sha256":sha(root/"features_discovery.csv"),
        "registration_sha256":sha(root/"discovery_registration.json"),
        "discovery_source_sha256":{p.name:sha(p) for p in sorted(Path(__file__).parent.glob("round6_*.py"))},
        "holdout_files_present_at_freeze":False,"external_preregistration":False}
    dump(root/"freeze_round6.json",freeze)
    (root/"freeze_round6.sha256").write_text(sha(root/"freeze_round6.json")+"\n")
    print({"freeze_sha256":sha(root/"freeze_round6.json"),"selected":selected})
    return freeze

if __name__=="__main__": run()
