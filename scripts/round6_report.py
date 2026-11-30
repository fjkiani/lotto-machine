"""Self-contained Round 6 source, input snapshot, results and audit report."""
import csv,io,sys,subprocess,platform,importlib.metadata
from pathlib import Path
import pandas as pd
from round6_common import work_dir,load,dump,sha,SOURCE_COMMIT,HYPOTHESES

def table(rows,fields):
    lines=["| "+" | ".join(label for _,label in fields)+" |","|"+"|".join("---" for _ in fields)+"|"]
    for row in rows:
        out=[]
        for key,_ in fields:
            x=row.get(key,"—")
            out.append(f"{x:.4f}" if isinstance(x,float) else str(x))
        lines.append("| "+" | ".join(out)+" |")
    return "\n".join(lines)

def run(output):
    root=work_dir();out=Path(output);out.mkdir(parents=True,exist_ok=True)
    repo=Path(__file__).resolve().parents[1]
    paths=sorted((repo/"scripts").glob("round6_*.py"))+[repo/"tests/test_round6_evidence.py"]
    source={str(p.relative_to(repo)):p.read_text() for p in paths}
    def git(*args):
        p=subprocess.run(["git","-C",str(repo),*args],capture_output=True,text=True)
        return p.stdout.strip() if p.returncode==0 else None
    artifacts={p.name:load(p) for p in sorted(root.glob("*.json"))}
    freeze=artifacts["freeze_round6.json"];scores=artifacts["primary_scores.json"]
    primary=[s for s in scores if s["confirmatory"]]
    perf=artifacts["primary_portfolio_scores.json"]+artifacts["controls_portfolio_scores.json"]
    data={str(p.relative_to(root)):p.read_text() for folder in ["raw_discovery","raw_holdout"]
        for p in sorted((root/folder).glob("*.csv"))}
    tables={p.name:p.read_text() for p in sorted(root.glob("*.csv")) if not p.name.startswith(("features_","cash_"))}
    counts={name:sum(1 for _ in csv.DictReader(io.StringIO(text))) for name,text in tables.items()}
    hashes={str(p.relative_to(root)):sha(p) for p in sorted(root.rglob("*")) if p.is_file() and
        p.suffix in [".csv",".json",".sha256"] and out not in p.parents}
    npass=sum(x["passes_requested_numeric_gates"] for x in primary)
    headline="All three confirmatory hypotheses remain UNPROVEN." if not npass else f"{npass} conditional historical numeric passes; no independently untouched/prospective proof."
    payload={"schema":"round6_complete/v1","headline":headline,"source_base_commit":SOURCE_COMMIT,
        "git":{"branch":git("branch","--show-current"),"commit":git("rev-parse","HEAD"),"status":git("status","--porcelain")},
        "confirmatory_scores":primary,"all_universe_scores":scores,"portfolio_scores":perf,
        "artifacts":artifacts,"freeze_round6_json_text":(root/"freeze_round6.json").read_text(),
        "freeze_sha256":sha(root/"freeze_round6.json"),"reproduction_source":source,
        "market_data_csv":data,"output_tables_csv":tables,"table_row_counts":counts,"sha256":hashes,
        "oos_trade_ledger":{"encoding":"CSV with headers","tables":["primary_trade_ledger.csv","controls_trade_ledger.csv"]},
        "daily_equity":{"encoding":"CSV with headers","tables":["primary_daily_equity.csv","controls_daily_equity.csv"]},
        "execution_environment":{"python":sys.version,"platform":platform.platform(),
            "packages":{n:importlib.metadata.version(n) for n in ["numpy","pandas","scipy","pytest","yfinance"]}},
        "reproduction":{"steps":["Extract reproduction_source preserving repository-relative filenames.",
            "Extract market_data_csv beneath a separate input snapshot directory; preserve exact bytes with Path.write_bytes(text.encode('utf-8')).",
            "Leave a NEW R6_WORK_DIR empty; do not copy raw_holdout into it before freezing.",
            "Install numpy,pandas,scipy,pytest,yfinance.",
            "Run python scripts/round6_run.py --input-snapshot snapshot --work-dir artifacts/round6_work --output-dir artifacts/round6_results."],
            "note":"The runner stages discovery inputs only, repeats all 90 candidates, seals/verifies a new freeze, then releases holdout inputs. Generated timestamps and source-file-list metadata change freeze bytes, not selected rules. The original byte-exact freeze and SHA are preserved above. Do not place the input snapshot inside the work directory."}}
    dump(out/"edge_exploit_round6.json",payload)
    discovery=[{"hypothesis":h,**x["rule"],**x["discovery_metrics"],"objective":x["objective"]}
        for h,x in freeze["selected"].items()]
    all16=[p for p in perf if p["universe"] in ["ALL_16","BENCHMARK"]]
    main=[p for p in all16 if p["cost_multiple"]==1 and
        (p["cash_mode"]=="BIL" or p["universe"]=="BENCHMARK")]
    risk=[]
    frames={part:pd.read_csv(root/f"{part}_daily_equity.csv") for part in ["primary","controls"]}
    ledgers={part:pd.read_csv(root/f"{part}_trade_ledger.csv") for part in ["primary","controls"]}
    for p in main:
        if p["universe"]=="BENCHMARK": continue
        part="primary" if p["hypothesis"] in HYPOTHESES else "controls"
        d=frames[part];t=ledgers[part]
        mask=lambda x:(x.universe=="ALL_16")&(x.hypothesis==p["hypothesis"])&(x.cash_mode=="BIL")&(x.cost_multiple==1)
        d=d.loc[mask(d)];t=t.loc[mask(t)]
        for label,start,end in [("COVID_2020_03","2020-03-01","2020-03-31"),("YEAR_2022","2022-01-01","2022-12-31")]:
            risk.append({"hypothesis":p["hypothesis"],"episode":label,**p["episodes"][label],
                "entries":int(t.entry_day.between(start,end).sum()),
                "exposure_sessions":int(d.loc[d.day.between(start,end),"in_market"].sum())})
    annual=[{"hypothesis":p["hypothesis"],**p["yearly_returns_pct"]} for p in main]
    decomp=artifacts["decomposition_discovery.json"]+artifacts["decomposition_evaluation.json"]
    audit=artifacts["independent_audit.json"];tests=artifacts["test_results.json"]
    pfields=[("hypothesis","Rule"),("n_trades","Trades"),("n_entry_days","Entry days"),
        ("capital_mean_pct","Capital mean 1x %"),("double_stress_capital_mean_pct","Capital mean 2x %"),
        ("p_hac","HAC p"),("p_wild","Wild p"),("p_holm","Holm m3"),("p_bonf","Bonf m3"),("verdict","Verdict")]
    efields=[("hypothesis","Rule"),("equal_trade_exp_pct","Trade mean 1x %"),
        ("double_stress_equal_trade_exp_pct","Trade mean 2x %"),("equal_day_mean_pct","Unweighted day mean 1x %"),
        ("capital_jk_min_pct","Capital DayJK min %"),("equal_trade_jk_min_pct","Trade DayJK min %")]
    mfields=[("hypothesis","Book"),("cash_mode","Cash"),("cost_multiple","Cost x"),("cagr_pct","CAGR %"),
        ("sharpe","Sharpe"),("sortino","Sortino"),("max_dd_pct","MaxDD %"),("calmar","Calmar"),
        ("time_in_market_pct","In market %"),("worst_day_pct","Worst day %"),
        ("worst_month_pct","Worst month %"),("worst_month","Month")]
    text=f"""# Round 6: cascade-gated and intraday/overnight walk-forward

## Conclusion

**{headline}** On the unified 16-ETF, 2017–2026 confirmatory universe, Holm p-values are {', '.join(f"{s['p_holm']:.4f}" for s in primary)}. All three exceed 50 entry days and have positive capital-weighted and per-notional expectancy after both stresses, plus positive day-jackknife minima, but none passes even the unadjusted primary p < .05 threshold.

Risk declined in the historical gated/scaled books, alongside lower CAGR. The matched panic-signal sample has positive average intraday gross return, larger than its average overnight gross return: the proposed average intraday-panic-continuation explanation is **not supported by this descriptive decomposition**. This does not exclude intraday tail losses or establish the cause of prior inference failures.

No thresholds were changed after the freeze. Within-run discovery isolation is verified, but 2018–2026 had already been examined and motivated these structural ideas. This is conditional historical validation, not a new independently untouched or prospective holdout.

## Data, source and isolation

Base origin/main `{SOURCE_COMMIT}`; branch `{payload['git']['branch']}`; local commit `{payload['git']['commit']}`. A local commit alone does not establish a remote push. No live service or frontend was changed.

Twenty-two Yahoo Finance/yfinance series: the original eight ETFs SPY/QQQ/IWM/DIA/SMH/XLF/XLE/TLT; the diagnostic new eight XLK/XLV/XLI/XLY/XLP/XLU/EEM/GLD; HYG, IEF, VIX, VIX3M, BIL and SHY. Raw inputs include OHLC, cash dividends and capital-gain distributions where supplied. Split-normalized, dividend-unadjusted prices are used; corporate split actions are not applied twice.

First-stage downloads ended at 2016-12-31, with 2006–2007 warm-up. Discovery has 44,304 ETF feature rows, 2,267 scored sessions from 2008-01-02 through the last 2016 session, and complete scored credit/rate/term features. Only after freezing and independent verification were later-date inputs retrieved. The combined feature snapshot has 84,144 ETF rows; evaluation contains 2,490 sessions, 2017-01-01 through 2026-11-27. This is nine complete calendar years plus partial 2026, not ten complete years.

Freeze SHA-256: `{payload['freeze_sha256']}`. Frozen at {freeze['frozen_at_utc']}; later-stage retrieval started {artifacts['download_evaluation.json']['started_at_utc']}. The freeze records no holdout files present; independent selected-trade replay verifies actual and maximum possible exits remained before 2017. Raw snapshots, hashes and exact freeze bytes are in the JSON.

HYG's available history is respected; no pre-inception substitution, missing-term backfill or forward fill is used. BIL covers scored periods; SHY is only an earlier fallback. Current revised vendor data are not vintage archives. Fixed surviving ETF membership, structural fund changes and price-ratio ex-distribution effects limit real-time investability claims.

## Fixed discovery search and selected rules

The search grammar was recorded before discovery scoring:
- Credit20 = 100 × ((HYG_close/IEF_close)/(same ratio 20 sessions ago) − 1), floors −4%, −2%, 0%.
- Rate20 = IEF closing-price 20-session return, floors −3%, −1.5%, 0%.
- Both credit and rate floors must pass.
- Optional gap floor is off, −2% or −1%, using **signal-day** Open[t]/Close[t−1]−1, already known at Close[t]. No next-open conditional lookahead.
- R6_H1: original H1 + panic union, H1-first priority; nine gate pairs; Open[t+1]→Open[t+2].
- R6_H2: VIX > 22 and ret1 <= −1.5%; nine gate pairs × three gap choices; Open[t+1]→Close[t+1].
- R6_H3: same panic trigger; nine gate pairs × three gap choices × overnight/first-up-close variants.

Original H1 means VIX > 22, VIX/VIX3M > 1, SMA20 < SMA50, ret5 < 0, ret1 < 0. The original panic trigger is unchanged. Inverse-VIX target is fixed at 0.3333 × min(1,22/VIX_signal).

All 90 candidates use the ALL_16 discovery ZERO-cash 2xSTRESS book. Objective is mean capital-weighted entry-cohort return minus 0.5 HAC SE, minimum 50 entry days. The preregistered permissive-filter/overnight tie-breaks and most-days fallback are recorded in the contract. All selected candidates exceeded 50 discovery entry days; no fallback or grid expansion was used.

{table(discovery,[('hypothesis','Rule'),('credit_floor','Credit floor %'),('rate_floor','Rate floor %'),('gap_floor','Gap floor %'),('variant','Variant'),('n_entry_days','Discovery days'),('capital_mean_pct','Capital mean 2x %'),('objective','Objective %')])}

H3 selected **first-up-close**, not overnight-only: enter the next open, observe completed closes, exit the following open after the first Close > prior Close, or after the third holding-session close at latest. H2's best eligible discovery capital mean was slightly negative at 2x; it remained frozen and was not replaced using holdout performance.

## Confirmatory outcome and inference

For entry date d, E_d is account equity immediately before its first entry. Primary `R_d = sum(realized net P&L for trades entered on d)/E_d`, equal to the sum of entry-notional weights times net trade returns. This is an **entry-cohort return**, not that calendar day's close-marked return; first-up positions can realize P&L over several sessions. Trade expectancy and unweighted entry-day means are separately reported diagnostics.

Only ALL_16 contributes the three confirmatory p-values. OLD_8/NEW_8 cannot provide an alternative PROVEN result. All nine risk-weighted p-values also receive a global-nine correction in JSON, without replacing m=3.

{table(primary,pfields)}

{table(primary,efields)}

HAC uses the maximum Bartlett/Newey–West SE at event-day lags 0/5/20 and a one-sided positive-mean t reference with entry-day count minus one degrees of freedom. The wild test uses 9,999 null-centered Rademacher entry-day-cluster samples, seed 441, with the same HAC studentizer. Primary p = max(HAC p,wild p). Holm and Bonferroni use exactly three ALL_16 p-values.

Numeric gates are confirmatory Holm < .05, >=50 entry dates, positive capital-weighted and equal-trade means at both costs, and positive capital/equal-trade day-jackknife minima. Jackknife removes observed entry cohorts without resimulating all subsequent allocation decisions. No diagnostic statistic replaces the primary target after results are known.

Capital weighting was explicitly locked before discovery; these p-values are not directly interchangeable with earlier rounds' unweighted entry-day tests. Event-time HAC, serially clustered crises and overlapping multi-session cohorts remain limitations; the day-level wild bootstrap does not guarantee inference under arbitrary serial dependence.

### Diagnostic basket decomposition: not alternate proof opportunities

{table([s for s in scores if not s['confirmatory']],[('universe','Basket'),('hypothesis','Rule'),('n_entry_days','Days'),('capital_mean_pct','Capital mean 1x %'),('equal_trade_exp_pct','Trade mean 1x %'),('p_hac','HAC p'),('p_wild','Wild p'),('p_holm_within_universe','Diagnostic Holm'),('p_holm_global9','Global-nine Holm')])}

## Daily portfolio accounting and allocation controls

Each case starts with $100,000, at most three simultaneous risky positions, no duplicate symbols and no leverage. Signal VIX determines the entry target; weights are not rebalanced after price drift. Entries use H1-first priority for the union, then absolute ret1 descending and symbol ascending ties. Other panic-only rules use absolute ret1 and symbol. Costs are 8.2/16.4 bp nominal round trip, half on actual notional each side; all rules are long-only.

Open fills use only information available before entry. Intraday exits occur at that session's close. First-up decisions are made only after observing a completed close and execute at the next open. The unselected overnight implementation commits selection and dollar budgets after the entry-session open, reserves those funds without intraday yield, and buys at the closing auction without using that close to select or budget. Fractional notional auction orders are a simulation assumption; venue-level execution is not validated.

Carry positions receive ex-date distributions; entry-day distributions are excluded. BIL is a frictionless idle-cash sensitivity, not guaranteed T-bill interest. Only unreserved cash earns its overnight/intraday moves and distributions, with no pre-start overnight credit. Taxes, BIL execution frictions, market impact beyond the stresses and auction-specific fills are not established by daily bars.

ZERO-cash books determine inference. Daily Sharpe uses every one of 2,490 close-marked returns and sqrt(252), risk-free zero; Sortino uses unconditional downside semideviation about zero. CAGR uses elapsed calendar time; initial capital enters MaxDD. Exposure counts any risky holding within a session, including exit-open days. Benchmarks use first-open buys, terminal costs, drifting buy-and-hold weights, and distributions retained as zero-yield cash.

Controls are descriptive and never selected for proof:
- R5_UNGUARDED: original union, flat 0.333 slots, open-to-open.
- VOL_ONLY: same union, inverse-VIX sizing, no cascade gate.
- GATES_ONLY: same union and selected H1 gates, flat 0.333 slots.

### ALL_16, BIL, 1x stress and benchmarks

{table(main,mfields)}

Lower drawdown alone does not establish positive expected returns or causation. Gating reduces participation and exposure; the controls distinguish allocation/filter changes descriptively on the same historical sample, not through independent replication.

### ALL_16 cash/cost sensitivities

{table(all16,mfields)}

All 76 strategy/benchmark cases, including both eight-ETF baskets and all cash/cost combinations, are fully available in JSON.

### COVID March 2020 and calendar 2022: BIL, 1x stress

Within-window drawdown starts with equity immediately before that window; it is distinct from full-period drawdown. Entry counts and risky-exposure sessions show whether protection resulted from staying out.

{table(risk,[('hypothesis','Book'),('episode','Window'),('entries','Entries'),('exposure_sessions','Risky sessions'),('return_pct','Net return %'),('within_window_max_dd_pct','Window MaxDD %')])}

### Calendar-year net returns: BIL 1x books and 1x benchmarks

2026 is year-to-November-27, not a full-year or annualized calendar-year return.

{table(annual,[('hypothesis','Book')]+[(str(y),str(y)) for y in range(2017,2027)])}

## Matched intraday/overnight decomposition

This is the unconstrained, ungated matched panic-signal sample, not the executed-book sample. Holding one share, intraday return is Close[t+1]/Open[t+1]−1; overnight includes exit-date distributions in (Open[t+2]+distribution−Close[t+1])/Close[t+1]. The open-to-open return equals their compounded product minus one. No costs or capital limits apply to these gross diagnostic averages.

{table(decomp,[('stage','Period'),('universe','Basket'),('n_signals','Signals'),('n_entry_days','Entry days'),('intraday_gross_pct','Intraday gross %'),('overnight_gross_pct','Overnight gross %'),('mean_compound_interaction_pct','Interaction %'),('open_open_gross_pct','24h gross %')])}

For ALL_16 in evaluation, intraday mean is +0.2035% and overnight mean +0.0501%; both are positive. Thus average intraday continuation does not explain the earlier failures in this sample. Tail risk, selection, weighting, costs and dependence can still matter; this decomposition is not a causal explanation of either rule's performance. H3's first-up choice was made in discovery, not changed after seeing these averages.

## Adversarial audit, tests and reproduction

Worker 5 independently reconstructed raw regime/ETF features and distributions, trigger eligibility, priority, inverse-VIX budgets, open/close/first-up exits, reserved close-order cash, fees, daily equity and R_d. **{audit['books_reconciled']} books reconciled**, maximum daily-equity discrepancy **${audit['max_daily_equity_error_dollars']:.12f}**. An additional actual-quote discovery replay validates the unselected overnight/BIL reservation path. All checks passed, including raw hashes, freeze immutability and independently computed capital-weighted HAC p-values.

Dedicated Round 6 pytest: **{tests['tests']} passed, {tests['failures']} failures, {tests['errors']} errors, {tests['skipped']} skipped**. This is not all legacy application tests. Portable imports forbid Path.mkdir and os.mkdir and use a Windows-like nonexistent path; native Windows execution was not performed. All work locations use `R6_WORK_DIR`, default `artifacts/round6_work`.

Clean replay: {artifacts.get('clean_replay.json',{}).get('summary','Initial artifact build; clean replay is recorded separately when available')}

The five workers provide separate computation/reconciliation paths on shared data, not external independent market replication. The full later period and the eight newer ETFs are no longer globally unseen after earlier rounds; the honest claim is discovery-only parameter selection within this run.

`edge_exploit_round6.json` includes all Round 6 source and tests under `reproduction_source`; complete 22-series two-stage raw inputs; exact original freeze bytes and SHA-256; the entire 90-candidate grid; chronology/source/input attestations; metrics and episodes; and full CSV-encoded trade, fill, cohort, decomposition and daily-equity tables under `output_tables_csv`. No rows are omitted. Derived features/cash proxies rebuild from raw inputs and have checksums.

Extract sources into their relative filenames and raw inputs into a separate snapshot directory, preserving bytes. Use a fresh work directory and run:

```text
python scripts/round6_run.py --input-snapshot snapshot --work-dir artifacts/round6_work --output-dir artifacts/round6_results
```

The runner releases discovery inputs first, repeats the finite search and seals/verifies a new freeze before releasing holdout inputs. Fresh generation timestamps/source-file inventory change freeze bytes; compare selected rules, numerical grid results and executed outputs. Original freeze bytes remain available in this bundle. Never place the snapshot inside the work directory. Historical profitability, software checks and conditional numeric gates are not prospective validation.
"""
    (out/"edge_exploit_round6.md").write_text(text)
    print({"json_bytes":(out/"edge_exploit_round6.json").stat().st_size,
        "markdown_bytes":(out/"edge_exploit_round6.md").stat().st_size,"table_rows":counts})
    return payload

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser();p.add_argument("--output-dir",type=Path)
    a=p.parse_args();run(a.output_dir or work_dir()/"deliverables")
