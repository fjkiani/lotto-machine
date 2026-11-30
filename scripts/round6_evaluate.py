"""One-pass sealed evaluation and explicitly nonconfirmatory controls."""
import pandas as pd
from round6_common import work_dir,verify_freeze,sha,dump,stamp,CONTRACT,UNIVERSES,ASSETS,HYPOTHESES,STRESS
from round6_book import load_market,portfolio,performance,benchmark,signals
from round6_statistics import metrics,cohorts,holm

def run(part="primary"):
    root=work_dir();freeze,before=verify_freeze()
    f,m,b=load_market("evaluation");scores=[];curves=[];trades=[];fills=[];perf=[];cohortrows=[]
    chosen={h:freeze["selected"][h]["rule"] for h in HYPOTHESES}
    if part=="primary": rules=chosen
    else:
        base={"variant":"24h","trigger":"union","sizing":"flat",
            "credit_floor":None,"rate_floor":None,"gap_floor":None}
        h1=chosen[HYPOTHESES[0]]
        rules={"R5_UNGUARDED":base,"VOL_ONLY":{**base,"sizing":"inverse_vix"},
            "GATES_ONLY":{**base,"credit_floor":h1["credit_floor"],"rate_floor":h1["rate_floor"]}}
    for universe,assets in UNIVERSES.items():
        for name,rule in rules.items():
            primary=None;double=None
            for cash_mode in ["ZERO","BIL"]:
                for mult in [1,2]:
                    d,t,e=portfolio(f,m,b,assets,CONTRACT["evaluation_start"],CONTRACT["evaluation_end"],
                        rule,STRESS*mult,cash_mode)
                    tag={"universe":universe,"hypothesis":name,"cash_mode":cash_mode,"cost_multiple":mult}
                    perf.append({**tag,**performance(d)});curves.append(d.assign(**tag))
                    if len(t): trades.append(t.assign(**tag))
                    if len(e): fills.append(e.assign(**tag))
                    if part=="primary" and cash_mode=="ZERO":
                        result=metrics(t,inference=(mult==1))
                        if mult==1: primary=result
                        else: double=result
                        c=cohorts(t)
                        if c is not None:
                            for day,val in c.items(): cohortrows.append({**tag,"entry_day":day,"capital_return_pct":val})
            if part=="primary":
                scores.append({"universe":universe,"hypothesis":name,"frozen_rule":rule,**primary,
                    "double_stress_capital_mean_pct":double["capital_mean_pct"],
                    "double_stress_equal_trade_exp_pct":double["equal_trade_exp_pct"],
                    "double_stress_n_entry_days":double["n_entry_days"],
                    "confirmatory":universe=="ALL_16","m_confirmatory":3 if universe=="ALL_16" else None})
    if part=="primary":
        for universe in UNIVERSES:
            group=[x for x in scores if x["universe"]==universe]
            hp=holm([x["p_primary"] for x in group])
            for s,p in zip(group,hp):
                s["p_holm_within_universe"]=p;s["p_bonf_within_universe"]=min(1.,3*s["p_primary"])
                if universe=="ALL_16": s["p_holm"]=p;s["p_bonf"]=min(1.,3*s["p_primary"])
                positive=all(s[k] is not None and s[k]>0 for k in ["capital_mean_pct","equal_trade_exp_pct",
                    "double_stress_capital_mean_pct","double_stress_equal_trade_exp_pct",
                    "capital_jk_min_pct","equal_trade_jk_min_pct"])
                passed=universe=="ALL_16" and s["n_entry_days"]>=50 and p<.05 and positive
                s["passes_requested_numeric_gates"]=bool(passed)
                s["verdict"]=("PROVEN" if passed else "UNPROVEN") if universe=="ALL_16" else "DIAGNOSTIC_ONLY"
                s["independently_untouched_holdout"]=False
                s["scope_note"]="Numeric historical gate only; 2018–2026 outcomes and structural motivations were previously exposed."
        for s,p in zip(scores,holm([s["p_primary"] for s in scores])):
            s["p_holm_global9"]=p;s["p_bonf_global9"]=min(1.,9*s["p_primary"])
        dump(root/"primary_scores.json",scores)
        pd.DataFrame(cohortrows).to_csv(root/"entry_cohort_returns.csv",index=False)
    else:
        for name,weights in [("SPY_buy_hold",{"SPY":1.}),("SPY_TLT_60_40",{"SPY":.6,"TLT":.4})]:
            for mult in [1,2]:
                d=benchmark(m,weights,CONTRACT["evaluation_start"],CONTRACT["evaluation_end"],STRESS*mult)
                tag={"universe":"BENCHMARK","hypothesis":name,"cash_mode":"DIVIDEND_CASH_ZERO","cost_multiple":mult}
                curves.append(d.assign(**tag));perf.append({**tag,**performance(d)})
    pd.concat(curves,ignore_index=True).to_csv(root/f"{part}_daily_equity.csv",index=False)
    pd.concat(trades,ignore_index=True).to_csv(root/f"{part}_trade_ledger.csv",index=False)
    pd.concat(fills,ignore_index=True).to_csv(root/f"{part}_entry_fills.csv",index=False)
    dump(root/f"{part}_portfolio_scores.json",perf)
    assert sha(root/"freeze_round6.json")==before
    dump(root/f"{part}_attestation.json",{"freeze_sha256_before":before,"freeze_sha256_after":sha(root/"freeze_round6.json"),
        "finished_at_utc":stamp(),"books":len(perf),"confirmatory_universe":"ALL_16"})
    print({"part":part,"books":len(perf),"scores":scores})
    return scores if part=="primary" else perf

def decomposition(stage="evaluation"):
    root=work_dir()
    if stage=="evaluation": verify_freeze()
    f,m,b=load_market(stage)
    start=CONTRACT["discovery_start"] if stage=="discovery" else CONTRACT["evaluation_start"]
    end=CONTRACT["discovery_end"] if stage=="discovery" else CONTRACT["evaluation_end"]
    rule={"variant":"24h","trigger":"panic","sizing":"inverse_vix","credit_floor":None,"rate_floor":None,"gap_floor":None}
    calendar=list(m["SPY"].index);ix={d:i for i,d in enumerate(calendar)}
    rows=[];summary=[]
    for universe,assets in UNIVERSES.items():
        s=signals(f,m,assets,start,end,rule)
        values=[]
        for r in s.itertuples():
            entry=r.entry_day;exitday=calendar[ix[entry]+1];q=m[r.symbol]
            op=float(q.at[entry,"open"]);cl=float(q.at[entry,"close"])
            final=float(q.at[exitday,"open"])+float(q.at[exitday,"dist"])
            intraday=100*(cl/op-1);overnight=100*(final/cl-1);total=100*(final/op-1)
            error=abs(total-(intraday+overnight+intraday*overnight/100))
            assert error<1e-10
            row={"stage":stage,"universe":universe,"signal_day":r.day,"symbol":r.symbol,
                "entry_day":entry,"intraday_gross_pct":intraday,"overnight_gross_pct":overnight,
                "open_open_gross_pct":total,"compound_identity_error_pct":error}
            rows.append(row);values.append(row)
        t=pd.DataFrame(values)
        summary.append({"stage":stage,"universe":universe,"n_signals":len(t),"n_entry_days":t.entry_day.nunique(),
            **{col:float(t[col].mean()) for col in ["intraday_gross_pct","overnight_gross_pct","open_open_gross_pct"]},
            "mean_compound_interaction_pct":float((t.intraday_gross_pct*t.overnight_gross_pct/100).mean()),
            "scope":"Unconstrained matched panic-signal sample, descriptive, not a fourth confirmatory test."})
    pd.DataFrame(rows).to_csv(root/f"decomposition_{stage}.csv",index=False)
    dump(root/f"decomposition_{stage}.json",summary);print(summary)
    return summary

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser();p.add_argument("--part",choices=["primary","controls"],default="primary")
    a=p.parse_args();run(a.part)
