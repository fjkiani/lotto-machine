import os
"""Create the two requested Round 3 deliverables; preserve numerical evidence."""
from pathlib import Path
import hashlib
import json
import subprocess
import numpy as np
import pandas as pd

def compact_table(path, columns=None):
    d=pd.read_csv(path)
    if columns is not None: d=d[[x for x in columns if x in d]]
    return {"columns":list(d.columns),
            "rows":json.loads(d.to_json(orient="values",double_precision=12))}

def fmt(x):
    if x is None: return "NA"
    if isinstance(x,str): return x
    return f"{x:.4f}"

def table(rows):
    text=["| Candidate | Regime | Horizon | n_trades | n_distinct_days | Win% | Exp% | PF | 1xSTRESS_Exp% | 2xSTRESS_Exp% | DayJackknife_MinExp% | p_bonf | Verdict |",
          "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for r in rows:
        text.append("| "+" | ".join([
            r["candidate"],r["regime"],r["horizon"],str(r["n_trades"]),str(r["n_distinct_days"]),
            fmt(r["win_pct"]),fmt(r["exp_pct"]),fmt(r["pf"]),fmt(r["stress_exp_pct"]),
            fmt(r["double_stress_exp_pct"]),fmt(r["day_jackknife_min_exp_pct"]),
            fmt(r["p_bonf"]),r["verdict"]])+" |")
    return "\n".join(text)

def build(root, output, repo):
    root=Path(root);output=Path(output);repo=Path(repo)
    output.mkdir(exist_ok=True,parents=True)
    load=lambda name:json.loads((root/name).read_text())
    proxy=load("candidate_results.json")
    actual=load("real_record_audit.json")
    gemini=load("gemini_artifact_audit.json")
    audit=load("independent_adversarial_audit.json")
    protocol=json.loads((repo/"scripts/round3_protocol.json").read_text())
    rows=proxy+actual["scores"]+gemini["scores"]
    # Internal p=1 sentinels protect selection logic, but are not measured tests.
    for r in rows:
        if r["n_distinct_days"]<2:
            r["p_raw"]=None;r["p_hac"]=None;r["p_bonf"]=None
    assert len(rows)==protocol["hypotheses"]["total"]==64
    assert audit["verdict"]=="PASS_IMPLEMENTATION"
    assert not any(x["verdict"]=="PROVEN" for x in rows)
    codecommit=subprocess.check_output(["git","-C",str(repo),"rev-parse","HEAD"],text=True).strip()
    inv=load("record_inventory.json")
    downloads=load("download_manifest.json")
    result={
      "schema":"edge_exploit_round3/v1","as_of_utc":pd.Timestamp.now(tz="UTC").isoformat(),
      "git":{"source_commit":protocol["source_commit"],"code_commit":codecommit,
             "branch":"research/edge-exploit-round3","benchmark_commit":"11f82fd",
             "publication_status":load("publication_status.json") if (root/"publication_status.json").exists()
             else {"pushed":None,"note":"Publication not attempted by this reproduction command."}},
      "verdict":"NO_PROVEN_EDGE",
      "key_findings":{
        "A_actual_DP":"UNPROVEN: zero eligible VIX>22 records; original >=16.48 diagnostic does not reproduce the old lead.",
        "A_mechanical_mean_reversion":"LEAD: high-VIX daily estimate spans 74 evaluation dates and all four evaluation years, but fails Bonferroni.",
        "A_resistance":"UNPROVEN/KILLED depending on horizon; hourly high-VIX fade negative.",
        "B_mechanical_flip":"KILLED at 1h/4h/1d with >=50 dates; 5d UNPROVEN with 42 dates and negative expectancy.",
        "B_Gemini_artifact":"KILLED as zero-leakage evidence: outcome selection and future-week metadata; live API/model validity not independently tested.",
        "prior_claim_correction":"Earlier high-VIX DP-specific positive/robustness claims withdrawn: old labels accept truncated horizons, roll off-session times forward and resolve ambiguous bars target-first; prior trade bootstrap ignored day clustering."
      },
      "protocol":protocol,
      "worker_tracks":[
        {"worker":"worker-0","role":"repository sync; Gemini artifact reproduction; integration"},
        {"worker":"r3-data","role":"real OHLCV/VIX downloads; chronological features/targets"},
        {"worker":"r3-records","role":"all-DB/JSON inventory; PIT event normalization; DP relabel"},
        {"worker":"r3-candidates","role":"frozen A/B proxies, matched controls and non-overlap"},
        {"worker":"r3-adversary","role":"independent timing/label/cost/jackknife/overlap recomputation"}
      ],
      "coverage":load("feature_coverage.json"),
      "record_inventory":inv,
      "record_audit":actual,
      "gemini_audit":gemini,
      "independent_audit":audit,
      "source_code_audit":load("adversarial_source_audit.json"),
      "results":rows,
      "unit_definitions":{
        "n_distinct_days":"unique entry-date clusters after non-overlap; ETF symbols on same date are NOT independent days",
        "Win%":"fraction of BASE-cost-net returns strictly greater than zero",
        "Exp%":"per-trade mean gross underlying ETF return minus 0.031 percentage points",
        "PF":"sum of BASE-net wins divided by absolute BASE-net losses; INF only when no loss",
        "1xSTRESS_Exp%":"gross expectancy minus 0.082 percentage points round trip",
        "2xSTRESS_Exp%":"gross expectancy minus 0.164 percentage points round trip",
        "DayJackknife_MinExp%":"minimum BASE-net trade-weighted expectancy after removing all ETF trades on each one entry date",
        "p_bonf":"min(1,64*max(one-sided entry-day t p, Newey-West p at lags 5 and 20)); positive-edge alternative",
        "KILLED":"fails this screen or evidence-validity audit; not proof that every possible variant is unprofitable",
        "LEAD":"positive stress estimate with enough days and positive stress jackknife; no corrected proof",
        "NA":"no eligible trades, or statistic not defined; never imputed as a win"
      },
      "download_manifest":downloads,
      "reproduction_source":{str(p.relative_to(repo)):p.read_text()
          for p in sorted(list((repo/"scripts").glob("round3_*.py"))+
                          [repo/"scripts/round3_protocol.json",repo/"tests/test_round3_evidence.py"])},
      "datasets":{
        "features_and_forward_returns":compact_table(root/"features_forward_returns.csv"),
        "candidate_trades":compact_table(root/"candidate_trade_ledger.csv",
           ["candidate","regime","horizon","symbol","timestamp","feature_asof","entry_timestamp",
            "entry_day","exit_1d","exit_5d","exit_1h","exit_4h","direction","gross","vix","partition"]),
        "normalized_repo_events":compact_table(root/"normalized_record_events.csv"),
        "DP_independent_labels":compact_table(root/"dp_relabelled.csv"),
        "raw_market_downloads":{x["file"]:compact_table(root/x["file"]) for x in downloads if "file" in x}
      },
      "checksums":{p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in sorted(root.glob("*.csv"))},
      "limitations":audit["statistical_limitations"]+[
         "VIX LOW<16, MID 16..22, HIGH>22 is different from the old >=16.48 label.",
         "Daily data requested through 2026-11; last available quote is November 27, a market half-day.",
         "Hourly data begins December 2024, not January 2022; no missing intraday history is fabricated.",
         "2022 is development/history; evaluated proxy labels are from 2023 onward. Rules were fixed before this run, not externally preregistered.",
         "All parsed records are preserved by pinned repository and inventory; only PIT-compatible ETF events enter normalization. Stocks outside SPY/QQQ/IWM and unknown exits in gate summaries are not scored as ETF trades.",
         "Naive DP timestamps lack verified timezone provenance; Eastern localization is a documented assumption, not authentication.",
         "Mechanical proxies are newly defined hypotheses, not the original DP strategy or a replication of Gemini behavior.",
         "Legacy benchmark win rates differ from net-cost win rates; mixed horizons and future-informed selection prohibit pooled alpha claims."
      ]
    }
    path=output/"edge_exploit_round3.json"
    path.write_text(json.dumps(result,allow_nan=False,separators=(",",":")))
    headline="""# Edge exploitation — Round 3

**Verdict: NO PROVEN EDGE.** A high-VIX mechanical mean-reversion proxy remains a LEAD. The tested crash-flip proxy is KILLED at 1h/4h/1d; the Gemini artifact is KILLED as zero-leakage evidence. The original DP-specific positive edge claim is withdrawn.

"""
    methods=f"""
## Methods and coverage

- Source: `dd6edfe` (includes `11f82fd`); research code `{codecommit}` on `research/edge-exploit-round3`.
- Five machine workers: coordinator/model-artifact audit, data/features, record forensics, candidate tests, independent adversary.
- SPY/QQQ/IWM daily observations: 2022-01-03 through 2026-11-27; 1,231 raw dates per ETF. Daily features include 2021 warm-up history. Hourly quotes begin 2024-12-02. VIX uses LOW <16, MID 16–22 inclusive, HIGH >22.
- Evaluation: 2023 onward; 2022 history/development excluded from candidate scores. No return-based sample stratification or threshold optimization.
- Daily features at completed close; entry next session open; exit 1/5 sessions later open. Hourly features at completed bar; entry next bar open; exits exactly 1/4 clock-hours later within the same regular session. Truncated and overnight intraday horizons excluded.
- Daily VIX is the signal-date close available before next-day entry. Hourly VIX is strictly prior-date close. No outcome labels, future metadata, GEX proxies or post-hoc Fed fields enter features.
- A mean reversion: opposite prior return when absolute move ≥1% daily or ≥0.3% hourly. A resistance: touch prior 20-bar high and close below it, short. These are **mechanical proxies**, not reconstructed historical DP levels.
- B: negative-return long proposal flips short only when SMA20<SMA50, trailing five-bar return<0 and VIX≥16; otherwise abstain. Matched-long control uses exactly those dates.
- No overlapping trades within a symbol/candidate/regime/horizon. Days cluster all ETF symbols. BASE/STRESS/2×STRESS costs: 0.031% / 0.082% / 0.164% round trip, applied once per trade.
- Exp%, Win%, PF and displayed day-jackknife use BASE-net trades. Additional JSON fields contain STRESS jackknife, five-entry-day-block intervals and yearly results. The corrected positive-edge p-value uses the larger ordinary/HAC day-level p-value ×64.
- 64 total comparisons: 48 regime-stratified proxy/control cells, 4 unified-B tests, 6 real-DP cells, 2 original-threshold diagnostics, 4 artifact gates. No annualized ratio, leverage, portfolio cumulative-return claim or live model call.

## Interpretation and explicit corrections

- High-VIX daily mean reversion: 169 trades / 74 distinct evaluation dates; STRESS expectancy +0.5271%, STRESS day-jackknife minimum +0.3946%, STRESS block interval [+0.0448%, +0.9397%]. Every evaluation year has positive STRESS mean, but Bonferroni p=1.0000. This is a **LEAD**, not proven advantage.
- High-VIX 4h mean reversion: positive aggregate STRESS mean, but 2026 STRESS mean is −0.0029% and the block interval includes zero. It does not robustly reproduce the old intraday claim.
- Actual repository DP: 372 records on 9 dates; after timestamp/price/horizon/dedup checks, 28 candidate label rows over 6 dates before per-test non-overlap. VIX>22 yields **zero eligible trades**; the original ≥16.48 diagnostic is negative. Historical DP levels were not invented.
- All 20,463 SQLite rows and 17,052 JSON dictionary records parsed; 118 table/file inventory entries, zero parse/integrity errors; 3,510 ETF timestamped events normalized. Parse integrity does not authenticate signal provenance. Full inventory and exclusions are in JSON.
- The Gemini artifact's +5.1332% confidence≥0.65 figure is 4 trades / 2 dates. Contrarian flips total +4.9030% gross across 8 trades / 2 dates; all 5 trap setups are on **one date**. These are diagnostic sums, not portfolio returns.
- Its DP sampler stratifies by future returns; trap prompts include the full-week realized return and whole-week regime; DP grades use quarantined backfills. Reported “zero leakage” is unsupported. Historical-event memorization, model availability and API correctness were not tested here.
- The earlier DP-positive claims are withdrawn: prior labels favored target on ambiguous bars, accepted short horizons, rolled off-session timestamps into later sessions and used per-trade rather than day-cluster inference. The present code avoids stop/target-order ambiguity by fixed open-to-open exits.
- Independent adversarial recomputation: **0 violations** in feature timing, VIX timing, prefix invariance, prior-high construction, return labels, trade overlap, clock duration, same-session constraint, STRESS costs and day-jackknife.

## Reproducibility and limits

`edge_exploit_round3.json` includes the complete result table, frozen protocol, coverage, record exclusions, raw market downloads, feature/forward-return dataset, normalized events, trade ledger, checksums and all Round-3 Python source under `reproduction_source`. All numeric arrays are real retrieved or repository-derived observations; no missing history is simulated. Missing statistics are `NA` in this table and `null` in JSON. Git publication state is recorded separately from the local commit; do not assume the branch was pushed.

Re-run `python scripts/round3_run.py --work-dir <local-work-dir> --output-dir <output-dir>`. Rules were frozen within this analysis, not externally preregistered. Historical pseudo-out-of-sample is not prospective validation. ETF borrow, dividends and financing are not modeled beyond flat trading-cost stress. Mechanical proxies neither prove Gemini adds alpha nor validate the original DP signal. No production sizing, model routing, frontend or deployed service was changed by Round 3.
"""
    (output/"edge_exploit_round3.md").write_text(headline+table(rows)+"\n"+methods)
    print("report_rows",len(rows),"json_bytes",path.stat().st_size,"code_commit",codecommit)
    return result
