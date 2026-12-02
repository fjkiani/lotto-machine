"""GET /signals/scorecard."""
import logging
import sqlite3
from datetime import datetime, timedelta
from typing import Optional

import yfinance as yf
from fastapi import HTTPException, Query

from .router import router

logger = logging.getLogger(__name__)

@router.get("/signals/scorecard")
async def get_signal_scorecard(
    date: Optional[str] = Query(None, description="Target date YYYY-MM-DD (defaults to today, falling back to latest active session pre-market)"),
):
    """P&L scorecard: tracks directional signals for `date` against session prices."""
    try:
        from backend.app.signals.sources.alert_db_source import _resolve_db_path
        alerts_path = _resolve_db_path()
        if not alerts_path:
            return {"entries": [], "count": 0, "message": "No alerts DB"}

        conn = sqlite3.connect(str(alerts_path))
        conn.row_factory = sqlite3.Row
        requested_date = (date or "").strip() or None
        today = requested_date or datetime.now().strftime("%Y-%m-%d")
        used_fallback_date = False
        if not requested_date:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM alerts WHERE timestamp LIKE ?",
                (f"{today}%",),
            ).fetchone()[0]
            if cnt == 0:
                latest_row = conn.execute(
                    "SELECT SUBSTR(MAX(timestamp), 1, 10) FROM alerts WHERE timestamp IS NOT NULL"
                ).fetchone()
                if latest_row and latest_row[0]:
                    today = str(latest_row[0])
                    used_fallback_date = True

        rows = conn.execute(
            "SELECT rowid as id, * FROM alerts WHERE timestamp LIKE ? ORDER BY timestamp DESC",
            (f"{today}%",),
        ).fetchall()
        conn.close()

        from backend.app.signals.classifier import classify_alert
        import json
        from pathlib import Path

        symbol_signals = {}
        for row in rows:
            d = dict(row)
            at = d.get("alert_type", "")
            sym = d.get("symbol") or "SPY"
            action, _ = classify_alert(at, str(d.get("description") or d.get("content") or ""))
            if action in ("LONG", "SHORT") and sym not in symbol_signals:
                for s in sym.split(","):
                    s = s.strip().upper()
                    if s and s not in symbol_signals:
                        symbol_signals[s] = {
                            "symbol": s,
                            "action": action,
                            "type": at,
                            "source": d.get("source", "alerts_db"),
                            "timestamp": d.get("timestamp", ""),
                        }

        # Augment with C059 / Regime actionable signals & Gate directional signals for `today`
        repo_data = Path(__file__).resolve().parents[5] / "data"
        ledger_db = repo_data / "zeta_trading_ledger.db"
        if ledger_db.is_file():
            try:
                with sqlite3.connect(str(ledger_db)) as lconn:
                    lconn.row_factory = sqlite3.Row
                    ev_rows = lconn.execute(
                        "SELECT actionable_c059_symbols, actionable_h1_symbols, actionable_h3_symbols, evaluated_at FROM regime_edge_evaluations WHERE signal_day = ? OR evaluated_at LIKE ? ORDER BY id DESC",
                        (today, f"{today}%"),
                    ).fetchall()
                    for ev in ev_rows:
                        for col, stype in (
                            ("actionable_c059_symbols", "C059_LONG"),
                            ("actionable_h1_symbols", "H1_CAPITULATION_LONG"),
                            ("actionable_h3_symbols", "H3_MEANREV_LONG"),
                        ):
                            for s in json.loads(ev[col] or "[]"):
                                su = str(s).strip().upper()
                                if su and su not in symbol_signals:
                                    symbol_signals[su] = {
                                        "symbol": su,
                                        "action": "LONG",
                                        "type": stype,
                                        "source": "regime_edge_ledger",
                                        "timestamp": ev["evaluated_at"] or f"{today}T09:30:00",
                                    }
            except Exception:
                pass

        gate_json = repo_data / "gate_outcomes.json"
        if gate_json.is_file():
            try:
                for o in json.loads(gate_json.read_text(encoding="utf-8")):
                    if not str(o.get("timestamp") or o.get("date") or "").startswith(today):
                        continue
                    su = str(o.get("ticker") or o.get("symbol") or "").strip().upper()
                    act = str(o.get("direction") or "").strip().upper()
                    if su and act in ("LONG", "SHORT") and su not in symbol_signals:
                        symbol_signals[su] = {
                            "symbol": su,
                            "action": act,
                            "type": f"GATE_{o.get('result') or 'SIGNAL'}",
                            "source": "gate_outcomes",
                            "timestamp": o.get("timestamp") or f"{today}T09:30:00",
                            "explicit_entry": float(o.get("entry_price") or 0) or None,
                        }
            except Exception:
                pass

        if not symbol_signals:
            return {
                "entries": [],
                "count": 0,
                "requested_date": requested_date,
                "resolved_date": today,
                "premarket_previous_session_fallback": used_fallback_date,
            }

        symbols_list = list(symbol_signals.keys())
        try:
            target_dt = datetime.strptime(today, "%Y-%m-%d")
            next_dt = (target_dt + timedelta(days=1)).strftime("%Y-%m-%d")
            if today == datetime.now().strftime("%Y-%m-%d"):
                tickers = yf.download(symbols_list, period="1d", interval="5m", progress=False, threads=True)
            else:
                tickers = yf.download(symbols_list, start=today, end=next_dt, interval="5m", progress=False, threads=True)
        except Exception as exc:
            return {"entries": [], "count": 0, "resolved_date": today, "error": str(exc)}

        entries = []
        for sym, sig_info in symbol_signals.items():
            try:
                sym_data = tickers if len(symbols_list) == 1 else (
                    tickers.xs(sym, level=1, axis=1)
                    if sym in tickers.columns.get_level_values(1) else None
                )
                if sym_data is None or sym_data.empty:
                    continue

                today_data = sym_data[sym_data.index.strftime("%Y-%m-%d") == today]
                if today_data.empty:
                    today_data = sym_data

                if sig_info.get("explicit_entry"):
                    sp = float(sig_info["explicit_entry"])
                else:
                    try:
                        sp_data = today_data.between_time("12:15", "12:30")
                        sp = float(sp_data["Close"].iloc[0]) if not sp_data.empty else float(today_data["Open"].iloc[0])
                    except Exception:
                        sp = float(today_data["Open"].iloc[0])

                cp = float(today_data["Close"].iloc[-1])
                pnl = ((cp - sp) / sp) * 100 * (-1 if sig_info["action"] == "SHORT" else 1)

                entries.append({
                    "symbol": sym,
                    "action": sig_info["action"],
                    "type": sig_info["type"],
                    "signal_price": round(sp, 2),
                    "current_price": round(cp, 2),
                    "high": round(float(today_data["High"].max()), 2),
                    "low": round(float(today_data["Low"].min()), 2),
                    "pnl_pct": round(pnl, 2),
                    "status": "WIN" if pnl > 0.1 else "LOSS" if pnl < -0.1 else "FLAT",
                    "timestamp": sig_info["timestamp"],
                    "source": sig_info["source"],
                })
            except Exception as exc:
                logger.warning(f"Scorecard error for {sym}: {exc}")

        entries.sort(key=lambda x: x["pnl_pct"], reverse=True)
        wins = sum(1 for e in entries if e["status"] == "WIN")
        losses = sum(1 for e in entries if e["status"] == "LOSS")

        return {
            "entries": entries,
            "count": len(entries),
            "requested_date": requested_date,
            "resolved_date": today,
            "premarket_previous_session_fallback": used_fallback_date,
            "wins": wins,
            "losses": losses,
            "win_rate": round(wins / (wins + losses) * 100, 1) if (wins + losses) > 0 else 0,
            "total_pnl": round(sum(e["pnl_pct"] for e in entries), 2),
            "timestamp": datetime.utcnow().isoformat(),
        }
    except Exception as exc:
        logger.error(f"scorecard error: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))
