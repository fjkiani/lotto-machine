"""Package the complete source, immutable inputs, trades and daily equity."""
import csv
import io
import subprocess
import sys
import platform
import importlib.metadata
from pathlib import Path
from round4_common import work_dir,load,dump,sha,SOURCE_COMMIT

def records(path):
    return list(csv.DictReader(io.StringIO(path.read_text())))

def table(rows,fields):
    header="| "+" | ".join(label for _,label in fields)+" |"
    lines=[header,"|"+"|".join("---" for _ in fields)+"|"]
    for row in rows:
        values=[]
        for key,_ in fields:
            v=row.get(key)
            values.append(f"{v:.4f}" if isinstance(v,float) else str(v))
        lines.append("| "+" | ".join(values)+" |")
    return "\n".join(lines)

def run(output):
    root=work_dir();out=Path(output);out.mkdir(parents=True,exist_ok=True)
    repo=Path(__file__).resolve().parents[1]
    source_paths=sorted((repo/"scripts").glob("round4_*.py"))+[repo/"tests/test_round4_evidence.py"]
    source={str(p.relative_to(repo)):p.read_text() for p in source_paths}
    def git(*args):
        p=subprocess.run(["git","-C",str(repo),*args],capture_output=True,text=True)
        return p.stdout.strip() if p.returncode==0 else None
    primary=load(root/"primary_scores.json");portfolios=load(root/"portfolio_scores.json")
    artifacts={p.name:load(p) for p in sorted(root.glob("*.json"))}
    raw={str(p.relative_to(root)):p.read_text() for p in sorted((root/"raw").glob("*.csv"))}
    inputs={name:(root/name).read_text() for name in ["features.csv","discovery_only.csv"]}
    hashes={str(p.relative_to(root)):sha(p) for p in sorted(root.rglob("*"))
            if p.is_file() and p.suffix in {".csv",".json"} and out not in p.parents}
    payload={"schema":"round4_complete/v1","source_base_commit":SOURCE_COMMIT,
        "git":{"branch":git("branch","--show-current"),"commit":git("rev-parse","HEAD"),
               "status":git("status","--porcelain")},
        "headline":"No hypothesis passes m=3 Holm. All remain UNPROVEN. Previously exposed holdout.",
        "primary_scores":primary,"portfolio_scores":portfolios,
        "artifacts":artifacts,"input_sha256":hashes,
        "execution_environment":{"python":sys.version,"platform":platform.platform(),
            "packages":{name:importlib.metadata.version(name)
                        for name in ["numpy","pandas","scipy","pytest","yfinance"]}},
        "reproduction_source":source,"market_data_csv":raw,"feature_input_csv":inputs,
        "oos_trade_ledger":records(root/"oos_trade_ledger.csv"),
        "daily_equity":records(root/"daily_equity.csv"),
        "entry_fills":records(root/"entry_fills.csv"),
        "reproduction":{"python":"Python 3.11+","dependencies":["numpy","pandas","scipy","pytest","yfinance"],
            "steps":["Extract reproduction_source keys as repository-relative files.",
                "Extract market_data_csv and feature_input_csv under a writable work directory.",
                "Copy artifacts['freeze.json'] and artifacts['freeze_attestation.json'] to that directory as JSON.",
                "Set R4_WORK_DIR to that directory (default artifacts/round4_work).",
                "Run python scripts/round4_run.py --reuse-market-data --output-dir artifacts/round4_results"],
            "note":"Raw CSV snapshot is authoritative. Fresh Yahoo downloads can be revised; compare rules and numerical outputs rather than generation timestamps."}}
    dump(out/"edge_exploit_round4.json",payload)
    tests=artifacts["test_results.json"];audit=artifacts["independent_audit.json"]
    primary_fields=[("hypothesis","Hypothesis"),("n_trades","Trades"),("n_distinct_days","Entry days"),
        ("win_pct","Win %"),("pf","PF"),("exp_pct","1x exp %"),("double_stress_exp_pct","2x exp %"),
        ("stress_day_jk_min_pct","1x day-JK min %"),("p_hac","HAC p"),("p_wild","Wild p"),
        ("p_holm","Holm p"),("p_bonf","Bonf p"),("verdict","Verdict")]
    perf_fields=[("hypothesis","Book"),("cash_mode","Cash"),("cost_multiple","Cost x"),
        ("total_return_pct","Total %"),("cagr_pct","CAGR %"),("sharpe","Sharpe"),("sortino","Sortino"),
        ("max_dd_pct","MaxDD %"),("calmar","Calmar"),("time_in_market_pct","In market %"),
        ("worst_day_pct","Worst day %"),("worst_month_pct","Worst month %"),("worst_month","Month")]
    years=[{"book":p["hypothesis"],"cash":p["cash_mode"],"cost":p["cost_multiple"],
            **p["yearly_returns_pct"]} for p in portfolios]
    text=f"""# Round 4: locked chronological evaluation and constrained portfolios

## Conclusion

**None of the three rules passes Holm p < 0.05; none is PROVEN.** All three have positive executed-trade expectancy after both cost stresses, positive stress day-jackknife minima, and positive daily book Sharpe. H3 is strongest (Holm p = {primary[2]['p_holm']:.6f}), but this is not a corrected-significance pass.

**2023–2026 is not an untouched holdout.** Round 3 outcomes motivated H1/H2 promotion. This run separates discovery-only threshold selection from later evaluation, but cannot undo historical selection. The m=3 corrections are conditional on this newly frozen family, not a global adjustment for all previous research. This is historical validation, not independent proof or a live-trading record.

## Data and frozen design

Base: origin/main `{SOURCE_COMMIT}`; branch `{payload['git']['branch']}`; source commit `{payload['git']['commit']}`. No application or live-trading changes.

Yahoo Finance daily OHLC and cash distributions: SPY, QQQ, IWM, DIA, SMH, XLF, XLE, TLT; VIX, VIX3M and BIL. The included immutable raw CSV snapshot uses 2017 warm-up and 2018-01-01 through 2026-11-27 analysis. Coverage: 17,912 ETF feature rows; 1,259 discovery sessions; 980 evaluation sessions; no missing term features. Current vendor history is not a vintage point-in-time data archive.

Discovery uses only signals and outcome labels ending by 2022-12-31. The isolated discovery replay receives only `discovery_only.csv`. It compares 18 discovery configurations: two shared H1/H2 term gates and 16 H3 threshold/leg/term combinations. The objective is entry-day mean stress return minus 0.5 times its standard error, minimum 20 entry days. No evaluation-date thresholds are retuned.

Frozen rules:
- **H1:** VIX > 22, VIX/VIX3M > 1, SMA20 < SMA50, ret5 < 0, ret1 < 0. Long next open; exit one session later at open.
- **H2:** identical trigger; exit five sessions after entry, no overlapping position in the same symbol.
- **H3:** VIX > 22, ret1 <= -1.5%; LONG only; no term gate. Enter next open, exit one session later.

Daily features are assigned availability at 16:30 New York time. Returns and moving averages use completed, split-normalized, dividend-unadjusted closes. Execution uses next-session opens; dividend cash is credited for holdings carried into an ex-date. Discovery labels crossing the year boundary are purged. End-of-study entries with scheduled exits beyond November 27 are excluded as a deterministic wind-down convention.

Freeze SHA-256: `{audit['freeze_sha256']}`.

## Primary executed-trade inference: exactly m = 3

{table(primary,primary_fields)}

Primary data are the **executed ZERO-cash, 1xSTRESS book trades**, not the unconstrained eight-ETF signal pool. Expectancy is the equal-trade mean net percentage return; inference uses equal-weight means per entry date, clustering simultaneous ETFs. These are different estimands when the number of trades per day varies. Profit factor is sum of winning percentage returns divided by absolute sum of losing percentage returns, not dollar-P&L profit factor.

HAC uses the maximum standard error across Bartlett lags 0, 5, 20 on the ordered observed entry-day sequence, one-sided Student t reference with cluster-count minus one degrees of freedom. Wild inference uses 9,999 centered Rademacher entry-day-cluster resamples, seed 441, studentized with the same HAC rule. Primary p is max(HAC p, wild p); Holm and Bonferroni each use exactly three primary hypotheses. Sensitivity books and code-path tests are not extra selected hypotheses. Day-jackknife removes every trade on one entry date and takes the minimum remaining equal-trade mean.

Entry-day clustering captures same-day cross-asset dependence; sparse event-time HAC and a day-level wild bootstrap do not guarantee control under arbitrary serial dependence or overlapping five-day outcomes. Cluster counts are small, especially H2. Positive jackknife minima do not eliminate selection risk.

## Capital constraints and daily performance

Each hypothesis runs its own $100,000 book, not a combined $300,000 allocation. Maximum three simultaneous risky positions, each capped at 33.3% of contemporaneous equity **at entry**; no forced rebalancing after price drift. Priority is descending absolute signal-day ret1, then symbol alphabetically. Same-symbol overlap is disallowed; exits precede entries. Fractional shares, no financing leverage, fixed fee/slippage stress applied at each side to actual traded notional: 8.2 or 16.4 bp nominal round trip. Entry/exit notional differences make realized cost slightly different from a flat percentage subtraction.

ZERO idle cash earns nothing. BIL is a **frictionless cash-sleeve sensitivity**, using overnight and intraday BIL price moves plus distributions, not a guaranteed T-bill rate. No pre-start overnight BIL credit is included. BIL implementation costs, taxes and trading frictions beyond the stated stresses are omitted. Short proceeds are segregated; 50 bp/year borrow is charged on initial short notional for calendar days. All frozen rules selected long-only; actual-quote short counterfactuals test code only, not a fourth hypothesis.

Sharpe uses all 980 close-marked daily returns and sqrt(252), risk-free rate zero; Sortino uses unconditional daily downside semideviation about zero. CAGR uses elapsed calendar time. MaxDD includes initial capital. Time-in-market is percentage of sessions with risky holdings at any point, excluding BIL; exit-open sessions count. Benchmark SPY and initial 60/40 SPY/TLT are buy-and-hold, weights drift, dividends accumulate as zero-yield cash, with entry and terminal costs.

{table(portfolios,perf_fields)}

### Calendar-year net returns (%)

2026 is partial year through November 27, not a full-year estimate.

{table(years,[('book','Book'),('cash','Cash'),('cost','Cost x'),('2023','2023'),('2024','2024'),('2025','2025'),('2026','2026 YTD')])}

H1/H2 have no trades in 2023 under the discovery-frozen backwardation gate. Their BIL gains that year are cash yield, not signal alpha. SPY has higher historical CAGR than all three ZERO-cash books; H3 has lower historical drawdown but is not established as superior on risk-adjusted performance. No leverage or exposure matching was performed.

## Adversarial audit and portability

Independent worker cash-flow replay: pass `{audit['implementation_pass']}`, maximum daily equity discrepancy ${audit['max_daily_equity_replay_error_dollars']:.9f}. Checks include freeze hashes and isolated discovery replay; purged labels; actual frozen-signal and next-open timing; price-feature reconstruction; entry caps, priority and three-position limit; dividend, borrow and trade-P&L arithmetic; daily cash/equity and return reconciliation; exact m=3 accounting.

Round 4 pytest: **{tests['tests']} passed, {tests['failures']} failures, {tests['errors']} errors, {tests['skipped']} skipped**. Scope: the new evidence suite, not every legacy repository test. Import tests forbid directory creation and use a Windows-like work path; this verifies import safety, not a native Windows execution. All work paths use `R4_WORK_DIR`, default `artifacts/round4_work`; no import-time mkdir.

Five-worker separation: coordinator/integration and clean replay; raw-data snapshot audit; discovery-only freeze replay; portfolio scoring and daily-metric reconstruction; adversarial cash-flow audit and pytest. These are independent code paths and worker executions on shared data, not independent market replications. The clean-directory replay produced byte-identical trade-ledger and daily-equity CSVs and exactly equal portfolio metrics. Maximum primary-score difference was {artifacts.get('clean_replay.json',{}).get('max_primary_numeric_difference','not recorded')} (floating-point p-value rounding); no conclusion changed.

Round 3 correction: source inspection did **not** find a literal forced `control -> UNPROVEN` assignment; the control branch could emit LEAD, but used a stricter gate and the final summary omitted the signal. Those were substantive reporting/comparability deficits. A 64-row Bonferroni factor was conservative exploratory accounting, not arithmetic invalidity; the new m=3 family does not retroactively make the old period untouched.

## Reproduction and deliverables

`edge_exploit_round4.json` includes all Round 4 Python modules and tests under `reproduction_source`, immutable raw and derived CSV inputs, checksums, frozen discovery grid, attestations, complete executed OOS trade ledgers, entry fills and all daily strategy/benchmark equity observations. No download is needed to reproduce the included snapshot.

Extract sources with their repository-relative names, market CSVs and feature inputs into a work directory, and save the included freeze and freeze attestation there as JSON. Install numpy, pandas, scipy, pytest and yfinance. Set `R4_WORK_DIR`, then run:

```text
python scripts/round4_run.py --reuse-market-data --output-dir artifacts/round4_results
```

Existing freezes are hash-checked and not silently replaced. An alternate fresh work directory can rerun discovery and compare frozen rule definitions; generated timestamps differ. Code, price snapshot and floating-point environment determine reproducibility. Historical profitability and software checks are not prospective validation; the next defensible proof requires genuinely future, frozen observations.
"""
    (out/"edge_exploit_round4.md").write_text(text)
    print({"json_bytes":(out/"edge_exploit_round4.json").stat().st_size,
           "markdown_bytes":(out/"edge_exploit_round4.md").stat().st_size})
    return payload

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("--output-dir",type=Path,default=None)
    a=p.parse_args()
    run(a.output_dir or work_dir()/"deliverables")
