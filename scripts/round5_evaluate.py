"""Score locked rules and production union; contains no discovery search."""
import pandas as pd
from round5_common import work_dir,load,dump,sha,RULES,STRATA,UNIFIED,STRESS
from round5_book import load_market,portfolio,performance,benchmark
from round5_statistics import trade_metrics,holm

def run(part="primary"):
    root=work_dir();before=sha(root/"lock.json")
    assert before==load(root/"lock_attestation.json")["sha256"]
    assert load(root/"lock.json")["rules"]==RULES
    frame,market,cash=load_market()
    curves=[];ledgers=[];fills=[];metrics=[];scores=[]
    contexts=STRATA if part=="primary" else UNIFIED
    for context,spec in contexts.items():
        modes=RULES if part=="primary" else ["UNIFIED"]
        for mode in modes:
            primary=None;second=None
            for cash_mode in ["ZERO","BIL"]:
                for multiple in [1,2]:
                    daily,trades,entries=portfolio(frame,market,cash,**spec,mode=mode,
                        cost=STRESS*multiple,cash_mode=cash_mode)
                    tag={"context":context,"mode":mode,"cost_multiple":multiple,"cash_mode":cash_mode}
                    metrics.append({**tag,**performance(daily)})
                    curves.append(daily.assign(context=context))
                    if not trades.empty: ledgers.append(trades.assign(context=context))
                    if not entries.empty: fills.append(entries.assign(**tag))
                    if part=="primary" and cash_mode=="ZERO":
                        if multiple==1: primary=trade_metrics(trades)
                        else: second=float(trades.net_pct.mean()) if len(trades) else None
            if part=="primary":
                scores.append({"context":context,"hypothesis":mode,**primary,
                    "double_stress_exp_pct":second,"m":2,
                    "portfolio_sharpe_stress":next(x["sharpe"] for x in metrics if x["context"]==context and
                        x["mode"]==mode and x["cash_mode"]=="ZERO" and x["cost_multiple"]==1)})
    if part=="primary":
        for context in STRATA:
            group=[s for s in scores if s["context"]==context]
            adjusted=holm([s["p_primary"] for s in group])
            for s,p in zip(group,adjusted):
                s["p_holm"]=p;s["p_bonf"]=min(1.,2*s["p_primary"])
                passed=s["n_distinct_days"]>=50 and p<.05 and s["exp_pct"] is not None and s["exp_pct"]>0 and (
                    s["double_stress_exp_pct"] is not None and s["double_stress_exp_pct"]>0 and
                    s["stress_day_jk_min_pct"] is not None and s["stress_day_jk_min_pct"]>0)
                s["passes_requested_gates"]=bool(passed)
                s["verdict"]="PROVEN" if passed else "UNPROVEN"
                s["verdict_scope"]="Requested historical holdout gates only; not prospective validation or independent cross-asset replication."
        global6=holm([s["p_primary"] for s in scores])
        for s,p in zip(scores,global6):
            s["p_holm_global6"]=p;s["p_bonf_global6"]=min(1.,6*s["p_primary"])
            s["passes_overall_selection_guard"]=bool(s["passes_requested_gates"] and p<.05)
        dump(root/"primary_scores.json",scores)
    else:
        for context in ["OLD_CRISIS","NEW_RECENT","ALL_FULL"]:
            spec=UNIFIED[context]
            for multiple in [1,2]:
                for weights,name in [({"SPY":1.},"SPY_buy_hold"),({"SPY":.6,"TLT":.4},"SPY_TLT_60_40")]:
                    daily=benchmark(market,weights,name,spec["start"],spec["end"],STRESS*multiple)
                    curves.append(daily.assign(context=context))
                    metrics.append({"context":context,"mode":name,"cost_multiple":multiple,
                        "cash_mode":"DIVIDEND_CASH_ZERO",**performance(daily)})
    pd.concat(curves,ignore_index=True).to_csv(root/f"{part}_daily_equity.csv",index=False)
    pd.concat(ledgers,ignore_index=True).to_csv(root/f"{part}_trade_ledger.csv",index=False)
    pd.concat(fills,ignore_index=True).to_csv(root/f"{part}_entry_fills.csv",index=False)
    dump(root/f"{part}_portfolio_scores.json",metrics)
    assert sha(root/"lock.json")==before
    dump(root/f"{part}_attestation.json",{"lock_sha256_before":before,"lock_sha256_after":sha(root/"lock.json"),
        "finished_at_utc":pd.Timestamp.now(tz="UTC").isoformat(),"books":len(metrics)})
    print({"part":part,"books":len(metrics),"primary_scores":scores})
    return scores if part=="primary" else metrics

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser();p.add_argument("--part",choices=["primary","unified"],default="primary")
    run(p.parse_args().part)
