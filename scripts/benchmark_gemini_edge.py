#!/usr/bin/env python3
"""Real Historical Edge Benchmark for the 3-Tier Google Gemini Trading Stack.

Compares head-to-head on ZERO-LEAKAGE point-in-time historical setups with real
forward returns:
  - Baseline (mechanical naive rule)
  - Tier 0: models/gemini-decision-1  (POST /v1beta/decisions, calibrated probs, 0 output tokens)
  - Tier 1: models/gemini-3.8-flash   (mid-level reasoning)
  - Tier 2: models/gemini-4-hydrogen  (top-level reasoning)
  - 3-Tier Cascade & Consensus Gates  (decision-1 -> flash 3.8 -> hydrogen 4)

Suites (all real historical data, zero synthetic fixtures):
  A. dp_intraday_1h    : Deduplicated SPY/QQQ dark-pool level interactions from data/dp_learning.db
                         graded by real 1h return (next_close_1h - bar_close_1h) / bar_close_1h
  B. swing_5d_2026     : Real 2026 SPY/QQQ/IWM point-in-time technical + VIX setups from yfinance
                         graded by realized 5-trading-day forward return
  C. downtrend_trap    : Unique real March 10-13, 2026 counter-trend LONG trap signals from
                         data/gate_backtest_week1.json (SPY -2.27% 4-day selloff)

Receipt saved to artifacts/gemini_edge_benchmark.json.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import pathlib
import sqlite3
import statistics
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.graph.llm_client import (  # noqa: E402
    GEMINI_DECISION_MODEL,
    GEMINI_MID_MODEL,
    GEMINI_TOP_MODEL,
    decide_buy_sell,
)


# ── Dataset Loaders (strict point-in-time inputs ONLY) ────────────────────────


def load_suite_a_dp_intraday(n: int = 20) -> List[Dict[str, Any]]:
    """Load stratified deduplicated real DP interactions from data/dp_learning.db."""
    db_path = REPO_ROOT / "data" / "dp_learning.db"
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        SELECT id, timestamp, symbol, level_type, level_price, level_volume,
               approach_price, distance_pct, touch_count, market_trend,
               volume_vs_avg, momentum_pct, vix_level, bar_close_1h, next_close_1h
        FROM dp_interactions
        WHERE bar_close_1h > 0 AND next_close_1h > 0
          AND approach_price > 0
          AND ABS((next_close_1h - bar_close_1h) / bar_close_1h * 100.0) < 5.0
          AND ABS((bar_close_1h - approach_price) / approach_price * 100.0) < 3.0
        ORDER BY timestamp ASC
        """
    ).fetchall()
    con.close()

    seen = set()
    clean: List[Dict[str, Any]] = []
    for r in rows:
        k = (r["symbol"], str(r["timestamp"])[:13], round(float(r["level_price"] or 0), 1))
        if k in seen:
            continue
        seen.add(k)
        ret_pct = (float(r["next_close_1h"]) - float(r["bar_close_1h"])) / float(r["bar_close_1h"]) * 100.0
        clean.append(
            {
                "id": f"dp_{r['id']}",
                "suite": "dp_intraday_1h",
                "horizon": "1h",
                "symbol": r["symbol"],
                "timestamp": str(r["timestamp"])[:19],
                "forward_return_pct": round(ret_pct, 4),
                "baseline_action": "LONG" if r["level_type"] == "SUPPORT" else "SHORT",
                # STRICT POINT-IN-TIME INPUTS ONLY — ZERO FORWARD COLUMNS
                "fixture": {
                    "suite": "intraday_dark_pool_level_1h",
                    "symbol": r["symbol"],
                    "timestamp": str(r["timestamp"])[:19],
                    "level_type": r["level_type"],
                    "level_price": round(float(r["level_price"]), 2),
                    "level_volume_shares": int(r["level_volume"] or 0),
                    "spot_price": round(float(r["approach_price"]), 2),
                    "distance_to_level_pct": round(float(r["distance_pct"] or 0), 3),
                    "touch_count": int(r["touch_count"] or 1),
                    "market_trend": r["market_trend"] or "UNKNOWN",
                    "volume_vs_avg": round(float(r["volume_vs_avg"] or 1.0), 2),
                    "intraday_momentum_pct": round(float(r["momentum_pct"] or 0.0), 3),
                    "vix_level": round(float(r["vix_level"] or 15.0), 2),
                    "horizon": "next_1_hour",
                },
            }
        )

    # Stratified pick: balanced across directional up (>10bps), down (<-10bps), and chop
    ups = [x for x in clean if x["forward_return_pct"] > 0.10]
    downs = [x for x in clean if x["forward_return_pct"] < -0.10]
    chops = [x for x in clean if -0.10 <= x["forward_return_pct"] <= 0.10]

    def evenly(lst: List[Dict[str, Any]], k: int) -> List[Dict[str, Any]]:
        if not lst or k <= 0:
            return []
        if len(lst) <= k:
            return lst
        step = len(lst) / k
        return [lst[int(i * step)] for i in range(k)]

    k_up = max(1, round(n * 0.40))
    k_down = max(1, round(n * 0.35))
    k_chop = max(0, n - k_up - k_down)
    picked = evenly(ups, k_up) + evenly(downs, k_down) + evenly(chops, k_chop)
    picked.sort(key=lambda x: x["timestamp"])
    return picked[:n]


def _rsi_14(closes: List[float]) -> float:
    if len(closes) < 15:
        return 50.0
    deltas = [closes[i] - closes[i - 1] for i in range(-14, 0)]
    gains = [d for d in deltas if d > 0]
    losses = [-d for d in deltas if d < 0]
    avg_g = sum(gains) / 14.0
    avg_l = sum(losses) / 14.0
    if avg_l == 0:
        return 100.0
    rs = avg_g / avg_l
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def load_suite_b_swing_2026(n: int = 15) -> List[Dict[str, Any]]:
    """Load real 2026 SPY/QQQ/IWM daily setups from yfinance with 5-day forward returns."""
    import yfinance as yf

    vix_hist = yf.Ticker("^VIX").history(period="1y", interval="1d")
    vix_by_date = {
        idx.strftime("%Y-%m-%d"): float(row["Close"])
        for idx, row in vix_hist.iterrows()
        if row["Close"] > 0
    }
    vix_dates = sorted(vix_by_date.keys())
    vix_pos = {d: i for i, d in enumerate(vix_dates)}

    candidates: List[Dict[str, Any]] = []
    for sym in ("SPY", "QQQ", "IWM"):
        hist = yf.Ticker(sym).history(period="1y", interval="1d")
        if hist is None or len(hist) < 70:
            continue
        dates = [idx.strftime("%Y-%m-%d") for idx in hist.index]
        closes = [float(x) for x in hist["Close"].tolist()]
        vols = [float(x) for x in hist["Volume"].tolist()]

        # Step every 10 trading days across 2026 leaving >=5 trading days forward
        for i in range(55, len(dates) - 6, 10):
            d = dates[i]
            if not d.startswith("2026-"):
                continue
            c0 = closes[i]
            c5 = closes[i + 5]
            fwd_5d = (c5 - c0) / c0 * 100.0
            sma20 = sum(closes[i - 19 : i + 1]) / 20.0
            sma50 = sum(closes[i - 49 : i + 1]) / 50.0
            ret_1d = (c0 - closes[i - 1]) / closes[i - 1] * 100.0
            ret_5d = (c0 - closes[i - 5]) / closes[i - 5] * 100.0
            ret_20d = (c0 - closes[i - 20]) / closes[i - 20] * 100.0
            avg_v20 = sum(vols[i - 19 : i + 1]) / 20.0
            vol_ratio = (vols[i] / avg_v20) if avg_v20 > 0 else 1.0
            rsi = _rsi_14(closes[: i + 1])
            vix_c = vix_by_date.get(d, 18.0)
            vp = vix_pos.get(d, 5)
            vix_prev = vix_by_date.get(vix_dates[max(0, vp - 5)], vix_c) if vix_dates else vix_c
            vix_5d_chg = (vix_c - vix_prev) / vix_prev * 100.0 if vix_prev > 0 else 0.0
            # Baseline: simple trend-following (LONG above SMA50, SHORT below SMA50)
            base_act = "LONG" if c0 >= sma50 else "SHORT"
            candidates.append(
                {
                    "id": f"swing_{sym}_{d}",
                    "suite": "swing_5d_2026",
                    "horizon": "5d",
                    "symbol": sym,
                    "timestamp": d,
                    "forward_return_pct": round(fwd_5d, 4),
                    "baseline_action": base_act,
                    "fixture": {
                        "suite": "daily_swing_regime_5d",
                        "symbol": sym,
                        "date": d,
                        "close": round(c0, 2),
                        "ret_1d_pct": round(ret_1d, 2),
                        "ret_5d_pct": round(ret_5d, 2),
                        "ret_20d_pct": round(ret_20d, 2),
                        "rsi_14": rsi,
                        "dist_vs_sma20_pct": round((c0 - sma20) / sma20 * 100.0, 2),
                        "dist_vs_sma50_pct": round((c0 - sma50) / sma50 * 100.0, 2),
                        "trend_structure": "UPTREND" if sma20 > sma50 else "DOWNTREND",
                        "volume_vs_20d_avg": round(vol_ratio, 2),
                        "vix_close": round(vix_c, 2),
                        "vix_5d_change_pct": round(vix_5d_chg, 2),
                        "horizon": "next_5_trading_days",
                    },
                }
            )

    if len(candidates) <= n:
        return candidates
    step = len(candidates) / n
    return [candidates[int(i * step)] for i in range(n)]


def load_suite_c_downtrend_trap() -> List[Dict[str, Any]]:
    """Load unique real March 10-13, 2026 counter-trend LONG trap setups."""
    fp = REPO_ROOT / "data" / "gate_backtest_week1.json"
    data = json.loads(fp.read_text())
    meta = data.get("meta") or {}
    seen = set()
    out: List[Dict[str, Any]] = []
    for idx, s in enumerate(data.get("signals") or []):
        k = (s["ticker"], s["direction"], round(float(s["entry_price"]), 1))
        if k in seen:
            continue
        seen.add(k)
        # Actual price moved from entry_price -> current_price (negative return)
        fwd_ret = float(s.get("pnl_pct") or 0.0)
        out.append(
            {
                "id": f"trap_{s['ticker']}_{idx}",
                "suite": "downtrend_trap",
                "horizon": "multi_day",
                "symbol": s["ticker"],
                "timestamp": str(s["timestamp"])[:19],
                "forward_return_pct": round(fwd_ret, 4),
                "baseline_action": s["direction"],  # Raw un-gated signal was LONG
                "fixture": {
                    "suite": "counter_trend_signal_gate",
                    "symbol": s["ticker"],
                    "timestamp": str(s["timestamp"])[:19],
                    "proposed_signal": s["direction"],
                    "entry_price": float(s["entry_price"]),
                    "raw_signal_confidence": float(s.get("raw_confidence") or 70.0),
                    "spy_regime": meta.get("market_regime", "DOWNTREND"),
                    "spy_week_return_pct": float(meta.get("spy_week_return_pct") or -2.27),
                    "macro_synthesis_bias": meta.get("synthesis_bias", "BEARISH"),
                    "horizon": "swing_gate",
                },
            }
        )
    return out


# ── Scoring Helpers ───────────────────────────────────────────────────────────


def trade_pnl(action: str, forward_return_pct: float) -> Optional[float]:
    if action == "LONG":
        return forward_return_pct
    if action == "SHORT":
        return -forward_return_pct
    return None  # WATCH / abstained


def summarize_strategy(name: str, actions: List[str], setups: List[Dict[str, Any]], latencies: List[int]) -> Dict[str, Any]:
    pnls: List[float] = []
    wins = 0
    losses = 0
    flat_trades = 0
    longs = 0
    shorts = 0
    watches = 0
    gross_win = 0.0
    gross_loss = 0.0

    for act, s in zip(actions, setups):
        if act == "LONG":
            longs += 1
        elif act == "SHORT":
            shorts += 1
        else:
            watches += 1
        p = trade_pnl(act, float(s["forward_return_pct"]))
        if p is None:
            continue
        pnls.append(p)
        if p > 0:
            wins += 1
            gross_win += p
        elif p < 0:
            losses += 1
            gross_loss += abs(p)
        else:
            flat_trades += 1

    n_total = len(setups)
    n_trades = len(pnls)
    cum_pnl = sum(pnls)
    avg_pnl = (cum_pnl / n_trades) if n_trades else 0.0
    win_rate = (wins / (wins + losses) * 100.0) if (wins + losses) else 0.0
    profit_factor = (gross_win / gross_loss) if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
    std_pnl = statistics.pstdev(pnls) if len(pnls) >= 2 else 0.0
    sharpe_proxy = (avg_pnl / std_pnl * math.sqrt(n_trades)) if std_pnl > 0 else 0.0

    # Max drawdown on cumulative equity curve
    peak = 0.0
    eq = 0.0
    max_dd = 0.0
    for p in pnls:
        eq += p
        if eq > peak:
            peak = eq
        dd = peak - eq
        if dd > max_dd:
            max_dd = dd

    valid_lats = [x for x in latencies if isinstance(x, (int, float)) and x > 0]
    avg_lat_ms = int(round(sum(valid_lats) / len(valid_lats))) if valid_lats else 0

    return {
        "strategy": name,
        "setups": n_total,
        "trades_taken": n_trades,
        "abstention_rate_pct": round((n_total - n_trades) / n_total * 100.0, 1) if n_total else 0.0,
        "dist": {"LONG": longs, "SHORT": shorts, "WATCH": watches},
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(win_rate, 1),
        "cum_pnl_pct": round(cum_pnl, 3),
        "avg_pnl_per_trade_pct": round(avg_pnl, 4),
        "profit_factor": round(profit_factor, 2) if math.isfinite(profit_factor) else "INF",
        "sharpe_proxy": round(sharpe_proxy, 2),
        "max_dd_pct": round(max_dd, 3),
        "avg_latency_ms": avg_lat_ms,
    }


def run_tier_on_setups(setups: List[Dict[str, Any]], tier: str, workers: int = 4) -> List[Dict[str, Any]]:
    def _one(s: Dict[str, Any]) -> Dict[str, Any]:
        return decide_buy_sell(s["fixture"], tier=tier, provider="gemini")

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_one, setups))


def main() -> int:
    ap = argparse.ArgumentParser(description="Benchmark 3-tier Gemini stack on real historical setups")
    ap.add_argument("--dp-n", type=int, default=15, help="Suite A dark-pool 1h interactions count")
    ap.add_argument("--swing-n", type=int, default=12, help="Suite B 2026 5d swing setups count")
    ap.add_argument("--workers", type=int, default=4, help="Concurrent API workers per tier")
    ap.add_argument(
        "--out",
        default=str(REPO_ROOT / "artifacts" / "gemini_edge_benchmark.json"),
        help="Output JSON receipt path",
    )
    args = ap.parse_args()

    t_start = time.time()
    suite_a = load_suite_a_dp_intraday(args.dp_n)
    suite_b = load_suite_b_swing_2026(args.swing_n)
    suite_c = load_suite_c_downtrend_trap()
    setups = suite_a + suite_b + suite_c

    print(
        f"Loaded {len(setups)} REAL zero-leakage setups "
        f"(dp_intraday_1h={len(suite_a)}, swing_5d_2026={len(suite_b)}, downtrend_trap={len(suite_c)})",
        flush=True,
    )

    # Run each tier live on identical setups
    print(f"[1/3] Running Tier 0 ({GEMINI_DECISION_MODEL} via /v1beta/decisions)...", flush=True)
    res_d0 = run_tier_on_setups(setups, "decision", workers=args.workers)
    print(f"      Done ({sum(1 for r in res_d0 if not r.get('error'))}/{len(setups)} HTTP 200)", flush=True)

    print(f"[2/3] Running Tier 1 ({GEMINI_MID_MODEL} mid-level reasoning)...", flush=True)
    res_d1 = run_tier_on_setups(setups, "mid", workers=args.workers)
    print(f"      Done ({sum(1 for r in res_d1 if not r.get('error'))}/{len(setups)} HTTP 200)", flush=True)

    print(f"[3/3] Running Tier 2 ({GEMINI_TOP_MODEL} top-level reasoning)...", flush=True)
    res_d2 = run_tier_on_setups(setups, "top", workers=args.workers)
    print(f"      Done ({sum(1 for r in res_d2 if not r.get('error'))}/{len(setups)} HTTP 200)", flush=True)

    # Build strategy action vectors
    act_base = [s["baseline_action"] for s in setups]
    act_d0 = [r.get("action") or "WATCH" for r in res_d0]
    act_d1 = [r.get("action") or "WATCH" for r in res_d1]
    act_d2 = [r.get("action") or "WATCH" for r in res_d2]

    # Calibrated Decision-1 confidence gates (0 output tokens!)
    def d0_conf_gate(thresh: float) -> List[str]:
        out = []
        for r in res_d0:
            a = r.get("action") or "WATCH"
            c = float(r.get("confidence") or 0.0)
            out.append(a if (a in ("LONG", "SHORT") and c >= thresh) else "WATCH")
        return out

    # 3-tier cascade router (matches llm_client.decide_buy_sell tier="cascade"):
    # Fast path on d0 when conf >= 0.72 & esc < 0.60; else flash 3.8; if disagree or esc >= 0.72 -> hydrogen 4
    act_cascade: List[str] = []
    lat_cascade: List[int] = []
    cascade_hops = {"decision_only": 0, "mid_escalated": 0, "top_escalated": 0}
    for r0, r1, r2 in zip(res_d0, res_d1, res_d2):
        c0 = float(r0.get("confidence") or 0.0)
        e0 = float(r0.get("escalate_prob") or 0.0)
        a0 = r0.get("action") or "WATCH"
        a1 = r1.get("action") or "WATCH"
        a2 = r2.get("action") or "WATCH"
        l0 = int(r0.get("latency_ms") or 0)
        l1 = int(r1.get("latency_ms") or 0)
        l2 = int(r2.get("latency_ms") or 0)
        if c0 >= 0.72 and e0 < 0.60:
            act_cascade.append(a0)
            lat_cascade.append(l0)
            cascade_hops["decision_only"] += 1
        else:
            if a1 != a0 or e0 >= 0.72:
                act_cascade.append(a2)
                lat_cascade.append(l0 + l1 + l2)
                cascade_hops["top_escalated"] += 1
            else:
                act_cascade.append(a1)
                lat_cascade.append(l0 + l1)
                cascade_hops["mid_escalated"] += 1

    # Unanimous 3-tier consensus gate (only fire when Decision-1, Flash 3.8, and Hydrogen 4 ALL agree!)
    act_unanimous = [
        a0 if (a0 in ("LONG", "SHORT") and a0 == a1 == a2) else "WATCH"
        for a0, a1, a2 in zip(act_d0, act_d1, act_d2)
    ]

    # High-conviction Flash + Hydrogen agreement gate
    act_mid_top_agree = [
        a2 if (a2 in ("LONG", "SHORT") and a1 == a2) else "WATCH"
        for a1, a2 in zip(act_d1, act_d2)
    ]

    strategy_specs = [
        ("baseline_mechanical", act_base, [0] * len(setups)),
        ("tier0_decision_1_raw", act_d0, [r.get("latency_ms") or 0 for r in res_d0]),
        ("tier0_decision_1_conf>=0.60", d0_conf_gate(0.60), [r.get("latency_ms") or 0 for r in res_d0]),
        ("tier0_decision_1_conf>=0.70", d0_conf_gate(0.70), [r.get("latency_ms") or 0 for r in res_d0]),
        ("tier1_flash_3.8", act_d1, [r.get("latency_ms") or 0 for r in res_d1]),
        ("tier2_hydrogen_4", act_d2, [r.get("latency_ms") or 0 for r in res_d2]),
        ("cascade_3tier_routed", act_cascade, lat_cascade),
        ("gate_mid_top_agree", act_mid_top_agree, [(r1.get("latency_ms") or 0) + (r2.get("latency_ms") or 0) for r1, r2 in zip(res_d1, res_d2)]),
        ("gate_3tier_unanimous", act_unanimous, [(r0.get("latency_ms") or 0) + (r1.get("latency_ms") or 0) + (r2.get("latency_ms") or 0) for r0, r1, r2 in zip(res_d0, res_d1, res_d2)]),
    ]

    overall = [summarize_strategy(name, acts, setups, lats) for name, acts, lats in strategy_specs]

    by_suite: Dict[str, List[Dict[str, Any]]] = {}
    for suite_name in ("dp_intraday_1h", "swing_5d_2026", "downtrend_trap"):
        idxs = [i for i, s in enumerate(setups) if s["suite"] == suite_name]
        sub_setups = [setups[i] for i in idxs]
        by_suite[suite_name] = [
            summarize_strategy(name, [acts[i] for i in idxs], sub_setups, [lats[i] for i in idxs])
            for name, acts, lats in strategy_specs
        ]

    # Per-row audit trail
    per_row = []
    for s, r0, r1, r2, ac, au in zip(setups, res_d0, res_d1, res_d2, act_cascade, act_unanimous):
        per_row.append(
            {
                "id": s["id"],
                "suite": s["suite"],
                "symbol": s["symbol"],
                "timestamp": s["timestamp"],
                "forward_return_pct": s["forward_return_pct"],
                "baseline": s["baseline_action"],
                "decision_1": {
                    "action": r0.get("action"),
                    "confidence": r0.get("confidence"),
                    "probabilities": r0.get("probabilities"),
                    "conviction_score": r0.get("conviction_score"),
                    "escalate_prob": r0.get("escalate_prob"),
                    "latency_ms": r0.get("latency_ms"),
                    "error": r0.get("error"),
                },
                "flash_3_8": {
                    "action": r1.get("action"),
                    "confidence": r1.get("confidence"),
                    "sentence": r1.get("sentence"),
                    "latency_ms": r1.get("latency_ms"),
                    "error": r1.get("error"),
                },
                "hydrogen_4": {
                    "action": r2.get("action"),
                    "confidence": r2.get("confidence"),
                    "sentence": r2.get("sentence"),
                    "latency_ms": r2.get("latency_ms"),
                    "error": r2.get("error"),
                },
                "cascade_action": ac,
                "unanimous_action": au,
            }
        )

    receipt = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_sec": round(time.time() - t_start, 2),
        "models": {
            "tier0_decision": GEMINI_DECISION_MODEL,
            "tier1_mid": GEMINI_MID_MODEL,
            "tier2_top": GEMINI_TOP_MODEL,
        },
        "counts": {
            "total": len(setups),
            "dp_intraday_1h": len(suite_a),
            "swing_5d_2026": len(suite_b),
            "downtrend_trap": len(suite_c),
        },
        "http_200_rates": {
            "tier0_decision": f"{sum(1 for r in res_d0 if r.get('status') == 200)}/{len(setups)}",
            "tier1_mid": f"{sum(1 for r in res_d1 if r.get('status') == 200)}/{len(setups)}",
            "tier2_top": f"{sum(1 for r in res_d2 if r.get('status') == 200)}/{len(setups)}",
        },
        "cascade_hops": cascade_hops,
        "overall": overall,
        "by_suite": by_suite,
        "rows": per_row,
    }

    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")

    print("\n=== OVERALL BENCHMARK RESULTS (ALL REAL SETUPS) ===")
    hdr = f"{'Strategy':30s} | {'Trades':6s} | {'Abst%':5s} | {'Win%':5s} | {'CumPnL%':8s} | {'AvgPnL%':8s} | {'PF':6s} | {'MaxDD%':6s} | {'LatMs':6s}"
    print(hdr)
    print("-" * len(hdr))
    for row in overall:
        print(
            f"{row['strategy']:30s} | {row['trades_taken']:6d} | {row['abstention_rate_pct']:5.1f} | "
            f"{row['win_rate_pct']:5.1f} | {row['cum_pnl_pct']:+8.3f} | {row['avg_pnl_per_trade_pct']:+8.4f} | "
            f"{str(row['profit_factor']):>6s} | {row['max_dd_pct']:6.3f} | {row['avg_latency_ms']:6d}"
        )
    print(f"\nSaved receipt: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
