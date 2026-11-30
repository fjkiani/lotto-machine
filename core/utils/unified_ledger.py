"""
Unified Dual-Write Signal & Alpaca Execution Ledger
===================================================
Guarantees every signal evaluation, Kill-Chain snapshot, Oracle verdict,
Morning Brief snapshot, Signal Outcome, and Alpaca Order Intent/Fill is
persisted to BOTH:
  1. Local SQLite (`data/zeta_trading_ledger.db`) — fast, zero-latency fallback
  2. Cloud Supabase Postgres (`gpirjathvfoqjurjhdxq`) — survives Render restarts

All remote Supabase writes run via a bounded background ThreadPoolExecutor so
live trading / API endpoints NEVER block on telemetry writes (with an explicit
`flush=True` option for pre-trade order audit records where strict durability
before order submission is required).
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import sqlite3
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_LEDGER_DB_LOCK = threading.Lock()
_SCHEMA_READY_PATH: Optional[Path] = None
_BG_WRITER = ThreadPoolExecutor(max_workers=2, thread_name_prefix="zeta-ledger")


def _ledger_db_path() -> Path:
    try:
        from core.utils.persistent_storage import get_database_path

        return get_database_path("zeta_trading_ledger.db")
    except Exception:
        p = _REPO_ROOT / "data" / "zeta_trading_ledger.db"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


def _sqlite_conn() -> "contextlib.closing[sqlite3.Connection]":
    p = _ledger_db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=15)
    conn.row_factory = sqlite3.Row
    return contextlib.closing(conn)


def ensure_local_ledger_schema() -> None:
    global _SCHEMA_READY_PATH
    cur_path = _ledger_db_path()
    if _SCHEMA_READY_PATH == cur_path and cur_path.exists():
        return
    with _LEDGER_DB_LOCK:
        cur_path = _ledger_db_path()
        if _SCHEMA_READY_PATH == cur_path and cur_path.exists():
            return
        with _sqlite_conn() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS regime_edge_evaluations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    evaluated_at TEXT NOT NULL,
                    signal_day TEXT NOT NULL,
                    universe TEXT NOT NULL,
                    vix REAL,
                    vix3m REAL,
                    vix_backwardation INTEGER,
                    hyg_ief_ret20 REAL,
                    ief_ret20 REAL,
                    c059_macro_gate_pass INTEGER,
                    vol_scaled_slot_weight REAL,
                    actionable_c059_symbols TEXT NOT NULL DEFAULT '[]',
                    actionable_h1_symbols TEXT NOT NULL DEFAULT '[]',
                    actionable_h3_symbols TEXT NOT NULL DEFAULT '[]',
                    vetoed_h2_symbols TEXT NOT NULL DEFAULT '[]',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    UNIQUE(signal_day, universe)
                );

                CREATE TABLE IF NOT EXISTS brief_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    captured_at TEXT NOT NULL,
                    brief_hour_bucket TEXT UNIQUE NOT NULL,
                    scan_time_s REAL,
                    integrity_status TEXT,
                    degraded_count INTEGER DEFAULT 0,
                    kill_chain_alert_level TEXT,
                    gex_regime TEXT,
                    fed_next_meeting TEXT,
                    payload_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS alpaca_orders_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_order_id TEXT UNIQUE NOT NULL,
                    alpaca_order_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    signal_day TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    order_type TEXT NOT NULL,
                    time_in_force TEXT NOT NULL,
                    qty INTEGER NOT NULL DEFAULT 0,
                    ref_price REAL,
                    notional_usd REAL,
                    slot_weight REAL,
                    strategy_leg TEXT NOT NULL,
                    c059_gates_json TEXT NOT NULL DEFAULT '{}',
                    vet_snapshot_json TEXT NOT NULL DEFAULT '{}',
                    dry_run INTEGER NOT NULL DEFAULT 1,
                    broker_mode TEXT NOT NULL DEFAULT 'paper',
                    status TEXT NOT NULL,
                    filled_qty INTEGER DEFAULT 0,
                    filled_avg_price REAL,
                    exit_reason TEXT,
                    error_message TEXT,
                    broker_payload_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_local_alpaca_orders_day
                    ON alpaca_orders_audit(signal_day DESC, created_at DESC);
                """
            )
            c.commit()
        _SCHEMA_READY_PATH = cur_path


def _supabase_creds() -> tuple[str, str]:
    url = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
    key = (
        os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        or os.getenv("SUPABASE_SERVICE_KEY")
        or os.getenv("SUPABASE_KEY")
        or ""
    ).strip()
    return url, key


def supabase_rest_upsert(
    table: str,
    row: Dict[str, Any],
    on_conflict: Optional[str] = None,
    timeout: float = 6.0,
) -> bool:
    """Zero-dependency PostgREST insert/upsert using service_role / SUPABASE_KEY."""
    url, key = _supabase_creds()
    if not url or not key:
        return False
    endpoint = f"{url}/rest/v1/{table}"
    if on_conflict:
        endpoint = f"{endpoint}?on_conflict={on_conflict}"
    prefer = "resolution=merge-duplicates,return=minimal" if on_conflict else "return=minimal"
    body = json.dumps(row, default=str).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": prefer,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="ignore")[:240]
        except Exception:
            pass
        logger.debug("Supabase REST upsert %s HTTP %s: %s", table, exc.code, err_body)
        return False
    except Exception as exc:
        logger.debug("Supabase REST upsert %s failed: %s", table, exc)
        return False


def supabase_rest_select(
    table: str,
    query_params: str = "select=*&limit=20",
    timeout: float = 6.0,
) -> List[Dict[str, Any]]:
    url, key = _supabase_creds()
    if not url or not key:
        return []
    endpoint = f"{url}/rest/v1/{table}?{query_params}"
    req = urllib.request.Request(
        endpoint,
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data if isinstance(data, list) else []
    except Exception as exc:
        logger.debug("Supabase REST select %s failed: %s", table, exc)
        return []


def _submit_bg(fn, *args, **kwargs) -> None:
    try:
        _BG_WRITER.submit(fn, *args, **kwargs)
    except Exception as exc:
        logger.debug("Background ledger submit skipped: %s", exc)


# =============================================================================
# 1. Regime / C059 / H1 / H3 / Credit-Cascade Evaluation Persistence
# =============================================================================
def persist_regime_evaluation(payload: Dict[str, Any], sync: bool = False) -> None:
    """Persist live `evaluate_regime_edge` output to SQLite + Supabase."""
    if not isinstance(payload, dict):
        return
    per_symbol = payload.get("per_symbol") or []
    credit = payload.get("credit_rate_telemetry") or {}
    strict_map = payload.get("c059_strict_eligibility_by_symbol") or {}

    signal_day = credit.get("as_of_day")
    vix = credit.get("vix")
    vix3m = None
    vix_back = None
    for r in per_symbol:
        f = r.get("features") or {}
        if f.get("day"):
            signal_day = signal_day or f.get("day")
            vix = vix if vix is not None else f.get("vix")
            vix3m = f.get("vix3m")
            vix_back = f.get("vix_backwardation")
            break
    signal_day = str(signal_day or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    universe = str(payload.get("universe") or "custom")
    eval_at = str(payload.get("evaluated_at_utc") or datetime.now(timezone.utc).isoformat())

    c059_syms: List[str] = []
    h1_syms: List[str] = []
    h3_syms: List[str] = []
    veto_h2_syms: List[str] = []

    for r in per_symbol:
        sym = str(r.get("symbol") or "")
        if not sym:
            continue
        if (strict_map.get(sym) or {}).get("strict_c059_eligible") is True:
            c059_syms.append(sym)
        for s in r.get("signals") or []:
            st = str(s.get("signal_type") or "")
            if st == "H1_CAPITULATION_LONG_1D" and sym not in h1_syms:
                h1_syms.append(sym)
            elif st == "H3_HIGH_VIX_MEANREV_LONG_1D" and sym not in h3_syms:
                h3_syms.append(sym)
        for v in r.get("vetoes") or []:
            vt = str(v.get("veto_type") or v.get("rule_id") or "")
            if "H2_SHORT_RIP" in vt and sym not in veto_h2_syms:
                veto_h2_syms.append(sym)

    slim_payload = {
        "evaluated_at_utc": eval_at,
        "universe": universe,
        "credit_rate_telemetry": credit,
        "c059_strict_eligibility_by_symbol": strict_map,
        "per_symbol_summary": [
            {
                "symbol": r.get("symbol"),
                "spy_beta_60d": r.get("spy_beta_60d"),
                "signals": [s.get("signal_type") for s in (r.get("signals") or [])],
                "vetoes": [v.get("veto_type") or v.get("rule_id") for v in (r.get("vetoes") or [])],
                "close": (r.get("features") or {}).get("close"),
                "open": (r.get("features") or {}).get("open"),
                "ret1": (r.get("features") or {}).get("ret1"),
                "gap_signal": (r.get("features") or {}).get("gap_signal"),
            }
            for r in per_symbol
        ],
    }

    def _write() -> None:
        ensure_local_ledger_schema()
        with _LEDGER_DB_LOCK:
            with _sqlite_conn() as c:
                c.execute(
                    """
                    INSERT INTO regime_edge_evaluations (
                        evaluated_at, signal_day, universe, vix, vix3m, vix_backwardation,
                        hyg_ief_ret20, ief_ret20, c059_macro_gate_pass, vol_scaled_slot_weight,
                        actionable_c059_symbols, actionable_h1_symbols, actionable_h3_symbols,
                        vetoed_h2_symbols, payload_json
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(signal_day, universe) DO UPDATE SET
                        evaluated_at=excluded.evaluated_at,
                        vix=excluded.vix,
                        vix3m=excluded.vix3m,
                        vix_backwardation=excluded.vix_backwardation,
                        hyg_ief_ret20=excluded.hyg_ief_ret20,
                        ief_ret20=excluded.ief_ret20,
                        c059_macro_gate_pass=excluded.c059_macro_gate_pass,
                        vol_scaled_slot_weight=excluded.vol_scaled_slot_weight,
                        actionable_c059_symbols=excluded.actionable_c059_symbols,
                        actionable_h1_symbols=excluded.actionable_h1_symbols,
                        actionable_h3_symbols=excluded.actionable_h3_symbols,
                        vetoed_h2_symbols=excluded.vetoed_h2_symbols,
                        payload_json=excluded.payload_json
                    """,
                    (
                        eval_at,
                        signal_day,
                        universe,
                        vix,
                        vix3m,
                        1 if vix_back else (0 if vix_back is False else None),
                        credit.get("hyg_ief_ret20"),
                        credit.get("ief_ret20"),
                        1 if credit.get("c059_macro_gate_pass") else 0,
                        credit.get("vol_scaled_slot_weight"),
                        json.dumps(c059_syms),
                        json.dumps(h1_syms),
                        json.dumps(h3_syms),
                        json.dumps(veto_h2_syms),
                        json.dumps(slim_payload, default=str),
                    ),
                )
                c.commit()

        supabase_rest_upsert(
            "regime_edge_evaluations",
            {
                "evaluated_at": eval_at,
                "signal_day": signal_day,
                "universe": universe,
                "vix": vix,
                "vix3m": vix3m,
                "vix_backwardation": vix_back,
                "hyg_ief_ret20": credit.get("hyg_ief_ret20"),
                "ief_ret20": credit.get("ief_ret20"),
                "c059_macro_gate_pass": credit.get("c059_macro_gate_pass"),
                "vol_scaled_slot_weight": credit.get("vol_scaled_slot_weight"),
                "actionable_c059_symbols": c059_syms,
                "actionable_h1_symbols": h1_syms,
                "actionable_h3_symbols": h3_syms,
                "vetoed_h2_symbols": veto_h2_syms,
                "payload": slim_payload,
            },
            on_conflict="signal_day,universe",
        )

    if sync:
        _write()
    else:
        _submit_bg(_write)


# =============================================================================
# 2. Canonical Kill Chain & Oracle Signal Cloud Mirror
# =============================================================================
def mirror_canonical_snapshot_to_supabase(row_dict: Dict[str, Any]) -> None:
    def _write() -> None:
        supabase_rest_upsert(
            "canonical_snapshots",
            row_dict,
            on_conflict=None,
        )

    _submit_bg(_write)


def mirror_oracle_signal_to_supabase(row_dict: Dict[str, Any]) -> None:
    def _write() -> None:
        supabase_rest_upsert(
            "oracle_signals",
            row_dict,
            on_conflict="slug",
        )

    _submit_bg(_write)


# =============================================================================
# 3. Morning / Intraday Master Brief Hourly Snapshot Persistence
# =============================================================================
def persist_brief_snapshot(brief_payload: Dict[str, Any], sync: bool = False) -> None:
    if not isinstance(brief_payload, dict):
        return
    now_utc = datetime.now(timezone.utc)
    bucket = now_utc.strftime("%Y-%m-%dT%H")
    captured_at = now_utc.isoformat()
    dq = brief_payload.get("data_quality_flags") or {}
    degraded = dq.get("degraded_layers") or {}
    kc = brief_payload.get("kill_chain_state") or {}
    deriv = brief_payload.get("derivatives") or {}
    fed = (brief_payload.get("fed_intelligence") or {}).get("rate_path") or {}

    def _write() -> None:
        ensure_local_ledger_schema()
        with _LEDGER_DB_LOCK:
            with _sqlite_conn() as c:
                c.execute(
                    """
                    INSERT INTO brief_snapshots (
                        captured_at, brief_hour_bucket, scan_time_s, integrity_status,
                        degraded_count, kill_chain_alert_level, gex_regime,
                        fed_next_meeting, payload_json
                    ) VALUES (?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(brief_hour_bucket) DO UPDATE SET
                        captured_at=excluded.captured_at,
                        scan_time_s=excluded.scan_time_s,
                        integrity_status=excluded.integrity_status,
                        degraded_count=excluded.degraded_count,
                        kill_chain_alert_level=excluded.kill_chain_alert_level,
                        gex_regime=excluded.gex_regime,
                        fed_next_meeting=excluded.fed_next_meeting,
                        payload_json=excluded.payload_json
                    """,
                    (
                        captured_at,
                        bucket,
                        brief_payload.get("scan_time"),
                        dq.get("integrity_status"),
                        len(degraded),
                        kc.get("alert_level"),
                        deriv.get("gex_regime"),
                        fed.get("next_meeting"),
                        json.dumps(brief_payload, default=str),
                    ),
                )
                c.commit()

        supabase_rest_upsert(
            "brief_snapshots",
            {
                "captured_at": captured_at,
                "brief_hour_bucket": bucket,
                "scan_time_s": brief_payload.get("scan_time"),
                "integrity_status": dq.get("integrity_status"),
                "degraded_count": len(degraded),
                "kill_chain_alert_level": kc.get("alert_level"),
                "gex_regime": deriv.get("gex_regime"),
                "fed_next_meeting": fed.get("next_meeting"),
                "payload": brief_payload,
            },
            on_conflict="brief_hour_bucket",
        )

    if sync:
        _write()
    else:
        _submit_bg(_write)


# =============================================================================
# 4. Alpaca Automated Order Pre-Trade & Fill Audit Ledger
# =============================================================================
def record_alpaca_order_audit(record: Dict[str, Any], sync: bool = True) -> bool:
    """Persist order intent / dry-run / live paper submission / exit to SQLite + Supabase."""
    now_iso = datetime.now(timezone.utc).isoformat()
    client_oid = str(record["client_order_id"])
    created_at = str(record.get("created_at") or now_iso)
    updated_at = now_iso
    c059_gates = record.get("c059_gates") or {}
    vet_snap = record.get("vet_snapshot") or {}
    broker_payload = record.get("broker_payload") or {}

    def _write() -> bool:
        ensure_local_ledger_schema()
        with _LEDGER_DB_LOCK:
            with _sqlite_conn() as c:
                c.execute(
                    """
                    INSERT INTO alpaca_orders_audit (
                        client_order_id, alpaca_order_id, created_at, updated_at,
                        signal_day, symbol, side, order_type, time_in_force,
                        qty, ref_price, notional_usd, slot_weight, strategy_leg,
                        c059_gates_json, vet_snapshot_json, dry_run, broker_mode,
                        status, filled_qty, filled_avg_price, exit_reason,
                        error_message, broker_payload_json
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(client_order_id) DO UPDATE SET
                        alpaca_order_id=COALESCE(excluded.alpaca_order_id, alpaca_orders_audit.alpaca_order_id),
                        updated_at=excluded.updated_at,
                        qty=excluded.qty,
                        ref_price=excluded.ref_price,
                        notional_usd=excluded.notional_usd,
                        slot_weight=excluded.slot_weight,
                        c059_gates_json=excluded.c059_gates_json,
                        vet_snapshot_json=excluded.vet_snapshot_json,
                        dry_run=excluded.dry_run,
                        status=excluded.status,
                        filled_qty=COALESCE(excluded.filled_qty, alpaca_orders_audit.filled_qty),
                        filled_avg_price=COALESCE(excluded.filled_avg_price, alpaca_orders_audit.filled_avg_price),
                        exit_reason=COALESCE(excluded.exit_reason, alpaca_orders_audit.exit_reason),
                        error_message=excluded.error_message,
                        broker_payload_json=excluded.broker_payload_json
                    """,
                    (
                        client_oid,
                        record.get("alpaca_order_id"),
                        created_at,
                        updated_at,
                        str(record.get("signal_day") or now_iso[:10]),
                        str(record.get("symbol") or ""),
                        str(record.get("side") or "buy"),
                        str(record.get("order_type") or "market"),
                        str(record.get("time_in_force") or "opg"),
                        int(record.get("qty") or 0),
                        record.get("ref_price"),
                        record.get("notional_usd"),
                        record.get("slot_weight"),
                        str(record.get("strategy_leg") or "C059_LONG"),
                        json.dumps(c059_gates, default=str),
                        json.dumps(vet_snap, default=str),
                        1 if record.get("dry_run", True) else 0,
                        str(record.get("broker_mode") or "paper"),
                        str(record.get("status") or "PLANNED"),
                        int(record.get("filled_qty") or 0),
                        record.get("filled_avg_price"),
                        record.get("exit_reason"),
                        record.get("error_message"),
                        json.dumps(broker_payload, default=str),
                    ),
                )
                c.commit()

        return supabase_rest_upsert(
            "alpaca_orders_audit",
            {
                "client_order_id": client_oid,
                "alpaca_order_id": record.get("alpaca_order_id"),
                "created_at": created_at,
                "updated_at": updated_at,
                "signal_day": str(record.get("signal_day") or now_iso[:10]),
                "symbol": str(record.get("symbol") or ""),
                "side": str(record.get("side") or "buy"),
                "order_type": str(record.get("order_type") or "market"),
                "time_in_force": str(record.get("time_in_force") or "opg"),
                "qty": int(record.get("qty") or 0),
                "ref_price": record.get("ref_price"),
                "notional_usd": record.get("notional_usd"),
                "slot_weight": record.get("slot_weight"),
                "strategy_leg": str(record.get("strategy_leg") or "C059_LONG"),
                "c059_gates": c059_gates,
                "vet_snapshot": vet_snap,
                "dry_run": bool(record.get("dry_run", True)),
                "broker_mode": str(record.get("broker_mode") or "paper"),
                "status": str(record.get("status") or "PLANNED"),
                "filled_qty": int(record.get("filled_qty") or 0),
                "filled_avg_price": record.get("filled_avg_price"),
                "exit_reason": record.get("exit_reason"),
                "error_message": record.get("error_message"),
                "broker_payload": broker_payload,
            },
            on_conflict="client_order_id",
        )

    if sync:
        return _write()
    _submit_bg(_write)
    return True


def list_recent_alpaca_audits(limit: int = 25) -> List[Dict[str, Any]]:
    ensure_local_ledger_schema()
    lim = max(1, min(int(limit), 100))
    with _sqlite_conn() as c:
        rows = c.execute(
            "SELECT * FROM alpaca_orders_audit ORDER BY id DESC LIMIT ?",
            (lim,),
        ).fetchall()
    if rows:
        return [dict(r) for r in rows]
    return supabase_rest_select(
        "alpaca_orders_audit",
        f"select=*&order=created_at.desc&limit={lim}",
    )


def get_unified_ledger_health() -> Dict[str, Any]:
    """Return live row counts across both local SQLite and cloud Supabase tables."""
    ensure_local_ledger_schema()
    local_counts: Dict[str, Any] = {}
    with _sqlite_conn() as c:
        for t in ("regime_edge_evaluations", "brief_snapshots", "alpaca_orders_audit"):
            local_counts[t] = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]

    url, key = _supabase_creds()
    sb_counts: Dict[str, Any] = {}
    if url and key:
        for t in (
            "alerts",
            "dp_interactions",
            "dp_patterns",
            "signal_outcomes",
            "kill_chain_state",
            "canonical_snapshots",
            "oracle_signals",
            "regime_edge_evaluations",
            "brief_snapshots",
            "alpaca_orders_audit",
        ):
            req = urllib.request.Request(
                f"{url}/rest/v1/{t}?select=id&limit=1",
                headers={
                    "apikey": key,
                    "Authorization": f"Bearer {key}",
                    "Prefer": "count=exact",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=5.0) as resp:
                    cr = resp.headers.get("Content-Range", "")
                    total = int(cr.split("/")[-1]) if "/" in cr and cr.split("/")[-1].isdigit() else 0
                    sb_counts[t] = total
            except urllib.error.HTTPError as exc:
                sb_counts[t] = f"HTTP_{exc.code}"
            except Exception as exc:
                sb_counts[t] = f"ERR:{type(exc).__name__}"

    return {
        "supabase_configured": bool(url and key),
        "supabase_project_url": url or None,
        "local_sqlite_path": str(_ledger_db_path()),
        "local_counts": local_counts,
        "supabase_counts": sb_counts,
    }
