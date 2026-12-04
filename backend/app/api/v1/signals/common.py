"""
Shared helpers / constants for signals API package.
"""
import logging
import threading
import time
from concurrent.futures import (
    ThreadPoolExecutor,
    TimeoutError as FuturesTimeout,
    wait,
    FIRST_COMPLETED,
)
from datetime import datetime, time as dt_time, timezone
from pathlib import Path
from typing import List, Optional
from zoneinfo import ZoneInfo

from backend.app.signals.sources.alert_db_source import fetch_alert_db_signals
from backend.app.signals.sources.monitor_source import fetch_monitor_signals
from backend.app.signals.sources.darkpool_source import (
    fetch_darkpool_signals,
    fetch_darkpool_universe,
)

logger = logging.getLogger(__name__)

# Response-level cache (prevents 3+ consumers from each triggering 13s chains)
_signals_cache = {}  # key → {"data": ..., "expires": timestamp}
_cache_lock = threading.Lock()
SIGNALS_CACHE_TTL = 300  # 5 minutes

# signals/common.py → parents[5] = repo root (was parents[4] on monolith signals.py)
ROOT = Path(__file__).resolve().parents[5]

SOURCE_TIMEOUT = 3  # fail fast; keep endpoint responsive under upstream slowness
KC_TIMEOUT = 12     # allow full compute (COT + brain); fallback to canonical SQLite if still slow
REGIME_TIMEOUT = 2
INJECT_ENRICH_TIMEOUT = 2  # TE calendar scrape (keep tight)
MACRO_INJECT_TIMEOUT = 10  # FRED + Cleveland nowcast — was timing out at 2s every cold inject
PARALLEL_SOURCES_BUDGET = 26.0  # wall-clock cap for monitor + AlertDB + 8-symbol multi-API dark pool universe

# Kill-chain inject: MacroRegimeDetector pulls FRED + Cleveland Fed scrape — cache 5m per process
_MACRO_REGIME_INJECT_CACHE: dict = {"ts": 0.0, "data": None}
_MACRO_REGIME_INJECT_LOCK = threading.Lock()
_MACRO_REGIME_INJECT_TTL = 300.0

_ET = ZoneInfo("America/New_York")
_STALE_OUTSIDE_RTH_SEC = 3600  # Bug 11: AH / pre-market — flag aged intraday snapshots


def _parse_iso_to_utc(val: object) -> Optional[datetime]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _us_equities_rth_open(now_et: datetime) -> bool:
    """US equity regular session Mon–Fri 09:30–16:00 ET."""
    if now_et.weekday() >= 5:
        return False
    t = now_et.time()
    return dt_time(9, 30) <= t < dt_time(16, 0)


def _annotate_signals_staleness(signals: List[dict], now_utc: datetime) -> None:
    """Per-signal age; stale outside RTH when older than _STALE_OUTSIDE_RTH_SEC."""
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    now_et = now_utc.astimezone(_ET)
    outside_rth = not _us_equities_rth_open(now_et)
    for sig in signals:
        ev = _parse_iso_to_utc(sig.get("created_at")) or _parse_iso_to_utc(
            sig.get("timestamp")
        )
        if ev is None:
            sig["signal_age_seconds"] = None
            sig["stale"] = False
            continue
        age = max(0, int((now_utc - ev).total_seconds()))
        sig["signal_age_seconds"] = age
        sig["stale"] = bool(outside_rth and age > _STALE_OUTSIDE_RTH_SEC)


def _finalize_signals_payload(payload: dict) -> None:
    """Refresh staleness + session flags (call on cache hits too)."""
    now_utc = datetime.now(timezone.utc)
    sigs: List[dict] = payload.get("signals") or []
    _annotate_signals_staleness(sigs, now_utc)
    payload["us_market_rth"] = _us_equities_rth_open(now_utc.astimezone(_ET))
    payload["signal_stale_count"] = sum(1 for s in sigs if s.get("stale"))
    # Honesty: live aggregate is NOT market/crisis replay (see GET /signals/replay).
    payload.setdefault("mode", "live")
    payload.setdefault(
        "mode_note",
        "GET /signals is live-only. Historical crisis PIT → GET /api/v1/signals/replay",
    )


def _safe_fetch(name: str, fn, timeout: int = SOURCE_TIMEOUT, default=None):
    """Run a source fetch with a timeout — never hang the pipeline."""
    if default is None:
        default = []
    executor = ThreadPoolExecutor(max_workers=1)
    try:
        future = executor.submit(fn)
        value = future.result(timeout=timeout)
        executor.shutdown(wait=False, cancel_futures=True)
        return value
    except FuturesTimeout:
        logger.warning(f"⏰ {name} timed out after {timeout}s — returning empty")
        executor.shutdown(wait=False, cancel_futures=True)
        return default
    except Exception as exc:
        logger.warning(f"❌ {name} failed: {exc} — returning empty")
        executor.shutdown(wait=False, cancel_futures=True)
        return default


def _safe_fetch_value(name: str, fn, *, timeout: int = SOURCE_TIMEOUT, default=None):
    """Like _safe_fetch but preserves arbitrary default (not forced to [])."""
    executor = ThreadPoolExecutor(max_workers=1)
    try:
        future = executor.submit(fn)
        value = future.result(timeout=timeout)
        executor.shutdown(wait=False, cancel_futures=True)
        return value
    except FuturesTimeout:
        logger.warning(f"⏰ {name} timed out after {timeout}s")
        executor.shutdown(wait=False, cancel_futures=True)
        return default
    except Exception as exc:
        logger.warning(f"❌ {name} failed: {exc}")
        executor.shutdown(wait=False, cancel_futures=True)
        return default


def _parallel_fetch_sources(
    monitor,
    symbol: Optional[str],
    signal_type: Optional[str],
    master_only: bool,
    regime_tier: int,
) -> List[dict]:
    """Run monitor, AlertDB, and dark-pool fetches concurrently (bounded wall time)."""
    executor = ThreadPoolExecutor(max_workers=3)

    def _mon():
        try:
            return fetch_monitor_signals(
                monitor=monitor,
                symbol=symbol,
                signal_type=signal_type,
                master_only=master_only,
            )
        except Exception as exc:
            logger.warning(f"MonitorBuffer parallel: {exc}")
            return []

    def _adb():
        try:
            return fetch_alert_db_signals(symbol=symbol, master_only=master_only)
        except Exception as exc:
            logger.warning(f"AlertDB parallel: {exc}")
            return []

    def _dp():
        try:
            # Universe pack: SPY+QQQ+1 leaderboard name when no symbol filter
            if symbol:
                return fetch_darkpool_signals(symbol=symbol, regime_tier=regime_tier)
            return fetch_darkpool_universe(regime_tier=regime_tier)
        except Exception as exc:
            logger.warning(f"DarkPoolTrend parallel: {exc}")
            return []

    future_to_name = {
        executor.submit(_mon): "MonitorBuffer",
        executor.submit(_adb): "AlertDB",
        executor.submit(_dp): "DarkPoolTrend",
    }
    pending = set(future_to_name.keys())
    merged: List[dict] = []
    deadline = time.time() + PARALLEL_SOURCES_BUDGET
    try:
        while pending and time.time() < deadline:
            wait_timeout = min(1.0, max(0.01, deadline - time.time()))
            done, pending = wait(pending, timeout=wait_timeout, return_when=FIRST_COMPLETED)
            for fut in done:
                name = future_to_name.get(fut, "?")
                try:
                    part = fut.result(timeout=0)
                    merged.extend(part or [])
                except Exception as exc:
                    logger.warning(f"{name} result error: {exc}")
        if pending:
            # Drain futures that finished before cancel — otherwise DarkPoolTrend
            # can persist to alerts_history yet never appear in /signals.
            still = set()
            for fut in list(pending):
                if fut.done():
                    name = future_to_name.get(fut, "?")
                    try:
                        part = fut.result(timeout=0)
                        merged.extend(part or [])
                    except Exception as exc:
                        logger.warning(f"{name} late-drain error: {exc}")
                else:
                    still.add(fut)
            if still:
                logger.warning(
                    "⏰ Parallel sources: %d task(s) incomplete at budget — cancelling",
                    len(still),
                )
                pending = still
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    return merged


def _inject_kill_chain(signals: List[dict], kc: dict) -> List[dict]:
    """Annotate each signal with kill chain verdict + optionally adjust confidence.

    Economic veto fires FIRST (pre-release risk):
      ≤0.5h → confidence=0 (BLOCKED)
      ≤2h   → cap at 35%
      ≤6h   → cap at 50%

    BOOST  → +15 confidence cap at 99
    HARD_VETO → -30 confidence floor at 20
    Direction mismatch → add a warning (don't silently flip direction)
    """
    if not signals:
        return signals

    verdict = kc.get("verdict", "NEUTRAL")
    score = kc.get("score", 0)
    kc_direction = kc.get("direction", "MIXED")

    # ── Economic veto — pre-release risk cap (time-boxed; TE scrape can be slow)
    econ_hours = None
    econ_event = "critical release"

    def _econ():
        from live_monitoring.enrichment.apis.te_calendar_scraper import TECalendarScraper
        return TECalendarScraper(cache_ttl=300).get_hours_until_next_critical()

    result = _safe_fetch_value(
        "EconCalendar", _econ, timeout=INJECT_ENRICH_TIMEOUT, default=None
    )
    if result is not None:
        econ_hours, econ_event = result[0], (result[1] or econ_event)

    def _macro():
        from live_monitoring.agents.economic.macro_regime_detector import MacroRegimeDetector

        now = time.monotonic()
        with _MACRO_REGIME_INJECT_LOCK:
            hit = _MACRO_REGIME_INJECT_CACHE["data"]
            ts = _MACRO_REGIME_INJECT_CACHE["ts"]
            if hit is not None and (now - ts) < _MACRO_REGIME_INJECT_TTL:
                return hit
        data = MacroRegimeDetector().get_regime()
        with _MACRO_REGIME_INJECT_LOCK:
            _MACRO_REGIME_INJECT_CACHE["data"] = data
            _MACRO_REGIME_INJECT_CACHE["ts"] = time.monotonic()
        return data

    _macro_regime_data = _safe_fetch_value(
        "MacroRegime", _macro, timeout=MACRO_INJECT_TIMEOUT, default=None
    )

    for sig in signals:
        sig_action = sig.get("action", "WATCH")
        sig["kill_chain_verdict"] = verdict
        sig["kill_chain_score"] = score
        sig["kill_chain_direction"] = kc_direction

        if "warnings" not in sig or not isinstance(sig["warnings"], list):
            sig["warnings"] = []

        # ── Economic veto (fires before Kill Chain) ───────────────────────
        if econ_hours is not None:
            if econ_hours <= 0.5:
                original_conf = sig["confidence"]
                sig["confidence"] = 0
                sig["warnings"].append(
                    f"🛑 ECONOMIC VETO BLOCKED: {econ_event} in {econ_hours:.1f}h "
                    f"(was {original_conf}%)"
                )
                continue  # skip Kill Chain adjustments — signal is dead
            elif econ_hours <= 2.0:
                original_conf = sig["confidence"]
                if original_conf > 35:
                    sig["confidence"] = 35
                    sig["warnings"].append(
                        f"⚠️ Economic risk cap 35%: {econ_event} in {econ_hours:.1f}h "
                        f"(was {original_conf}%)"
                    )
            elif econ_hours <= 6.0:
                original_conf = sig["confidence"]
                if original_conf > 50:
                    sig["confidence"] = 50
                    sig["warnings"].append(
                        f"⚠️ Economic risk cap 50%: {econ_event} in {econ_hours:.1f}h "
                        f"(was {original_conf}%)"
                    )
            elif econ_hours <= 24.0:
                original_conf = sig["confidence"]
                if original_conf > 55:
                    sig["confidence"] = 55
                    sig["warnings"].append(
                        f"⚠️ Economic awareness cap 55%: {econ_event} in {econ_hours:.1f}h "
                        f"(was {original_conf}%)"
                    )

        # ── Kill Chain adjustments ────────────────────────────────────────
        sig.setdefault("confidence_raw", sig.get("confidence", 50))
        if verdict == "BOOST":
            sig["confidence"] = min(int(sig["confidence"] + 15), 99)
            sig["warnings"].append(f"Kill Chain BOOST (+15): {score}pts")
        elif verdict == "HARD_VETO":
            sig["confidence"] = min(max(int(sig["confidence"] - 30), 20), 30)
            sig["warnings"].append(f"Kill Chain HARD_VETO (cap 30%): {score}pts")
        elif verdict == "WAR_VETO":
            original_conf = sig["confidence"]
            if sig_action == "LONG":
                sig["action"] = "WATCH"
                sig["confidence"] = min(int(sig["confidence"]), 25)
                sig["warnings"].append(
                    f"Kill Chain WAR_VETO — LONG suppressed ({score}pts, was {original_conf}%)"
                )
            elif sig_action == "SHORT" and kc_direction == "BEARISH":
                sig["warnings"].append(
                    f"Kill Chain WAR_VETO (BEARISH-aligned SHORT preserved): {score}pts"
                )
            else:
                sig["confidence"] = min(int(sig["confidence"]), 65)
                sig["warnings"].append(f"Kill Chain WAR_VETO (cap 65%): {score}pts")
        elif verdict == "SOFT_VETO":
            original_conf = sig["confidence"]
            sig["confidence"] = min(int(sig["confidence"]), 65)
            if sig_action == "LONG":
                sig["action"] = "WATCH"
                sig["warnings"].append(
                    f"Kill Chain SOFT_VETO — LONG not actionable ({score}pts)"
                )
            if original_conf > 65:
                sig["warnings"].append(
                    f"Kill Chain SOFT_VETO (cap 65%): original {original_conf}% → {sig['confidence']}%"
                )
        elif verdict == "NEUTRAL":
            original_conf = sig["confidence"]
            sig["confidence"] = min(int(sig["confidence"]), 65)
            if original_conf > 65:
                sig["warnings"].append(
                    f"Kill Chain NEUTRAL (cap 65%): original {original_conf}% → {sig['confidence']}%")


        # Warn if signal direction disagrees with kill chain direction
        sig_action = sig.get("action", "WATCH")
        if kc_direction == "BEARISH" and sig_action == "LONG":
            sig["warnings"].append(f"⚠️ Kill Chain is BEARISH ({score}pts) — LONG signal is counter-trend")
        elif kc_direction == "BULLISH" and sig_action == "SHORT":
            sig["warnings"].append(f"⚠️ Kill Chain is BULLISH ({score}pts) — SHORT signal is counter-trend")

        # ── Macro regime modifier ─────────────────────────────────────────
        if _macro_regime_data:
            regime = _macro_regime_data.get("regime", "NEUTRAL")
            modifier = _macro_regime_data.get("modifier", {})
            penalty = 0
            if sig_action == "LONG":
                penalty = modifier.get("long_penalty", 0)
            elif sig_action == "SHORT":
                penalty = modifier.get("short_penalty", 0)

            if penalty != 0:
                original_conf = sig["confidence"]
                sig["confidence"] = max(int(sig["confidence"] + penalty), 0)
                warning_msg = modifier.get("warning", f"Macro regime: {regime}")
                sig["warnings"].append(
                    f"📊 {warning_msg} ({penalty:+d}%: {original_conf}% → {sig['confidence']}%)"
                )
            sig["macro_regime"] = regime

        # ── CPI pre-release modifier (Phase 1 research — stable regimes only) ──────
        # Fires only when: CPI event within 24h, stable regime (not STAGFLATION/RECESSION),
        # VIX < 22, RF forecast diverges from consensus by > 0.15%.
        # Boost: +8% max (weak signal — tiebreaker only, not standalone).
        # Research basis: commit ad2c9b1, Pre-COVID DM p=0.023 (significant).
        if (econ_hours is not None and econ_hours <= 24.0
                and "CPI" in (econ_event or "").upper()
                and sig_action in ("LONG", "SHORT")):
            try:
                from backend.app.signals.macro_pre_release import get_pre_release_modifier
                _regime_str = sig.get("macro_regime", "NEUTRAL")
                _vix_val = float(
                    (kc.get("layers") or {}).get("vix")
                    or (kc.get("layers") or {}).get("vix_level")
                    or 20.0
                )
                _cpi_mod = get_pre_release_modifier(
                    sig_action=sig_action,
                    macro_regime=_regime_str,
                    vix=_vix_val,
                    econ_event=econ_event or "",
                )
                if _cpi_mod:
                    _orig_conf = sig["confidence"]
                    sig["confidence"] = min(
                        int(sig["confidence"]) + _cpi_mod["boost"], 99
                    )
                    sig["warnings"].append(f"📈 {_cpi_mod['warning']}")
                    sig["cpi_pre_release"] = {
                        "rf_forecast": _cpi_mod["rf_forecast"],
                        "consensus": _cpi_mod["consensus"],
                        "divergence": _cpi_mod["divergence"],
                        "direction": _cpi_mod["direction"],
                        "boost": _cpi_mod["boost"],
                    }
            except Exception as _cpi_exc:
                logger.debug("CPI pre-release modifier failed (non-fatal): %s", _cpi_exc)

    return signals
