"""
Automated Alpaca Regime & C059 Paper/Live Execution Engine
==========================================================
Translates our audited Round 4–7 High-VIX Regime + C059 Risk-Control rules
directly into deterministic, idempotent Alpaca orders with full dual-write
audit trails (SQLite + Supabase Postgres).

Non-Negotiable Safety & Strategy Invariants:
  1. Paper-by-default (`https://paper-api.alpaca.markets/v2`); hard fail-closed
     lock blocks live URLs unless `ALPACA_ALLOW_LIVE=true`.
  2. Never submits `H2_SHORT_RIP` fades, `CRASH_SHORT` legs, or unfinanced
     `R7_H2` SPY short legs (killed in Rounds 4 & 7).
  3. Enforces all 5 strict `C059` entry gates:
       - `VIX > 22.0`
       - `ret1 <= -1.5%`
       - `gap_signal = open/prev_close - 1 >= -1.0%`
       - `HYG/IEF 20d >= -2.0%`
       - `IEF 20d >= -3.0%`
  4. Sizes each slot via sealed inverse-VIX formula:
       `slot_weight = min(1.0, 22.0 / vix) / 3.0` (max 3 concurrent slots,
       ranked by lowest `ret1` tie-break).
  5. Automates `C059` `first_up` exit (`today_close > prev_close` or `>= 3`
     sessions held -> next-open MOO `SELL` order).
  6. Deterministic `client_order_id` (`zeta-c059-{day}-{sym}-{side}`) prevents
     duplicate orders across restarts, retries, or Render redeploys.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from backend.app.signals import high_vix_regime_engine as hve
from core.utils.unified_ledger import (
    list_recent_alpaca_audits,
    persist_regime_evaluation,
    record_alpaca_order_audit,
)

logger = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")
MAX_CONCURRENT_SLOTS = 3
ALPACA_PAPER_DEFAULT_URL = "https://paper-api.alpaca.markets/v2"
ALPACA_DATA_URL = "https://data.alpaca.markets/v2"


class AlpacaExecutionError(RuntimeError):
    """Raised on Alpaca safety lock or API rejection."""


def _resolve_alpaca_config() -> Dict[str, Any]:
    api_key = (os.getenv("ALPACA_API_KEY") or "").strip()
    secret_key = (os.getenv("ALPACA_SECRET_KEY") or "").strip()
    raw_base = (os.getenv("ALPACA_BASE_URL") or ALPACA_PAPER_DEFAULT_URL).strip().rstrip("/")
    if not raw_base.endswith("/v2"):
        api_base = f"{raw_base}/v2"
    else:
        api_base = raw_base

    is_paper = "paper-api.alpaca.markets" in api_base.lower()
    allow_live = (os.getenv("ALPACA_ALLOW_LIVE") or "").strip().lower() == "true"
    auto_execute = (os.getenv("ALPACA_AUTO_EXECUTE") or "").strip().lower() == "true"

    if not is_paper and not allow_live:
        raise AlpacaExecutionError(
            "LIVE_TRADING_LOCKED_REQUIRE_ALPACA_ALLOW_LIVE: "
            f"Refusing non-paper ALPACA_BASE_URL={api_base} while ALPACA_ALLOW_LIVE!=true"
        )

    return {
        "configured": bool(api_key and secret_key),
        "api_key": api_key,
        "secret_key": secret_key,
        "api_base": api_base,
        "data_base": ALPACA_DATA_URL,
        "broker_mode": "paper" if is_paper else "live",
        "allow_live": allow_live,
        "auto_execute_env": auto_execute,
    }


def _alpaca_request(
    method: str,
    path: str,
    *,
    payload: Optional[Dict[str, Any]] = None,
    use_data_api: bool = False,
    timeout: float = 10.0,
) -> Any:
    cfg = _resolve_alpaca_config()
    if not cfg["configured"]:
        raise AlpacaExecutionError("ALPACA_API_KEY / ALPACA_SECRET_KEY missing in environment")

    base = cfg["data_base"] if use_data_api else cfg["api_base"]
    url = f"{base}{path}"
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "APCA-API-KEY-ID": cfg["api_key"],
        "APCA-API-SECRET-KEY": cfg["secret_key"],
        "Accept": "application/json",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=body, method=method.upper(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        err_text = ""
        try:
            err_text = exc.read().decode("utf-8", errors="ignore")[:400]
        except Exception:
            pass
        raise AlpacaExecutionError(f"Alpaca {method} {path} HTTP {exc.code}: {err_text}") from exc
    except Exception as exc:
        raise AlpacaExecutionError(f"Alpaca {method} {path} failed: {exc}") from exc


def get_alpaca_account_and_book() -> Dict[str, Any]:
    """Fetch live Alpaca account, market clock, open positions, and recent orders."""
    cfg = _resolve_alpaca_config()
    if not cfg["configured"]:
        return {
            "configured": False,
            "broker_mode": cfg["broker_mode"],
            "error": "ALPACA_API_KEY / ALPACA_SECRET_KEY not configured",
        }

    acct = _alpaca_request("GET", "/account")
    clock = _alpaca_request("GET", "/clock")
    positions = _alpaca_request("GET", "/positions")
    open_orders = _alpaca_request("GET", "/orders?status=open&limit=100")
    recent_orders = _alpaca_request("GET", "/orders?status=all&limit=50&direction=desc")

    return {
        "configured": True,
        "broker_mode": cfg["broker_mode"],
        "auto_execute_env": cfg["auto_execute_env"],
        "account": {
            "account_number": acct.get("account_number"),
            "status": acct.get("status"),
            "currency": acct.get("currency"),
            "equity": float(acct.get("equity") or 0.0),
            "portfolio_value": float(acct.get("portfolio_value") or 0.0),
            "cash": float(acct.get("cash") or 0.0),
            "buying_power": float(acct.get("buying_power") or 0.0),
            "regt_buying_power": float(acct.get("regt_buying_power") or 0.0),
            "trading_blocked": bool(acct.get("trading_blocked")),
            "shorting_enabled": bool(acct.get("shorting_enabled")),
        },
        "clock": clock,
        "positions": positions if isinstance(positions, list) else [],
        "open_orders": open_orders if isinstance(open_orders, list) else [],
        "recent_orders": recent_orders if isinstance(recent_orders, list) else [],
    }


def fetch_alpaca_live_snapshots(symbols: List[str]) -> Dict[str, Dict[str, Any]]:
    """Fetch real-time Alpaca dailyBar + prevDailyBar + latestTrade snapshots."""
    if not symbols:
        return {}
    cfg = _resolve_alpaca_config()
    if not cfg["configured"]:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for i in range(0, len(symbols), 50):
        chunk = [s.upper() for s in symbols[i : i + 50]]
        qs = urllib.parse.urlencode({"symbols": ",".join(chunk)})
        try:
            data = _alpaca_request("GET", f"/stocks/snapshots?{qs}", use_data_api=True, timeout=8.0)
            if isinstance(data, dict):
                out.update(data)
        except Exception as exc:
            logger.warning("Alpaca batch snapshot failed: %s", exc)
    return out


def _in_opg_submission_window(now_et: datetime) -> Tuple[bool, str]:
    """NYSE/Arca Market-On-Open (`time_in_force='opg'`) accepts orders 19:00 ET – 09:28 ET."""
    hm = now_et.hour * 60 + now_et.minute
    if hm >= 19 * 60 or hm < (9 * 60 + 28):
        return True, "OPG_WINDOW_OPEN"
    if (9 * 60 + 28) <= hm < (9 * 60 + 30):
        return False, "OPG_CUTOFF_PASSED_WAIT_FOR_OPEN"
    if (9 * 60 + 30) <= hm < 16 * 60:
        return False, "REGULAR_SESSION_LIVE_WAIT_FOR_1600_CLOSE_SIGNAL"
    return False, "POST_CLOSE_PRE_1900_OPG_QUEUE_WINDOW"


def _estimate_sessions_held(symbol: str, recent_orders: List[Dict[str, Any]], now_et: datetime) -> Tuple[int, str]:
    """Count weekday sessions elapsed since most recent filled Zeta/Alpaca BUY for symbol."""
    sym = symbol.upper()
    for o in recent_orders:
        if str(o.get("symbol") or "").upper() != sym:
            continue
        if str(o.get("side") or "").lower() != "buy":
            continue
        if str(o.get("status") or "").lower() != "filled":
            continue
        filled_at = str(o.get("filled_at") or o.get("created_at") or "")
        coid = str(o.get("client_order_id") or "")
        leg = "H1_LONG" if "zeta-h1-" in coid else "C059_LONG"
        if filled_at:
            try:
                dt = datetime.fromisoformat(filled_at.replace("Z", "+00:00")).astimezone(_ET)
                d_cur = dt.date()
                d_end = now_et.date()
                sessions = 0
                while d_cur < d_end:
                    d_cur = datetime.fromordinal(d_cur.toordinal() + 1).date()
                    if d_cur.weekday() < 5:
                        sessions += 1
                return sessions, leg
            except Exception:
                return 1, leg
    return 1, "C059_LONG"


def _make_client_order_id(leg_prefix: str, signal_day: str, symbol: str, side: str) -> str:
    clean_day = signal_day.replace("-", "")
    return f"zeta-{leg_prefix.lower()}-{clean_day}-{symbol.lower()}-{side.lower()}"[:48]


def build_daily_execution_plan(
    *,
    symbols: Optional[List[str]] = None,
    allow_h1_fallback: bool = True,
    overlay_alpaca_intraday: bool = True,
    allow_unsealed_intraday_entries: bool = False,
) -> Dict[str, Any]:
    """
    Compute the complete pre-open / post-close Alpaca order plan across all 28 ETFs:
      - Syncs live Alpaca equity, positions, and open orders
      - Evaluates strict 5-gate C059 + H1 signals & H2/macro vetoes
      - Generates `exit_orders` (`first_up` green close or max-hold cap)
      - Generates `entry_orders` (vol-scaled 3-slot MOO `OPG` buys ranked by lowest `ret1`)
    """
    now_et = datetime.now(_ET)
    syms = list(symbols or hve.ROUND7_ALL_28_SYMBOLS)
    book = get_alpaca_account_and_book()
    regime = hve.evaluate_regime_edge(symbols=syms)
    persist_regime_evaluation(regime, sync=False)

    alpaca_snaps = fetch_alpaca_live_snapshots(syms) if (overlay_alpaca_intraday and book.get("configured")) else {}

    credit = regime.get("credit_rate_telemetry") or {}
    vix = float(credit.get("vix") or 22.0)
    slot_weight = float(credit.get("vol_scaled_slot_weight") or min(1.0, 22.0 / max(vix, 1e-6)) / 3.0)
    macro_pass = bool(credit.get("c059_macro_gate_pass"))
    signal_day = str(credit.get("as_of_day") or now_et.strftime("%Y-%m-%d"))

    opg_open, window_state = _in_opg_submission_window(now_et)
    equity = float((book.get("account") or {}).get("equity") or 100000.0)
    cash = float((book.get("account") or {}).get("cash") or equity)

    open_orders = book.get("open_orders") or []
    recent_orders = book.get("recent_orders") or []
    existing_coids = {str(o.get("client_order_id") or "") for o in (open_orders + recent_orders)}
    open_order_syms_side = {
        (str(o.get("symbol") or "").upper(), str(o.get("side") or "").lower())
        for o in open_orders
    }

    # Build live intraday feature view per symbol (so 16:01 ET EOD & intraday checks see real open/last!)
    live_tape_by_sym: Dict[str, Dict[str, Any]] = {}
    for row in regime.get("per_symbol") or []:
        sym = str(row.get("symbol") or "").upper()
        feats = dict(row.get("features") or {})
        snap = alpaca_snaps.get(sym) or {}
        dbar = snap.get("dailyBar") or {}
        pbar = snap.get("prevDailyBar") or {}
        ltrade = snap.get("latestTrade") or {}

        live_open = float(dbar.get("o") or 0.0) if dbar.get("o") else None
        live_last = float(ltrade.get("p") or dbar.get("c") or 0.0) if (ltrade.get("p") or dbar.get("c")) else None
        prev_close = float(pbar.get("c") or 0.0) if pbar.get("c") else None

        intraday_gap_pct = (
            round((live_open / prev_close - 1.0) * 100.0, 4)
            if (live_open and prev_close and prev_close > 0)
            else None
        )
        intraday_ret1_pct = (
            round((live_last / prev_close - 1.0) * 100.0, 4)
            if (live_last and prev_close and prev_close > 0)
            else None
        )
        live_tape_by_sym[sym] = {
            "symbol": sym,
            "yf_day": feats.get("day"),
            "yf_close": feats.get("close"),
            "yf_ret1": feats.get("ret1"),
            "yf_gap_signal": feats.get("gap_signal"),
            "alpaca_open": live_open,
            "alpaca_last": live_last,
            "alpaca_prev_close": prev_close,
            "alpaca_vwap": dbar.get("vw"),
            "intraday_gap_pct": intraday_gap_pct,
            "intraday_ret1_pct": intraday_ret1_pct,
            "intraday_c059_open_pass": (intraday_gap_pct >= -1.0) if intraday_gap_pct is not None else None,
            "intraday_c059_close_armed": (
                intraday_gap_pct is not None
                and intraday_ret1_pct is not None
                and intraday_gap_pct >= -1.0
                and intraday_ret1_pct <= -1.5
                and vix > 22.0
                and macro_pass
            ),
        }

    # 1. Evaluate Exits on Open Alpaca Positions (`first_up` close > prev_close OR max hold)
    positions = [
        p for p in (book.get("positions") or [])
        if str(p.get("symbol") or "").upper() != "BIL" and float(p.get("qty") or 0) > 0
    ]
    exit_orders: List[Dict[str, Any]] = []
    exiting_symbols: set[str] = set()

    for pos in positions:
        sym = str(pos.get("symbol") or "").upper()
        qty = int(float(pos.get("qty") or 0))
        if qty <= 0:
            continue
        cur_px = float(pos.get("current_price") or 0.0)
        tape = live_tape_by_sym.get(sym) or {}
        prev_c = tape.get("alpaca_prev_close") or tape.get("yf_close")
        sessions_held, leg = _estimate_sessions_held(sym, recent_orders, now_et)

        exit_reason = None
        if prev_c and cur_px > float(prev_c) and sessions_held >= 1:
            exit_reason = f"FIRST_UP_CLOSE_GT_PREV ({cur_px:.2f} > {float(prev_c):.2f})"
        elif leg == "H1_LONG" and sessions_held >= 1:
            exit_reason = f"H1_1D_HOLD_COMPLETE (sessions={sessions_held})"
        elif sessions_held >= 3:
            exit_reason = f"C059_MAX_3D_HOLD_CAP (sessions={sessions_held})"

        if exit_reason:
            exiting_symbols.add(sym)
            coid = _make_client_order_id("exit", now_et.strftime("%Y-%m-%d"), sym, "sell")
            exit_orders.append(
                {
                    "client_order_id": coid,
                    "signal_day": now_et.strftime("%Y-%m-%d"),
                    "symbol": sym,
                    "side": "sell",
                    "order_type": "market",
                    "time_in_force": "opg" if opg_open else "day",
                    "qty": qty,
                    "ref_price": cur_px,
                    "notional_usd": round(qty * cur_px, 2),
                    "slot_weight": None,
                    "strategy_leg": f"{leg}_EXIT",
                    "exit_reason": exit_reason,
                    "already_submitted": (coid in existing_coids) or ((sym, "sell") in open_order_syms_side),
                }
            )

    # 2. Evaluate Entries on Sealed Daily Bar Signals (for next-open MOO)
    held_staying = {
        str(p.get("symbol") or "").upper()
        for p in positions
        if str(p.get("symbol") or "").upper() not in exiting_symbols
    }
    pending_buy_syms = {sym for (sym, side) in open_order_syms_side if side == "buy" and sym != "BIL"}
    occupied_slots = len(held_staying | pending_buy_syms)
    available_slots = max(0, MAX_CONCURRENT_SLOTS - occupied_slots)

    strict_map = regime.get("c059_strict_eligibility_by_symbol") or {}
    candidates: List[Tuple[float, str, str, Dict[str, Any], Dict[str, Any]]] = []
    vetoed_summary: List[Dict[str, Any]] = []
    intraday_unsealed_deferred: List[Dict[str, Any]] = []
    today_et_str = now_et.strftime("%Y-%m-%d")
    market_open_now = bool((book.get("clock") or {}).get("is_open")) and now_et.hour < 16

    for row in regime.get("per_symbol") or []:
        sym = str(row.get("symbol") or "").upper()
        if not sym or row.get("error"):
            continue
        feats = row.get("features") or {}
        c059_info = dict(strict_map.get(sym) or {})
        sig_types = {str(s.get("signal_type") or "") for s in (row.get("signals") or [])}
        vetoes = [str(v.get("veto_type") or v.get("rule_id") or "") for v in (row.get("vetoes") or [])]

        # Cross-verify yfinance intraday/daily Open against Alpaca official exchange dailyBar.o!
        # Live catch (2026-11-30 09:34 ET): yfinance reported SLV Open=$39.58 (+0.42% premarket print)
        # while official NYSE Arca open was $38.63 (-1.98% gap down < -1.00% C059 gate)!
        tape = live_tape_by_sym.get(sym) or {}
        alpaca_gap_pct = tape.get("intraday_gap_pct")
        row_day = str(feats.get("day") or signal_day)
        if row_day == today_et_str and alpaca_gap_pct is not None and alpaca_gap_pct < -1.0:
            if c059_info.get("strict_c059_eligible") is True:
                c059_info["strict_c059_eligible"] = False
                c059_info["alpaca_sip_open_gap_override_pct"] = alpaca_gap_pct
                vetoes.append("ALPACA_SIP_OPEN_GAP_LT_MINUS_1PCT")

        if vetoes:
            vetoed_summary.append({"symbol": sym, "vetoes": vetoes, "ret1": feats.get("ret1")})

        if sym in held_staying or sym in pending_buy_syms:
            continue

        chosen_leg = None
        if c059_info.get("strict_c059_eligible") is True:
            chosen_leg = "C059_LONG"
        elif allow_h1_fallback and "H1_CAPITULATION_LONG_1D" in sig_types and macro_pass:
            # Never fall back to H1 on an intraday unsealed bar whose true exchange gap failed C059 unless explicitly allowed
            if not (row_day == today_et_str and alpaca_gap_pct is not None and alpaca_gap_pct < -1.0):
                chosen_leg = "H1_LONG"

        if not chosen_leg:
            continue

        # EOD Bar Seal Gate: C059/H1 entries trigger on the 16:00 ET daily close for next-open MOO!
        # Do not queue MOO buys off a 09:35 AM unsealed intraday tick unless allow_unsealed_intraday_entries=True.
        if market_open_now and row_day == today_et_str and not allow_unsealed_intraday_entries:
            intraday_unsealed_deferred.append(
                {
                    "symbol": sym,
                    "candidate_leg": chosen_leg,
                    "intraday_ret1_pct": tape.get("intraday_ret1_pct"),
                    "intraday_gap_pct": alpaca_gap_pct,
                    "reason": "AWAITING_1600_ET_DAILY_CLOSE_SEAL",
                }
            )
            continue

        vet = hve.vet_proposed_trade(
            sym,
            "LONG",
            kill_count=0,
            credit_telemetry=credit,
            enforce_c059_gate=(chosen_leg == "C059_LONG"),
        )
        if not vet.get("approved"):
            continue

        ret1_val = float(feats.get("ret1") or 0.0)
        candidates.append((ret1_val, sym, chosen_leg, c059_info, vet))

    # Exact Round 6 / Round 7 tie-break: sort ascending by ret1 (most oversold panic first)
    candidates.sort(key=lambda x: (x[0], x[1]))

    per_slot_dollars = equity * slot_weight
    remaining_cash = cash
    entry_orders: List[Dict[str, Any]] = []

    for ret1_val, sym, chosen_leg, c059_info, vet in candidates[:available_slots]:
        feats = vet.get("features") or {}
        ref_px = float((live_tape_by_sym.get(sym) or {}).get("alpaca_last") or feats.get("close") or 0.0)
        if ref_px <= 0:
            continue
        alloc_usd = min(per_slot_dollars, remaining_cash * 0.99)
        qty = int(math.floor(alloc_usd / ref_px))
        if qty <= 0:
            continue
        notional = round(qty * ref_px, 2)
        remaining_cash = max(0.0, remaining_cash - notional)
        leg_short = "c059" if chosen_leg == "C059_LONG" else "h1"
        coid = _make_client_order_id(leg_short, signal_day, sym, "buy")

        entry_orders.append(
            {
                "client_order_id": coid,
                "signal_day": signal_day,
                "symbol": sym,
                "side": "buy",
                "order_type": "market",
                "time_in_force": "opg",
                "qty": qty,
                "ref_price": round(ref_px, 4),
                "notional_usd": notional,
                "slot_weight": round(slot_weight, 6),
                "strategy_leg": chosen_leg,
                "signal_ret1_pct": round(ret1_val * 100.0, 3),
                "c059_gates": c059_info,
                "vet_approved": True,
                "vet_reasons": vet.get("reasons") or [],
                "spy_beta_60d_telemetry": (vet.get("spy_hedge_ticket") or {}).get("spy_beta_60d"),
                "already_submitted": (coid in existing_coids) or ((sym, "buy") in open_order_syms_side),
            }
        )

    # Intraday live radar: symbols currently qualifying or disqualified for TODAY's 4:00 PM close
    intraday_c059_live_watchlist = [
        t for t in live_tape_by_sym.values()
        if t.get("intraday_ret1_pct") is not None and t["intraday_ret1_pct"] <= -0.75
    ]
    intraday_c059_live_watchlist.sort(key=lambda d: float(d.get("intraday_ret1_pct") or 0.0))

    return {
        "generated_at_et": now_et.isoformat(),
        "broker_mode": book.get("broker_mode", "paper"),
        "alpaca_configured": bool(book.get("configured")),
        "account_summary": book.get("account"),
        "market_clock": book.get("clock"),
        "opg_window_open": opg_open,
        "execution_window_state": window_state,
        "signal_day_evaluated": signal_day,
        "vix": round(vix, 4),
        "c059_macro_gate_pass": macro_pass,
        "hyg_ief_ret20_pct": round(float(credit.get("hyg_ief_ret20") or 0.0) * 100.0, 3),
        "ief_ret20_pct": round(float(credit.get("ief_ret20") or 0.0) * 100.0, 3),
        "vol_scaled_slot_weight_pct": round(slot_weight * 100.0, 3),
        "per_slot_budget_usd": round(per_slot_dollars, 2),
        "occupied_slots": occupied_slots,
        "available_slots": available_slots,
        "exit_orders": exit_orders,
        "entry_orders": entry_orders,
        "intraday_unsealed_deferred": intraday_unsealed_deferred,
        "vetoed_h2_short_rip_count": len(vetoed_summary),
        "vetoed_symbols": vetoed_summary,
        "intraday_4pm_close_radar": intraday_c059_live_watchlist[:12],
        "honesty_gate": (
            "Round 6 C059 and Round 7 R7_H1 remain statistically UNPROVEN "
            "(R7_H1 unadjusted p_primary=0.0420, conservative m=2 Holm=0.0840 >= 0.05). "
            "Paper execution is active; live capital stays locked behind ALPACA_ALLOW_LIVE=true."
        ),
    }


def execute_daily_plan(
    *,
    dry_run: bool = True,
    allow_intraday_day_orders: bool = False,
    symbols: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Execute (or dry-run audit) the daily C059/H1 order plan and persist EVERY
    decision to `alpaca_orders_audit` (SQLite + Supabase) and `alerts`.
    """
    plan = build_daily_execution_plan(
        symbols=symbols,
        allow_unsealed_intraday_entries=allow_intraday_day_orders,
    )
    broker_mode = str(plan.get("broker_mode") or "paper")
    opg_open = bool(plan.get("opg_window_open"))
    all_orders = list(plan.get("exit_orders") or []) + list(plan.get("entry_orders") or [])

    executions: List[Dict[str, Any]] = []

    if not all_orders:
        # Still write a daily heartbeat audit row so Alpha has 100% proof the engine ran & stood down!
        heartbeat_coid = _make_client_order_id("heartbeat", str(plan["signal_day_evaluated"]), "bil", "hold")
        record_alpaca_order_audit(
            {
                "client_order_id": heartbeat_coid,
                "signal_day": plan["signal_day_evaluated"],
                "symbol": "BIL",
                "side": "hold",
                "order_type": "none",
                "time_in_force": "none",
                "qty": 0,
                "ref_price": None,
                "notional_usd": 0.0,
                "slot_weight": plan["vol_scaled_slot_weight_pct"] / 100.0,
                "strategy_leg": "NO_MOO_TRIGGER_HOLD_BIL",
                "c059_gates": {
                    "vix": plan["vix"],
                    "c059_macro_gate_pass": plan["c059_macro_gate_pass"],
                    "hyg_ief_ret20_pct": plan["hyg_ief_ret20_pct"],
                    "ief_ret20_pct": plan["ief_ret20_pct"],
                    "vetoed_h2_short_rip_count": plan["vetoed_h2_short_rip_count"],
                },
                "vet_snapshot": {"execution_window_state": plan["execution_window_state"]},
                "dry_run": dry_run,
                "broker_mode": broker_mode,
                "status": "NO_ACTIONABLE_SIGNAL_STAND_DOWN",
            },
            sync=True,
        )
        return {
            "executed_at_et": plan["generated_at_et"],
            "dry_run": dry_run,
            "broker_mode": broker_mode,
            "orders_evaluated": 0,
            "orders_submitted": 0,
            "heartbeat_client_order_id": heartbeat_coid,
            "status": "NO_ACTIONABLE_SIGNAL_STAND_DOWN",
            "plan": plan,
        }

    submitted_count = 0
    for item in all_orders:
        coid = item["client_order_id"]
        tif = item["time_in_force"]
        if tif == "opg" and not opg_open and not dry_run:
            if allow_intraday_day_orders:
                tif = "day"
            else:
                rec = {
                    **item,
                    "dry_run": False,
                    "broker_mode": broker_mode,
                    "status": "QUEUED_AWAITING_1900_ET_OPG_WINDOW",
                }
                record_alpaca_order_audit(rec, sync=True)
                executions.append(rec)
                continue

        if item.get("already_submitted"):
            rec = {
                **item,
                "dry_run": dry_run,
                "broker_mode": broker_mode,
                "status": "SKIPPED_IDEMPOTENT_ALREADY_SUBMITTED",
            }
            record_alpaca_order_audit(rec, sync=True)
            executions.append(rec)
            continue

        if dry_run:
            rec = {
                **item,
                "time_in_force": tif,
                "dry_run": True,
                "broker_mode": broker_mode,
                "status": "DRY_RUN_VALIDATED",
            }
            record_alpaca_order_audit(rec, sync=True)
            executions.append(rec)
            continue

        order_payload = {
            "symbol": item["symbol"],
            "qty": str(item["qty"]),
            "side": item["side"],
            "type": item["order_type"],
            "time_in_force": tif,
            "client_order_id": coid,
        }
        try:
            broker_resp = _alpaca_request("POST", "/orders", payload=order_payload)
            submitted_count += 1
            rec = {
                **item,
                "alpaca_order_id": broker_resp.get("id"),
                "time_in_force": tif,
                "dry_run": False,
                "broker_mode": broker_mode,
                "status": str(broker_resp.get("status") or "SUBMITTED").upper(),
                "filled_qty": int(float(broker_resp.get("filled_qty") or 0)),
                "filled_avg_price": (
                    float(broker_resp["filled_avg_price"])
                    if broker_resp.get("filled_avg_price")
                    else None
                ),
                "broker_payload": broker_resp,
            }
            record_alpaca_order_audit(rec, sync=True)
            executions.append(rec)

            try:
                from core.utils.supabase_storage import write_alert

                write_alert(
                    {
                        "alert_type": f"ALPACA_{item['strategy_leg']}",
                        "symbol": item["symbol"],
                        "title": f"{broker_mode.upper()} {item['side'].upper()} {item['qty']} {item['symbol']} ({tif.upper()})",
                        "description": f"client_order_id={coid} notional=${item['notional_usd']}",
                        "source": "alpaca_regime_executor",
                    }
                )
            except Exception:
                pass
        except Exception as exc:
            rec = {
                **item,
                "time_in_force": tif,
                "dry_run": False,
                "broker_mode": broker_mode,
                "status": "BROKER_REJECTED",
                "error_message": str(exc),
            }
            record_alpaca_order_audit(rec, sync=True)
            executions.append(rec)

    overall_status = (
        "DRY_RUN_VALIDATED"
        if dry_run
        else ("SUBMITTED" if submitted_count == len(all_orders) else "QUEUED_OR_PARTIAL")
    )
    return {
        "executed_at_et": plan["generated_at_et"],
        "dry_run": dry_run,
        "broker_mode": broker_mode,
        "status": overall_status,
        "orders_evaluated": len(all_orders),
        "orders_submitted": submitted_count,
        "executions": executions,
        "plan": plan,
    }


# =============================================================================
# Optional Daemon Scheduler (16:05 ET Signal Evaluation + 19:05 ET OPG Submit)
# =============================================================================
_SCHED_LOCK = threading.Lock()
_SCHED_STATE: Dict[str, Any] = {
    "running": False,
    "last_eval_day": None,
    "last_opg_submit_day": None,
    "last_result": None,
}


def _scheduler_loop() -> None:
    logger.info("Zeta Alpaca C059 Regime Scheduler started")
    while _SCHED_STATE.get("running"):
        try:
            now_et = datetime.now(_ET)
            if now_et.weekday() < 5:
                day_key = now_et.strftime("%Y-%m-%d")
                hm = now_et.hour * 60 + now_et.minute
                auto_live_paper = (os.getenv("ALPACA_AUTO_EXECUTE") or "").strip().lower() == "true"

                # 16:05 ET: lock closing signals & persist dry-run / queued plan immediately after bell
                if (16 * 60 + 5) <= hm < (16 * 60 + 35) and _SCHED_STATE.get("last_eval_day") != day_key:
                    res = execute_daily_plan(dry_run=True)
                    _SCHED_STATE["last_eval_day"] = day_key
                    _SCHED_STATE["last_result"] = res

                # 19:05 ET: NYSE/Arca OPG window is open -> submit paper OPG orders if ALPACA_AUTO_EXECUTE=true
                if (19 * 60 + 5) <= hm < (20 * 60) and _SCHED_STATE.get("last_opg_submit_day") != day_key:
                    res = execute_daily_plan(dry_run=not auto_live_paper)
                    _SCHED_STATE["last_opg_submit_day"] = day_key
                    _SCHED_STATE["last_result"] = res
        except Exception as exc:
            logger.error("Alpaca regime scheduler tick error: %s", exc)
        time.sleep(60)


def ensure_regime_scheduler_started() -> Dict[str, Any]:
    with _SCHED_LOCK:
        if not _SCHED_STATE["running"]:
            _SCHED_STATE["running"] = True
            t = threading.Thread(target=_scheduler_loop, daemon=True, name="ZetaAlpacaRegimeScheduler")
            t.start()
        return dict(_SCHED_STATE)


def get_scheduler_status() -> Dict[str, Any]:
    return {
        **_SCHED_STATE,
        "recent_audits": list_recent_alpaca_audits(limit=15),
    }
