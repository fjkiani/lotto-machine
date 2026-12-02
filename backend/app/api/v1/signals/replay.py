"""GET /signals/replay — 1m bar-by-bar session replay + signal alignment & historical crisis PIT."""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from fastapi import HTTPException, Query

from .router import router

logger = logging.getLogger(__name__)

# signals/replay.py → parents[5] = repo root
_REPO_ROOT = Path(__file__).resolve().parents[5]
_FIXTURE_PATH = (
    _REPO_ROOT / "tests" / "fixtures" / "real_historical_crisis_ohlcv.json"
)
_DATA_DIR = _REPO_ROOT / "data"

# Canonical window id → default PIT day (matches crisis pytest anchors)
REPLAY_WINDOW_DEFAULT_AS_OF = {
    "GFC_2008": "2008-10-13",
    "COVID_2020": "2020-03-16",
    "RATES_2022": "2022-06-13",
    "YEN_CARRY_2024": "2024-08-05",
}

_VOL_SYMS = frozenset({"VIX", "VIX3M"})
_CREDIT_SYMS = frozenset({"HYG", "IEF"})


def _align_signal_to_tape(
    bars: pd.DataFrame,
    direction: str,
    signal_ts_iso: Optional[str] = None,
    explicit_entry: Optional[float] = None,
) -> Dict[str, Any]:
    """Align a recorded directional signal or order against 1m OHLCV session bars."""
    if bars is None or bars.empty:
        return {"aligned": False, "reason": "no_1m_bars_for_date"}

    sub = bars
    matched_ts = str(bars.index[0])
    if signal_ts_iso:
        try:
            ts = pd.Timestamp(signal_ts_iso)
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            idx_utc = bars.index.tz_convert("UTC") if bars.index.tzinfo else bars.index.tz_localize("UTC")
            after = bars[idx_utc >= ts]
            if not after.empty:
                sub = after
                matched_ts = str(sub.index[0])
        except Exception:
            pass

    entry = float(explicit_entry) if (explicit_entry and explicit_entry > 0) else float(sub["Open"].iloc[0])
    close_px = float(bars["Close"].iloc[-1])
    post_high = float(sub["High"].max())
    post_low = float(sub["Low"].min())
    is_short = str(direction or "").upper() in ("SHORT", "SELL")

    if is_short:
        pnl_close_pct = ((entry - close_px) / entry) * 100.0
        mfe_pct = ((entry - post_low) / entry) * 100.0
        mae_pct = ((entry - post_high) / entry) * 100.0
    else:
        pnl_close_pct = ((close_px - entry) / entry) * 100.0
        mfe_pct = ((post_high - entry) / entry) * 100.0
        mae_pct = ((post_low - entry) / entry) * 100.0

    verdict = "WIN" if pnl_close_pct > 0.1 else ("LOSS" if pnl_close_pct < -0.1 else "FLAT")
    return {
        "aligned": True,
        "matched_bar_time": matched_ts,
        "entry_price": round(entry, 2),
        "session_close": round(close_px, 2),
        "post_entry_high": round(post_high, 2),
        "post_entry_low": round(post_low, 2),
        "pnl_to_close_pct": round(pnl_close_pct, 2),
        "mfe_pct": round(mfe_pct, 2),
        "mae_pct": round(mae_pct, 2),
        "verdict": verdict,
    }


def _run_session_replay_and_align(date_str: str, requested_symbols: Optional[str]) -> Dict[str, Any]:
    """Run real 1m bar-by-bar SessionReplayer for YYYY-MM-DD and align recorded signals/orders."""
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid date={date_str!r}; expected YYYY-MM-DD") from exc

    from backtesting.engine.replayer import SessionReplayer
    from backend.app.signals.classifier import classify_alert
    from backend.app.signals.sources.alert_db_source import _resolve_db_path

    # 1. Load recorded alerts for date_str from alerts_history.db
    recorded_alerts: List[Dict[str, Any]] = []
    alerts_path = _resolve_db_path()
    if alerts_path and Path(alerts_path).is_file():
        with sqlite3.connect(str(alerts_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT rowid AS id, * FROM alerts WHERE timestamp LIKE ? ORDER BY timestamp ASC",
                (f"{date_str}%",),
            ).fetchall()
            recorded_alerts = [dict(r) for r in rows]

    # 2. Load recorded C059/Regime evaluations & Alpaca orders for date_str from zeta_trading_ledger.db
    ledger_path = _DATA_DIR / "zeta_trading_ledger.db"
    alpaca_orders: List[Dict[str, Any]] = []
    regime_evals: List[Dict[str, Any]] = []
    if ledger_path.is_file():
        with sqlite3.connect(str(ledger_path)) as conn:
            conn.row_factory = sqlite3.Row
            try:
                alpaca_orders = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM alpaca_orders_audit WHERE signal_day = ? OR created_at LIKE ? ORDER BY id ASC",
                        (date_str, f"{date_str}%"),
                    ).fetchall()
                ]
            except sqlite3.Error:
                pass
            try:
                regime_evals = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT signal_day, universe, vix, vix3m, c059_macro_gate_pass, actionable_c059_symbols, actionable_h1_symbols, actionable_h3_symbols, vetoed_h2_symbols FROM regime_edge_evaluations WHERE signal_day = ? OR evaluated_at LIKE ? ORDER BY id DESC",
                        (date_str, f"{date_str}%"),
                    ).fetchall()
                ]
            except sqlite3.Error:
                pass

    # 3. Load Gate outcomes & Snapshot wall diagnostics for date_str
    gate_summary: Dict[str, Any] = {"total_outcomes": 0, "blocked": 0, "allowed": 0, "reasons": {}}
    day_outcomes: List[Dict[str, Any]] = []
    gate_file = _DATA_DIR / "gate_outcomes.json"
    if gate_file.is_file():
        try:
            raw_outcomes = json.loads(gate_file.read_text(encoding="utf-8"))
            day_outcomes = [
                o for o in (raw_outcomes if isinstance(raw_outcomes, list) else [])
                if str(o.get("timestamp") or o.get("date") or "").startswith(date_str)
            ]
            gate_summary["total_outcomes"] = len(day_outcomes)
            for o in day_outcomes:
                blocked = bool(o.get("blocked", o.get("result") == "BLOCKED" or o.get("outcome") == "BLOCKED"))
                if blocked:
                    gate_summary["blocked"] += 1
                else:
                    gate_summary["allowed"] += 1
                reason = str(o.get("reason") or o.get("block_reason") or o.get("result") or o.get("verdict") or "unspecified")
                gate_summary["reasons"][reason] = gate_summary["reasons"].get(reason, 0) + 1
        except Exception:
            pass

    snap_file = _DATA_DIR / "snapshot_history" / f"{date_str}.jsonl"
    snapshot_audit: Dict[str, Any] = {"bars_recorded": 0, "thesis_invalid_bars": 0, "inverted_wall_bars": 0}
    if snap_file.is_file():
        try:
            for line in snap_file.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                s = json.loads(line)
                snapshot_audit["bars_recorded"] += 1
                if s.get("thesis_valid") is False:
                    snapshot_audit["thesis_invalid_bars"] += 1
                cw = float(s.get("spy_call_wall") or 0)
                pw = float(s.get("spy_put_wall") or 0)
                if cw > 0 and pw > 0 and pw > cw:
                    snapshot_audit["inverted_wall_bars"] += 1
        except Exception:
            pass

    # 4. Determine symbol universe to pull 1m bars & run SessionReplayer
    if requested_symbols:
        replay_syms = [s.strip().upper() for s in requested_symbols.split(",") if s.strip()]
    else:
        replay_syms = ["SPY", "QQQ", "IWM"]
        for o in alpaca_orders:
            sym = str(o.get("symbol") or "").strip().upper()
            if sym and sym not in replay_syms:
                replay_syms.append(sym)
        for ev in regime_evals:
            for col in ("actionable_c059_symbols", "actionable_h1_symbols", "actionable_h3_symbols"):
                try:
                    for sym in json.loads(ev.get(col) or "[]"):
                        sym_u = str(sym).strip().upper()
                        if sym_u and sym_u not in replay_syms:
                            replay_syms.append(sym_u)
                except Exception:
                    pass
        for a in recorded_alerts:
            for sym in str(a.get("symbol") or "").split(","):
                sym_u = sym.strip().upper()
                if sym_u and len(sym_u) <= 5 and sym_u.isalpha() and sym_u not in replay_syms:
                    replay_syms.append(sym_u)

    replayer = SessionReplayer(symbols=replay_syms[:10])
    replay_result = replayer.replay_session(date_str, fast_pit=True)

    # 5. Fetch 1m bars cache from MarketDataProvider to align recorded alerts + Alpaca orders
    bars_by_sym: Dict[str, pd.DataFrame] = {}
    tape_summary: Dict[str, Any] = {}
    for sym in replay_syms[:10]:
        df = replayer.market_provider.get_historical_bars(sym, date_str, interval="1m")
        if df is not None and not df.empty:
            bars_by_sym[sym] = df
            op = float(df["Open"].iloc[0])
            cl = float(df["Close"].iloc[-1])
            hi = float(df["High"].max())
            lo = float(df["Low"].min())
            tape_summary[sym] = {
                "bars_1m": int(len(df)),
                "open": round(op, 2),
                "high": round(hi, 2),
                "low": round(lo, 2),
                "close": round(cl, 2),
                "session_return_pct": round(((cl - op) / op) * 100.0, 2) if op > 0 else 0.0,
            }

    # 6. Align recorded directional signals (Alerts DB + Regime C059 + Gate Outcomes) + Alpaca executions to 1m tape
    aligned_signals: List[Dict[str, Any]] = []
    seen_sig_keys = set()
    for a in recorded_alerts:
        at = str(a.get("alert_type") or "")
        desc = str(a.get("description") or a.get("content") or a.get("title") or "")
        action, _ = classify_alert(at, desc)
        if action not in ("LONG", "SHORT"):
            continue
        for sym in str(a.get("symbol") or "SPY").split(","):
            sym_u = sym.strip().upper()
            if not sym_u:
                continue
            dedup_k = ("alert", sym_u, at, action, str(a.get("timestamp") or "")[:16])
            if dedup_k in seen_sig_keys:
                continue
            seen_sig_keys.add(dedup_k)
            alignment = _align_signal_to_tape(bars_by_sym.get(sym_u), action, a.get("timestamp"))
            aligned_signals.append({
                "source": "alerts_history_db",
                "symbol": sym_u,
                "signal_type": at,
                "action": action,
                "gated_blocked": False,
                "timestamp": a.get("timestamp"),
                "title": a.get("title"),
                **alignment,
            })

    # Include actionable C059 / H1 / H3 signals recorded in regime_edge_evaluations
    for ev in regime_evals:
        for col, stype in (
            ("actionable_c059_symbols", "C059_STRICT_LONG"),
            ("actionable_h1_symbols", "H1_CAPITULATION_LONG"),
            ("actionable_h3_symbols", "H3_HIGH_VIX_MEANREV_LONG"),
        ):
            try:
                syms = json.loads(ev.get(col) or "[]")
            except Exception:
                syms = []
            for sym in syms:
                sym_u = str(sym).strip().upper()
                dedup_k = ("regime", sym_u, stype, "LONG")
                if not sym_u or dedup_k in seen_sig_keys:
                    continue
                seen_sig_keys.add(dedup_k)
                alignment = _align_signal_to_tape(bars_by_sym.get(sym_u), "LONG", f"{date_str}T09:30:00-05:00")
                aligned_signals.append({
                    "source": "regime_edge_evaluations",
                    "symbol": sym_u,
                    "signal_type": stype,
                    "action": "LONG",
                    "gated_blocked": False,
                    "universe": ev.get("universe"),
                    "timestamp": f"{date_str}T09:30:00-05:00",
                    **alignment,
                })

    # Include deduplicated intraday signals recorded in gate_outcomes.json (first entry per ticker+direction+hour)
    for o in day_outcomes:
        sym_u = str(o.get("ticker") or o.get("symbol") or "").strip().upper()
        direction = str(o.get("direction") or "").strip().upper()
        if not sym_u or direction not in ("LONG", "SHORT"):
            continue
        ts_str = str(o.get("timestamp") or date_str)
        hour_bucket = ts_str[:13]
        dedup_k = ("gate", sym_u, direction, hour_bucket)
        if dedup_k in seen_sig_keys:
            continue
        seen_sig_keys.add(dedup_k)
        ep = float(o.get("entry_price") or 0)
        alignment = _align_signal_to_tape(
            bars_by_sym.get(sym_u),
            direction,
            ts_str,
            explicit_entry=ep if ep > 0 else None,
        )
        aligned_signals.append({
            "source": "gate_outcomes",
            "symbol": sym_u,
            "signal_type": f"GATE_{o.get('result') or 'SIGNAL'}",
            "action": direction,
            "gated_blocked": bool(o.get("blocked", False)),
            "timestamp": ts_str,
            **alignment,
        })

    aligned_orders: List[Dict[str, Any]] = []
    for o in alpaca_orders:
        sym_u = str(o.get("symbol") or "").strip().upper()
        side = "SHORT" if str(o.get("side") or "").lower() == "sell" else "LONG"
        fill_px = float(o.get("filled_avg_price") or o.get("ref_price") or 0)
        alignment = _align_signal_to_tape(
            bars_by_sym.get(sym_u),
            side,
            o.get("created_at"),
            explicit_entry=fill_px if fill_px > 0 else None,
        )
        aligned_orders.append({
            "client_order_id": o.get("client_order_id"),
            "alpaca_order_id": o.get("alpaca_order_id"),
            "symbol": sym_u,
            "side": o.get("side"),
            "strategy_leg": o.get("strategy_leg"),
            "status": o.get("status"),
            "dry_run": bool(o.get("dry_run")),
            "qty": o.get("qty"),
            "filled_qty": o.get("filled_qty"),
            "filled_avg_price": o.get("filled_avg_price"),
            "ref_price": o.get("ref_price"),
            **alignment,
        })

    aligned_wins = sum(1 for x in aligned_signals if x.get("verdict") == "WIN")
    aligned_losses = sum(1 for x in aligned_signals if x.get("verdict") == "LOSS")

    return {
        "mode": "session_replay",
        "date": date_str,
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "symbols_replayed": list(tape_summary.keys()),
        "session_tape_1m": tape_summary,
        "recorded_signals_alignment": {
            "raw_alerts_on_date": len(recorded_alerts),
            "directional_signals_aligned": len(aligned_signals),
            "wins": aligned_wins,
            "losses": aligned_losses,
            "win_rate_pct": round(aligned_wins / (aligned_wins + aligned_losses) * 100.0, 1)
            if (aligned_wins + aligned_losses) > 0
            else 0.0,
            "signals": aligned_signals,
        },
        "alpaca_orders_alignment": {
            "orders_count": len(aligned_orders),
            "orders": aligned_orders,
        },
        "regime_c059_evaluations": regime_evals,
        "gate_and_guardian_audit": {
            "gate_outcomes": gate_summary,
            "intraday_snapshots": snapshot_audit,
        },
        "bar_by_bar_detector_replay": replay_result,
    }


def _load_crisis_pit(
    window_id: str,
    as_of_day: str,
) -> Tuple[Dict[str, pd.DataFrame], pd.Series, pd.Series]:
    if not _FIXTURE_PATH.is_file():
        raise FileNotFoundError(f"crisis fixture missing: {_FIXTURE_PATH}")
    with _FIXTURE_PATH.open(encoding="utf-8") as handle:
        root = json.load(handle)
    windows = root.get("windows") or {}
    if window_id not in windows:
        raise KeyError(
            f"unknown replay_window={window_id!r}; "
            f"known={sorted(windows.keys())}"
        )
    series = windows[window_id]["series"]
    data: Dict[str, pd.DataFrame] = {}
    for sym, bars in series.items():
        rows = [b for b in bars if b["day"] <= as_of_day]
        if not rows:
            raise ValueError(f"{window_id}/{sym}: no rows on or before {as_of_day}")
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["day"])
        df = df.set_index("date")[["open", "high", "low", "close", "volume"]]
        data[sym] = df

    def _close_series(sym: str) -> pd.Series:
        idx = [i.strftime("%Y-%m-%d") for i in data[sym].index]
        return pd.Series(data[sym]["close"].astype(float).values, index=idx)

    return data, _close_series("VIX"), _close_series("VIX3M")


@router.get("/signals/replay")
def get_signals_historical_replay(
    replay_window: Optional[str] = Query(
        None,
        description="GFC_2008 | COVID_2020 | RATES_2022 | YEN_CARRY_2024 | SESSION",
    ),
    date: Optional[str] = Query(
        None,
        description="Session date YYYY-MM-DD for 1m bar-by-bar market replay + recorded signal alignment",
    ),
    as_of: Optional[str] = Query(
        None,
        description="PIT calendar day YYYY-MM-DD (defaults per crisis window, or alias for date when replay_window=SESSION)",
    ),
    symbols: Optional[str] = Query(
        None,
        description="Optional CSV of symbols to replay",
    ),
):
    """
    Dual-capable honest market replay:
      1) Session Replay (`?date=YYYY-MM-DD` or `?replay_window=SESSION&as_of=YYYY-MM-DD`):
         Replays 1m OHLCV bars through SessionReplayer detectors AND aligns all recorded
         signals/orders from `alerts_history.db`, `zeta_trading_ledger.db`, and `gate_outcomes.json`.
      2) Historical Crisis PIT (`?replay_window=GFC_2008|COVID_2020|RATES_2022|YEN_CARRY_2024`):
         Evaluates point-in-time regime & C059 gates from committed OHLCV fixture.
    """
    window_raw = (replay_window or "").strip().upper()
    session_date = (date or "").strip() or (as_of.strip() if (as_of and window_raw in ("", "SESSION")) else "")
    if session_date and (not window_raw or window_raw == "SESSION"):
        return _run_session_replay_and_align(session_date, symbols)

    if not window_raw:
        raise HTTPException(
            status_code=400,
            detail=(
                "Provide ?date=YYYY-MM-DD for 1m session replay + signal alignment, "
                f"or ?replay_window= one of {sorted(REPLAY_WINDOW_DEFAULT_AS_OF)}"
            ),
        )

    window_id = window_raw
    # Accept COVID_2020_03-style aliases → COVID_2020
    if window_id not in REPLAY_WINDOW_DEFAULT_AS_OF:
        for known in REPLAY_WINDOW_DEFAULT_AS_OF:
            if window_id.startswith(known):
                window_id = known
                break
    if window_id not in REPLAY_WINDOW_DEFAULT_AS_OF:
        raise HTTPException(
            status_code=400,
            detail=(
                f"replay_window must be one of {sorted(REPLAY_WINDOW_DEFAULT_AS_OF)}; "
                f"got {replay_window!r}"
            ),
        )

    as_of_day = (as_of or REPLAY_WINDOW_DEFAULT_AS_OF[window_id]).strip()
    try:
        data, vix, vix3m = _load_crisis_pit(window_id, as_of_day)
    except (FileNotFoundError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    equity_syms = [
        s
        for s in data.keys()
        if s not in _VOL_SYMS and s not in _CREDIT_SYMS
    ]
    if symbols:
        want = [s.strip().upper() for s in symbols.split(",") if s.strip()]
        missing = [s for s in want if s not in data or s in _VOL_SYMS]
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"symbols not in fixture window {window_id}: {missing}",
            )
        eval_syms = [s for s in want if s not in _CREDIT_SYMS]
    else:
        eval_syms = equity_syms

    from backend.app.signals import high_vix_regime_engine as hve
    from backend.app.signals.credit_cascade_monitor import compute_credit_cascade_telemetry
    from live_monitoring.core.risk_manager import RiskLimits, RiskManager

    tel = compute_credit_cascade_telemetry(
        as_of_day=as_of_day,
        hyg_override=data["HYG"],
        ief_override=data["IEF"],
        vix_override=vix,
        allow_network=False,
    )

    edge = hve.evaluate_regime_edge(
        symbols=eval_syms,
        data_override=data,
        vix_override=vix,
        vix3m_override=vix3m,
        hyg_override=data["HYG"],
        ief_override=data["IEF"],
        include_gemini_decision=False,
    )

    sample_vets = []
    for sym, action in (("SPY", "LONG"), ("SPY", "SHORT"), ("TLT", "LONG")):
        if sym not in data:
            continue
        vet = hve.vet_proposed_trade(
            sym,
            action,
            kill_count=0,
            data_override=data,
            vix_override=vix,
            vix3m_override=vix3m,
            enforce_c059_gate=True,
            credit_telemetry=tel,
        )
        sample_vets.append(
            {
                "symbol": sym,
                "proposed_action": action,
                "approved": vet.get("approved"),
                "veto_reason": vet.get("veto_reason")
                or (vet.get("veto") or {}).get("veto_type"),
                "recommended_size": (vet.get("sizing") or {}).get("recommended_size"),
            }
        )

    rm = RiskManager(limits=RiskLimits(enforce_c059_macro_gate=True), initial_capital=100_000.0)
    ctx = {"credit_rate_telemetry": tel}
    risk_gates = {}
    for sym, direction in (("SPY", "LONG"), ("TLT", "LONG")):
        can_open, reason = rm.can_open_position(
            sym, 0.02, direction=direction, regime_context=ctx
        )
        risk_gates[f"{sym}_{direction}"] = {"can_open": can_open, "reason": reason}

    # Collapse vetoes from per_symbol for a compact meter
    veto_counts: Dict[str, int] = {}
    for row in edge.get("per_symbol") or []:
        for v in row.get("vetoes") or []:
            key = v if isinstance(v, str) else str((v or {}).get("veto_type") or v)
            veto_counts[key] = veto_counts.get(key, 0) + 1

    credit = edge.get("credit_rate_telemetry") or tel
    return {
        "mode": "historical_replay",
        "mode_note": (
            "Committed OHLCV fixture + evaluate_regime_edge / C059 / vet — "
            "NOT live GET /signals SignalBrain mash."
        ),
        "replay_window": window_id,
        "as_of": as_of_day,
        "fixture": str(_FIXTURE_PATH.relative_to(_REPO_ROOT)),
        "symbols": eval_syms,
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "credit_rate_telemetry": {
            "status": credit.get("status"),
            "as_of_day": credit.get("as_of_day") or as_of_day,
            "vix": credit.get("vix"),
            "inverse_vix_scale": credit.get("inverse_vix_scale"),
            "hyg_ief_ret20": credit.get("hyg_ief_ret20"),
            "ief_ret20": credit.get("ief_ret20"),
            "c059_credit20_pass": credit.get("c059_credit20_pass"),
            "c059_rate20_pass": credit.get("c059_rate20_pass"),
            "c059_macro_gate_pass": credit.get("c059_macro_gate_pass"),
        },
        "veto_counts": veto_counts,
        "sample_vets": sample_vets,
        "risk_manager_gates": risk_gates,
        "regime_edge": {
            "universe": edge.get("universe"),
            "per_symbol_count": len(edge.get("per_symbol") or []),
            "round3_verdict": edge.get("round3_verdict"),
            "prior_claim_correction": edge.get("prior_claim_correction"),
        },
        "live_signals_refused": True,
        "live_signals_note": (
            "GET /api/v1/signals remains mode=live only; do not treat HTTP 200 "
            "on /signals as historical replay success."
        ),
    }
