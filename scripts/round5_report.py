"""Complete Round 5 evidence, source and immutable raw input bundle."""
import csv
import io
import sys
import platform
import subprocess
import importlib.metadata
from pathlib import Path
from round5_common import work_dir,load,dump,sha,SOURCE_COMMIT

def table(rows,fields):
    lines=["| "+" | ".join(v for _,v in fields)+" |","|"+"|".join("---" for _ in fields)+"|"]
    for row in rows:
        values=[]
        for key,_ in fields:
            x=row.get(key,"—")
            values.append(f"{x:.4f}" if isinstance(x,float) else str(x))
        lines.append("| "+" | ".join(values)+" |")
    return "\n".join(lines)

def run(output):
    root=work_dir();out=Path(output);out.mkdir(parents=True,exist_ok=True)
    repo=Path(__file__).resolve().parents[1]
    source_paths=sorted((repo/"scripts").glob("round5_*.py"))+[repo/"tests/test_round5_evidence.py"]
    source={str(p.relative_to(repo)):p.read_text() for p in source_paths}
    def git(*args):
        p=subprocess.run(["git","-C",str(repo),*args],capture_output=True,text=True)
        return p.stdout.strip() if p.returncode==0 else None
    scores=load(root/"primary_scores.json")
    metrics=load(root/"primary_portfolio_scores.json")+load(root/"unified_portfolio_scores.json")
    artifacts={p.name:load(p) for p in sorted(root.glob("*.json"))}
    tables={p.name:p.read_text() for p in sorted(root.glob("*.csv")) if p.name not in ["features.csv","cash_proxy.csv"]}
    raw={str(p.relative_to(root)):p.read_text() for p in sorted((root/"raw").glob("*.csv"))}
    counts={name:sum(1 for _ in csv.DictReader(io.StringIO(text))) for name,text in tables.items()}
    hashes={str(p.relative_to(root)):sha(p) for p in sorted(root.rglob("*"))
        if p.is_file() and p.suffix in [".json",".csv"] and out not in p.parents}
    payload={"schema":"round5_complete/v1","source_base_commit":SOURCE_COMMIT,
        "git":{"branch":git("branch","--show-current"),"commit":git("rev-parse","HEAD"),
            "status":git("status","--porcelain")},
        "headline":"No requested holdout passes corrected significance. All six hypothesis-by-holdout cases remain UNPROVEN.",
        "primary_scores":scores,"portfolio_scores":metrics,"artifacts":artifacts,
        "reproduction_source":source,"market_data_csv":raw,"output_tables_csv":tables,
        "oos_trade_ledger":{"encoding":"CSV with header","tables":["primary_trade_ledger.csv","unified_trade_ledger.csv"],
            "note":"Full contents are in output_tables_csv; the unified ALL_FULL case includes previously used periods."},
        "daily_equity":{"encoding":"CSV with header","tables":["primary_daily_equity.csv","unified_daily_equity.csv"],
            "note":"Continuous daily curves separately by context, mode, cost_bps and cash_mode. No discontinuous-window CAGR."},
        "table_row_counts":counts,"sha256":hashes,
        "execution_environment":{"python":sys.version,"platform":platform.platform(),
            "packages":{n:importlib.metadata.version(n) for n in ["numpy","pandas","scipy","pytest","yfinance"]}},
        "reproduction":{"steps":["Extract reproduction_source using its repository-relative filenames.",
            "Extract market_data_csv using its relative raw/ paths beneath a writable work directory.",
            "Save artifacts['lock.json'] and artifacts['lock_attestation.json'] as JSON in that work directory.",
            "Preserve bytes/newlines when extracting CSV strings; use Path.write_bytes(text.encode('utf-8')).",
            "Set R5_WORK_DIR (default artifacts/round5_work). Install numpy, pandas, scipy, pytest, yfinance.",
            "Run python scripts/round5_run.py --reuse-market-data --output-dir artifacts/round5_results"],
            "note":"Features/cash proxy are deterministically rebuilt from included raw quotes; their checksums are provided. No discovery stage exists. Fresh vendor downloads may change revised prices."}}
    dump(out/"edge_exploit_round5.json",payload)
    audit=artifacts["independent_audit.json"];tests=artifacts["test_results.json"]
    primary_fields=[("context","Holdout"),("hypothesis","Rule"),("n_trades","Trades"),("n_distinct_days","Entry days"),
        ("exp_pct","1x exp %"),("double_stress_exp_pct","2x exp %"),("stress_day_jk_min_pct","DayJK min %"),
        ("p_hac","HAC p"),("p_wild","Wild p"),("p_holm","Holm m2"),("p_bonf","Bonf m2"),("p_holm_global6","Holm global6")]
    performance_fields=[("context","Context"),("mode","Rule/book"),("cash_mode","Cash"),("cost_multiple","Cost x"),
        ("cagr_pct","CAGR %"),("sharpe","Sharpe"),("sortino","Sortino"),("max_dd_pct","MaxDD %"),
        ("calmar","Calmar"),("time_in_market_pct","In market %"),("worst_day_pct","Worst day %"),
        ("worst_month_pct","Worst month %"),("worst_month","Month")]
    selected=[m for m in metrics if m["cost_multiple"]==1 and (
        (m["mode"]=="UNIFIED" and m["cash_mode"]=="BIL") or
        (m["mode"].startswith("H") and m["cash_mode"]=="ZERO") or m["mode"].startswith("SPY"))]
    sensitivity=[m for m in metrics if not m["mode"].startswith("SPY")]
    years_crisis=[{"context":m["context"],"mode":m["mode"],**m["yearly_returns_pct"]}
        for m in selected if m["context"] in ["OLD_CRISIS","NEW_CRISIS","ALL_CRISIS"]]
    years_recent=[{"context":m["context"],"mode":m["mode"],**m["yearly_returns_pct"]}
        for m in selected if m["context"]=="NEW_RECENT"]
    full=[m for m in metrics if m["context"]=="ALL_FULL" and
        (m["mode"].startswith("SPY") and m["cost_multiple"]==1 or m["mode"]=="UNIFIED" and m["cash_mode"]=="BIL")]
    full_years=[{"year":str(y),**{(m["mode"]+str(m["cost_multiple"])):m["yearly_returns_pct"].get(str(y),"—")
        for m in full}} for y in range(2008,2027)]
    text=f"""# Round 5: zero-retuning crisis-era and unseen-asset evaluation

## Conclusion

**Neither locked rule passes in any requested holdout. All six rule-by-holdout results remain UNPROVEN.** Every case has positive equal-trade expectancy at both cost stresses and a positive leave-one-entry-day-out minimum, but all primary unadjusted p-values exceed 0.05. Per-holdout m=2 Holm p-values range from {min(s['p_holm'] for s in scores):.4f} to {max(s['p_holm'] for s in scores):.4f}. The additional global-six check is not responsible for the failed proof.

Crisis tests have 175–379 entry days, so more observations did not establish corrected-significance evidence in these regimes. This is lack of sufficient evidence, not proof that the true expected effect is zero. No result is relabeled as PROVEN on profitability, BIL yield, or full-history performance.

## Locked design and provenance

Base origin/main: `{SOURCE_COMMIT}`. Research branch `{payload['git']['branch']}`, local source commit `{payload['git']['commit']}`. A local commit identifier alone does not establish a successful GitHub push.

**No discovery, optimization, parameter search, threshold changes, or leg changes were run.** The two rules are verbatim Round 4:
- H1_Capitulation_Long_1d: VIX > 22; VIX/VIX3M > 1.0; SMA20 < SMA50; ret5 < 0; ret1 < 0. LONG next open, exit one session later at open.
- H3_HighVIX_MeanRev_1d: VIX > 22; ret1 <= -1.5%. LONG next open, exit one session later; no VIX3M gate.

H2 was dropped at the user's direction based on prior results. Therefore family selection is outcome-informed, even though these thresholds are unchanged. The lock was sealed before scoring; SHA-256 `{audit['lock_sha256']}`.

Three prespecified evaluation strata:
- OLD_CRISIS: original SPY, QQQ, IWM, DIA, SMH, XLF, XLE, TLT; 2008-01-02 through the final 2016 session.
- NEW_CRISIS: XLK, XLV, XLI, XLY, XLP, XLU, EEM, GLD; the same crisis-era window.
- NEW_RECENT: the same eight new ETFs; 2023-01-01 through 2026-11-27.

The crisis period is newly evaluated relative to prior Round 3/4, per user-supplied provenance. The eight new symbols do not occur in inspected prior Round 3/4 scripts. This scoped audit does not prove that no person or earlier research ever viewed these data. New ETFs share market dates/shocks with the old basket, so they are **not independent temporal replications**. Full 2008–2026 production-book history includes discovery and previously examined dates and is descriptive, never a virgin holdout.

## Market data and point-in-time conventions

Yahoo Finance daily OHLC and cash distributions, retrieved with yfinance: 16 risky ETFs plus VIX, VIX3M, BIL and SHY; 2006-01-01 warm-up through 2026-11-27. There are 84,144 ETF feature rows and 20 raw series. All scored ETF sessions are present and all scored H1 dates have actual vendor VIX3M records. No missing-term proxy or forward filling was used. BIL starts 2007-05-30 in the snapshot and covers every scored date; SHY fallback exists before BIL but is unused in the scored windows.

Vendor VIX3M history begins before the requested December 2007 boundary, but no 2006/2007 trade outcomes are scored. Prices are current split-normalized, dividend-unadjusted historical quotes, not archived vintage releases. Historical revisions, the fixed surviving ETF basket and ETF structural changes limit a strict real-time investability claim.

Signals use completed daily closes, with feature availability assigned 16:30 New York time; enter the following session's open and exit at the next open. Returns and moving averages use raw closes, with cash distributions included separately in holding P&L. Entry-date distributions are excluded; exit-date distributions are included for positions held from the previous close. Split actions are not applied twice. Signals must occur within the relevant evaluation window. End-of-study signals with exits beyond the endpoint are excluded by a fixed scheduled wind-down convention.

## Primary inference: exactly two hypotheses in each holdout

{table(scores,primary_fields)}

Primary samples are actual **capital-constrained ZERO-cash, 1xSTRESS executed trades**, not unrestricted signals. Reported expectancy is an equal-trade percentage mean. The test targets the equal-weight mean of entry-day trade means; these differ when trade count varies by date. Positive day-jackknife means deleting all trades on one entry day leaves a positive equal-trade mean. Profit factor in JSON uses winning/losing percentage sums, not dollar P&L.

All same-entry-date ETFs form one cluster. As in Round 4, HAC SE is the maximum over Bartlett lags 0, 5 and 20 on the observed event-day sequence, with a one-sided Student t reference (cluster count minus one degrees of freedom). Wild inference uses 9,999 centered Rademacher entry-day-cluster resamples, seed 441, and the same studentizing HAC rule. Primary p = max(HAC p, wild p). Exactly two p-values enter each requested Holm/Bonferroni family.

Because there are three opportunities to select a successful holdout, a six-test Holm and Bonferroni sensitivity was also sealed in advance. It does not replace m=2 accounting. Requested PROVEN gates are m2 Holm < .05, positive 1x and 2x expectancies, positive 1x DayJK minimum and at least 50 entry days; an overall selected-holdout proof claim additionally requires global-six Holm < .05. No case passes even the unadjusted primary threshold. NEW_RECENT H1 also has only 37 entry days.

Event-day HAC and a day-level wild bootstrap do not guarantee correct inference under arbitrary serial dependence or crisis-regime clustering. More ETFs on the same date are not more independent observations. No signal, universe or inference choices were retuned after these outcomes.

## Constrained books and unified production-style simulation

Each book starts with $100,000, maximum three concurrent risky positions, 33.3% of contemporaneous equity at entry per slot, no leverage, fractional shares and no continuous rebalancing after price drift. Exit fills precede entries. Entries use descending absolute signal ret1, then alphabetical symbol ties.

The unified book has **one** $100,000 balance: H1 candidates first by absolute ret1, then H3 candidates by absolute ret1; shared-symbol signals are assigned to H1 and never double-filled. Separate unified scenarios cover each primary holdout, all 16 ETFs in the crisis era, and all 16 ETFs for full 2008–2026. These scenarios are alternative historical books, not simultaneous capital allocations or an aggregate proof test. There is no stitched return series that silently skips 2017–2022.

Nominal round-trip stresses are 8.2 and 16.4 bp, half charged to actual notional on each side. Both locked rules are long-only; no shorts or borrow charges arise. ZERO cash earns nothing. BIL is a frictionless idle-cash sleeve using prior-close/current-open and intraday moves plus distributions; no pre-start overnight credit is included. BIL returns are not guaranteed T-bill interest, and BIL trading frictions/taxes are omitted.

Sharpe uses actual daily close-marked returns, sqrt(252), zero risk-free rate; Sortino uses unconditional downside semideviation about zero. CAGR uses elapsed calendar time; MaxDD includes initial capital. Time-in-market counts days with risky exposure at any point, including exit-open days, and excludes BIL. Benchmarks buy SPY or initial 60/40 SPY/TLT at the first open, allow weights to drift, retain dividends as zero-yield cash, and pay entry/terminal costs. No exposure matching, leverage matching or statistical superiority test is claimed.

### Primary 1x ZERO-cash books, 1x BIL unified books and benchmarks

{table(selected,performance_fields)}

The all-16 crisis unified BIL book has 8.36% CAGR and -27.95% MaxDD; its full-history counterpart has 7.36% CAGR and -31.91% MaxDD. Historical profitability is therefore not evidence of a low-drawdown production strategy. The production label denotes the requested simulated allocation logic, not a deployed live system.

### All strategy cash/cost sensitivities

{table(sensitivity,performance_fields)}

### Crisis-era calendar-year net returns (%)

H1/H3 rows use ZERO cash at 1x; unified rows use BIL at 1x; benchmark rows use their cash-dividend convention.

{table(years_crisis,[('context','Context'),('mode','Book')]+[(str(y),str(y)) for y in range(2008,2017)])}

### New-asset recent calendar-year net returns (%)

2026 is partial year through November 27, not an annualized calendar-year return.

{table(years_recent,[('context','Context'),('mode','Book')]+[(str(y),str(y)) for y in range(2023,2027)])}

### Full-history calendar-year returns: descriptive only

Unified books use BIL. Benchmarks shown at 1x stress.

{table(full_years,[('year','Year'),('UNIFIED1','Unified 1x %'),('UNIFIED2','Unified 2x %'),('SPY_buy_hold1','SPY %'),('SPY_TLT_60_401','60/40 %')])}

## Adversarial checks, tests and reproduction

Five workers performed coordination/clean replay, data and raw-feature verification, locked-rule scoring, unified-book simulation, and adversarial reconciliation. Shared data and assistant-authored programs are not external independent market replication.

Worker 5 independently rebuilt triggers, H1/H3 priority, entry sizing, dividends, costs, exits, daily cash/equity and returns for all **{audit['books_reconciled']}** cases, including benchmarks. Maximum daily-equity discrepancy was **${audit['max_daily_equity_error_dollars']:.12f}**, far below one cent. Independently recomputed HAC p-values, exact family membership and lock hashes passed. Raw-feature reconstruction found no mismatch.

Round 5 evidence pytest: **{tests['tests']} passed, {tests['failures']} failures, {tests['errors']} errors, {tests['skipped']} skipped**. This is the dedicated Round 5 suite, not all legacy application tests. Portable imports forbid both Path.mkdir and os.mkdir and use a Windows-like nonexistent work path; native Windows execution was not performed. All work paths use `R5_WORK_DIR`, default `artifacts/round5_work`; no import-time directory creation.

Clean replay status: {artifacts.get('clean_replay.json',{}).get('summary','Generated separately after initial scoring; see JSON evidence if present.')}.

`edge_exploit_round5.json` contains all eight Round 5 Python modules and the evidence test file under `reproduction_source`, 20 immutable raw market CSVs, frozen lock and attestations, checksums, full metrics/yearly returns and complete CSV-encoded trade ledgers, entry fills and daily equity. Table contents are under `output_tables_csv`; no rows are omitted. Derived features and the cash proxy are rebuilt from raw quotes to avoid redundant file bulk, with hashes provided for comparison.

Extract the source filenames and raw CSVs preserving bytes, save the included lock/attestation JSON in a work directory, set `R5_WORK_DIR`, install numpy/pandas/scipy/pytest/yfinance, and run:

```text
python scripts/round5_run.py --reuse-market-data --output-dir artifacts/round5_results
```

No discovery function exists in this workflow. Reruns preserve/verify the lock; no live service or front-end was changed. Historical novelty and passing software checks do not constitute prospective validation.
"""
    (out/"edge_exploit_round5.md").write_text(text)
    print({"json_bytes":(out/"edge_exploit_round5.json").stat().st_size,
           "markdown_bytes":(out/"edge_exploit_round5.md").stat().st_size,"table_rows":counts})
    return payload

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser();p.add_argument("--output-dir",type=Path)
    a=p.parse_args();run(a.output_dir or work_dir()/"deliverables")
