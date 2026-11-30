"""Independent macOS Python 3.9+ reproduction of sealed Biomni Round 7 (UNTOUCHED_12 C059)."""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys
from typing import Any, Dict, List

import numpy as np
import pandas as pd
from scipy import stats

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from round6_book import performance, portfolio  # noqa: E402
from round6_common import ASSETS as ALL_16, SYMBOLS as R6_SYMBOLS  # noqa: E402
from round6_statistics import cohorts, hac_se, wild_p  # noqa: E402

ROUND7_FREEZE_SHA256 = "611a3364ca9af53e66bf703b45bf9145d1cc8b51530499f08b7d405e110eef8c"
ROUND6_BOOK_SHA256 = "a48cae1526bc96179292a5cdefe8737c7d28b206be3dc1165ed8c4b1b5203b85"
UNTOUCHED_12: List[str] = [
    "IGV", "XBI", "IBB", "KBE", "XHB", "XME",
    "VNQ", "GDX", "EFA", "EWJ", "EWZ", "SLV",
]
C059_RULE: Dict[str, Any] = {
    "hypothesis": "R6_H3_PostPanic",
    "trigger": "panic",
    "credit_floor": -2.0,
    "rate_floor": -3.0,
    "gap_floor": -1.0,
    "variant": "first_up",
    "sizing": "inverse_vix",
    "candidate_id": "C059",
}


def compute_round7_metrics(trades: pd.DataFrame, do_inference: bool = True) -> Dict[str, Any]:
    c = cohorts(trades)
    g = trades.groupby("entry_day")
    n = len(c)
    capjk = float(((c.sum() - c) / (n - 1)).min())
    eqjk = float(((trades.net_pct.sum() - g.net_pct.sum()) / (len(trades) - g.size())).min())
    se = float(hac_se(c))
    out: Dict[str, Any] = {
        "n_trades": int(len(trades)),
        "n_entry_days": int(n),
        "capital_mean_pct": float(c.mean()),
        "equal_trade_exp_pct": float(trades.net_pct.mean()),
        "capital_jk_min_pct": capjk,
        "equal_trade_jk_min_pct": eqjk,
        "capital_hac_se_pct": se,
        "win_pct": float((trades.net_pct > 0).mean() * 100.0),
    }
    if do_inference:
        ph = float(stats.t.sf(np.mean(c) / se, len(c) - 1))
        pw = float(wild_p(c, nboot=20000, seed=441))
        out.update(p_hac=ph, p_wild=pw, p_primary=max(ph, pw))
    return out


def run_replay(allow_download: bool = False) -> Dict[str, Any]:
    book_sha = hashlib.sha256((SCRIPT_DIR / "round6_book.py").read_bytes()).hexdigest()
    if book_sha != ROUND6_BOOK_SHA256:
        raise RuntimeError(f"round6_book.py hash mismatch: {book_sha}")

    r6_root = REPO_ROOT / "artifacts" / "round6_work"
    r7_root = REPO_ROOT / "artifacts" / "round7_work"
    tgt_dir = r7_root / "target"
    tgt_dir.mkdir(parents=True, exist_ok=True)

    freeze_path = r7_root / "freeze_round7.json"
    if freeze_path.exists():
        actual_freeze_sha = hashlib.sha256(freeze_path.read_bytes()).hexdigest()
        if actual_freeze_sha != ROUND7_FREEZE_SHA256:
            raise RuntimeError(f"freeze_round7.json hash mismatch: {actual_freeze_sha}")

    for sym in UNTOUCHED_12:
        p = tgt_dir / f"{sym}.csv"
        if not p.exists():
            if not allow_download:
                raise FileNotFoundError(f"Missing target CSV {p}; pass --allow-download")
            import yfinance as yf
            q = yf.Ticker(sym).history(start="2006-01-01", end="2026-11-28", auto_adjust=False, actions=True)
            q.index.name = "timestamp"
            q.reset_index().to_csv(p, index=False)

    bars: Dict[str, pd.DataFrame] = {}
    for raw_sym in R6_SYMBOLS:
        name = raw_sym.replace("^", "")
        parts = [
            pd.read_csv(r6_root / "raw_discovery" / f"{name}.csv"),
            pd.read_csv(r6_root / "raw_holdout" / f"{name}.csv"),
        ]
        b = pd.concat(parts, ignore_index=True)
        b["day"] = pd.to_datetime(b.timestamp, utc=True).dt.strftime("%Y-%m-%d")
        b = b.rename(columns={k: k.lower().replace(" ", "_") for k in b.columns}).set_index("day").sort_index()
        b["dist"] = b.get("dividends", 0.0) + b.get("capital_gains", 0.0)
        bars[name] = b

    for sym in UNTOUCHED_12:
        b = pd.read_csv(tgt_dir / f"{sym}.csv")
        b["day"] = pd.to_datetime(b.timestamp, utc=True).dt.strftime("%Y-%m-%d")
        b = b.rename(columns={k: k.lower().replace(" ", "_") for k in b.columns}).set_index("day").sort_index()
        b["dist"] = b.get("dividends", 0.0) + b.get("capital_gains", 0.0)
        bars[sym] = b

    cal = bars["SPY"].index
    credit = bars["HYG"].close.reindex(cal) / bars["IEF"].close.reindex(cal)
    credit20 = (credit / credit.shift(20) - 1.0) * 100.0
    rate = bars["IEF"].close.reindex(cal)
    rate20 = (rate / rate.shift(20) - 1.0) * 100.0

    frames = []
    for sym in list(ALL_16) + UNTOUCHED_12:
        b = bars[sym].reindex(cal).copy()
        b["symbol"] = sym
        b["ret1"] = b.close.pct_change() * 100.0
        b["ret5"] = (b.close / b.close.shift(5) - 1.0) * 100.0
        b["sma20"] = b.close.rolling(20).mean()
        b["sma50"] = b.close.rolling(50).mean()
        b["vix"] = bars["VIX"].close.reindex(cal)
        b["vix3m"] = bars["VIX3M"].close.reindex(cal)
        b["vix_ratio"] = b.vix / b.vix3m
        b["credit20"] = credit20
        b["rate20"] = rate20
        b["gap_signal"] = (b.open / b.close.shift(1) - 1.0) * 100.0
        frames.append(b.reset_index())

    f = pd.concat(frames, ignore_index=True)
    f["day"] = f["day"].astype(str)
    market = {s: g.set_index("day").sort_index() for s, g in f.groupby("symbol", sort=False)}
    cash = bars["SHY"].reindex(cal).copy()
    bil = bars["BIL"].reindex(cal)
    use = bil.open.notna()
    cash.loc[use] = bil.loc[use]
    cash["cash_symbol"] = "SHY"
    cash.loc[use, "cash_symbol"] = "BIL"
    cash = cash[["cash_symbol", "open", "close", "dist"]]

    unguarded = {**C059_RULE, "credit_floor": None, "rate_floor": None}
    cases = [
        ("UNTOUCHED_RECENT_C059", UNTOUCHED_12, "2017-01-01", "2026-11-27", C059_RULE),
        ("UNTOUCHED_RECENT_UNGUARDED_CONTROL", UNTOUCHED_12, "2017-01-01", "2026-11-27", unguarded),
        ("UNTOUCHED_HISTORICAL_2008_2016_C059", UNTOUCHED_12, "2008-01-01", "2016-12-31", C059_RULE),
        ("ALL16_RECENT_C059", list(ALL_16), "2017-01-01", "2026-11-27", C059_RULE),
    ]

    summary_books: Dict[str, Dict[str, Any]] = {}
    for label, assets, start, end, rule in cases:
        summary_books[label] = {}
        for cm in ["ZERO", "BIL"]:
            for mult in [1, 2]:
                d, t, _ = portfolio(f, market, cash, assets, start, end, rule, 0.00082 * mult, cm)
                pf = performance(d)
                covid = d[(d["day"] >= "2020-02-19") & (d["day"] <= "2020-04-30")]
                covid_dd = float(((covid["equity"] / covid["equity"].cummax()) - 1.0).min() * 100.0) if len(covid) else None
                y2022 = d[(d["day"] >= "2022-01-01") & (d["day"] <= "2022-12-31")]
                ret_2022 = float((y2022["equity"].iloc[-1] / y2022["equity"].iloc[0] - 1.0) * 100.0) if len(y2022) else None
                st = compute_round7_metrics(t, do_inference=(cm == "ZERO" and mult == 1))
                summary_books[label][f"{cm}_X{mult}"] = {
                    **pf,
                    "covid_2020_maxdd_pct": covid_dd,
                    "return_2022_pct": ret_2022,
                    **st,
                }

    h1_z1 = summary_books["UNTOUCHED_RECENT_C059"]["ZERO_X1"]
    h1_z2 = summary_books["UNTOUCHED_RECENT_C059"]["ZERO_X2"]
    blocker_path = r7_root / "round7_execution_blocker.json"
    blocker = json.loads(blocker_path.read_text()) if blocker_path.exists() else None

    out = {
        "schema": "round7_summary/v1",
        "biomni_session_id": "sess_880f18ddf7f1",
        "freeze_sha256": ROUND7_FREEZE_SHA256,
        "original_book_sha256": book_sha,
        "feature_rows": int(len(f)),
        "spy_sessions": int(len(cal)),
        "confirmatory_universe": UNTOUCHED_12,
        "all16_universe": list(ALL_16),
        "confirmatory_m": 2,
        "books_attempted": 28,
        "long_only_books_completed": 16,
        "hedged_books_collateral_stopped": 12,
        "primary_h1": {
            "hypothesis": "R7_H1_Untouched12_LongOnly_C059",
            **h1_z1,
            "double_stress_capital_mean_pct": h1_z2["capital_mean_pct"],
            "double_stress_equal_trade_exp_pct": h1_z2["equal_trade_exp_pct"],
            "p_holm_m2_conservative": min(1.0, 2.0 * h1_z1["p_primary"]),
            "passes_unadjusted_005": bool(h1_z1["p_primary"] < 0.05),
            "passes_preregistered_numeric_gates": False,
            "out_of_universe_verdict": "UNPROVEN",
        },
        "primary_h2": {
            "hypothesis": "R7_H2_Untouched12_BetaHedged_C059",
            "status": "STOPPED_COLLATERAL_SHORTFALL",
            "stop_day": "2022-12-29",
            "stop_symbol": "GDX",
            "required_topup_usd": 481.9888981324257,
            "free_cash_usd": 190.79189863006832,
            "shortfall_usd": 291.1969995023574,
            "out_of_universe_verdict": "KILLED_COLLATERAL_SHORTFALL",
            "blocker_receipt": blocker,
        },
        "books": summary_books,
    }
    summary_path = REPO_ROOT / "artifacts" / "round7_summary.json"
    summary_path.write_text(json.dumps(out, indent=2) + "\n")
    return out


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-download", action="store_true")
    args = parser.parse_args()
    res = run_replay(allow_download=args.allow_download)
    print(
        json.dumps(
            {
                "feature_rows": res["feature_rows"],
                "n_trades": res["primary_h1"]["n_trades"],
                "n_entry_days": res["primary_h1"]["n_entry_days"],
                "capital_mean_pct": res["primary_h1"]["capital_mean_pct"],
                "p_primary": res["primary_h1"]["p_primary"],
                "p_holm_m2_conservative": res["primary_h1"]["p_holm_m2_conservative"],
                "verdict": res["primary_h1"]["out_of_universe_verdict"],
            },
            indent=2,
        )
    )
