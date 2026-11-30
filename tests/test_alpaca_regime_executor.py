"""
Deterministic safety, sizing, SIP open-gap override, EOD seal gate, first_up exit,
and unified ledger persistence tests for `alpaca_regime_executor` & `unified_ledger`.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from backend.app.trading import alpaca_regime_executor as are
from core.utils import unified_ledger as ul

_ET = ZoneInfo("America/New_York")


def test_live_alpaca_url_blocked_without_explicit_allow_flag(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "PKTEST1234567890")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "SKTEST1234567890")
    monkeypatch.setenv("ALPACA_BASE_URL", "https://api.alpaca.markets/v2")
    monkeypatch.delenv("ALPACA_ALLOW_LIVE", raising=False)

    with pytest.raises(are.AlpacaExecutionError, match="LIVE_TRADING_LOCKED_REQUIRE_ALPACA_ALLOW_LIVE"):
        are._resolve_alpaca_config()


def test_paper_alpaca_url_allowed_by_default(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "PKTEST1234567890")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "SKTEST1234567890")
    monkeypatch.setenv("ALPACA_BASE_URL", "https://paper-api.alpaca.markets/v2")
    monkeypatch.delenv("ALPACA_ALLOW_LIVE", raising=False)

    cfg = are._resolve_alpaca_config()
    assert cfg["configured"] is True
    assert cfg["broker_mode"] == "paper"
    assert cfg["api_base"] == "https://paper-api.alpaca.markets/v2"


def test_alpaca_sip_open_gap_override_vetoes_false_yfinance_premarket_open(monkeypatch, tmp_path):
    """
    Regression test for live 2026-11-30 09:34 ET catch:
    yfinance reported SLV Open=$39.58 (+0.42% premarket print) -> strict_c059_eligible=True,
    while Alpaca official exchange dailyBar.o=$38.63 vs prevDailyBar.c=$39.41 (-1.98% < -1.00%).
    Executor MUST override and veto SLV with ALPACA_SIP_OPEN_GAP_LT_MINUS_1PCT!
    """
    monkeypatch.setattr(ul, "_ledger_db_path", lambda: tmp_path / "test_ledger.db")
    monkeypatch.setattr(ul, "_supabase_creds", lambda: ("", ""))

    fake_book = {
        "configured": True,
        "broker_mode": "paper",
        "account": {"equity": 100000.0, "cash": 100000.0},
        "clock": {"is_open": False},
        "positions": [],
        "open_orders": [],
        "recent_orders": [],
    }
    today_str = datetime.now(_ET).strftime("%Y-%m-%d")
    fake_regime = {
        "as_of_utc": "2026-11-30T21:05:00+00:00",
        "credit_rate_telemetry": {
            "as_of_day": today_str,
            "vix": 24.2,
            "vol_scaled_slot_weight": min(1.0, 22.0 / 24.2) / 3.0,
            "c059_macro_gate_pass": True,
            "hyg_ief_ret20": -0.002,
            "ief_ret20": 0.005,
        },
        "c059_strict_eligibility_by_symbol": {
            "SLV": {"strict_c059_eligible": True, "gap_signal": 0.0042},
            "GLD": {"strict_c059_eligible": True, "gap_signal": -0.0093},
        },
        "per_symbol": [
            {
                "symbol": "SLV",
                "features": {"day": today_str, "close": 38.75, "ret1": -0.0167, "gap_signal": 0.0042},
                "signals": [{"signal_type": "H1_CAPITULATION_LONG_1D"}],
                "vetoes": [],
            },
            {
                "symbol": "GLD",
                "features": {"day": today_str, "close": 329.00, "ret1": -0.0160, "gap_signal": -0.0093},
                "signals": [{"signal_type": "H1_CAPITULATION_LONG_1D"}],
                "vetoes": [],
            },
        ],
    }
    fake_snaps = {
        "SLV": {"dailyBar": {"o": 38.63, "c": 38.75}, "prevDailyBar": {"c": 39.41}, "latestTrade": {"p": 38.75}},
        "GLD": {"dailyBar": {"o": 331.25, "c": 329.00}, "prevDailyBar": {"c": 334.35}, "latestTrade": {"p": 329.00}},
    }

    monkeypatch.setattr(are, "get_alpaca_account_and_book", lambda: fake_book)
    monkeypatch.setattr(are.hve, "evaluate_regime_edge", lambda symbols=None: fake_regime)
    monkeypatch.setattr(are, "fetch_alpaca_live_snapshots", lambda symbols: fake_snaps)
    monkeypatch.setattr(
        are.hve,
        "vet_proposed_trade",
        lambda sym, side, **kw: {
            "approved": True,
            "features": {"close": 329.00 if sym == "GLD" else 38.75},
            "reasons": ["C059_APPROVED"],
            "spy_hedge_ticket": {"spy_beta_60d": 0.12},
        },
    )

    plan = are.build_daily_execution_plan(symbols=["SLV", "GLD"])
    entry_syms = [o["symbol"] for o in plan["entry_orders"]]
    assert entry_syms == ["GLD"]
    slv_vetoes = [v for v in plan["vetoed_symbols"] if v["symbol"] == "SLV"]
    assert len(slv_vetoes) == 1
    assert "ALPACA_SIP_OPEN_GAP_LT_MINUS_1PCT" in slv_vetoes[0]["vetoes"]

    # Check vol-scaled 3-slot sizing: (22.0 / 24.2) / 3.0 * $100,000 = $30,303.03 -> 92 shares @ $329.00
    gld_order = plan["entry_orders"][0]
    assert gld_order["qty"] == 92
    assert gld_order["time_in_force"] == "opg"
    assert gld_order["strategy_leg"] == "C059_LONG"


def test_first_up_exit_and_dry_run_ledger_persistence(monkeypatch, tmp_path):
    monkeypatch.setattr(ul, "_ledger_db_path", lambda: tmp_path / "test_ledger2.db")
    monkeypatch.setattr(ul, "_supabase_creds", lambda: ("", ""))

    fake_book = {
        "configured": True,
        "broker_mode": "paper",
        "account": {"equity": 100000.0, "cash": 70000.0},
        "clock": {"is_open": False},
        "positions": [{"symbol": "GLD", "qty": "90", "current_price": "335.50"}],
        "open_orders": [],
        "recent_orders": [
            {
                "symbol": "GLD",
                "side": "buy",
                "status": "filled",
                "client_order_id": "zeta-c059-20261127-gld-buy",
                "filled_at": "2026-11-27T14:30:01Z",
            }
        ],
    }
    fake_regime = {
        "as_of_utc": "2026-11-30T21:05:00+00:00",
        "credit_rate_telemetry": {
            "as_of_day": "2026-11-30",
            "vix": 23.0,
            "vol_scaled_slot_weight": min(1.0, 22.0 / 23.0) / 3.0,
            "c059_macro_gate_pass": True,
        },
        "c059_strict_eligibility_by_symbol": {},
        "per_symbol": [
            {"symbol": "GLD", "features": {"day": "2026-11-30", "close": 335.50, "ret1": 0.008}, "signals": [], "vetoes": []}
        ],
    }
    fake_snaps = {
        "GLD": {"dailyBar": {"o": 333.0, "c": 335.50}, "prevDailyBar": {"c": 332.80}, "latestTrade": {"p": 335.50}}
    }

    monkeypatch.setattr(are, "get_alpaca_account_and_book", lambda: fake_book)
    monkeypatch.setattr(are.hve, "evaluate_regime_edge", lambda symbols=None: fake_regime)
    monkeypatch.setattr(are, "fetch_alpaca_live_snapshots", lambda symbols: fake_snaps)

    res = are.execute_daily_plan(dry_run=True, symbols=["GLD"])
    assert res["status"] == "DRY_RUN_VALIDATED"
    assert res["orders_evaluated"] == 1
    assert res["orders_submitted"] == 0
    ex = res["executions"][0]
    assert ex["symbol"] == "GLD"
    assert ex["side"] == "sell"
    assert ex["qty"] == 90
    assert "FIRST_UP_CLOSE_GT_PREV" in ex["exit_reason"]

    audits = ul.list_recent_alpaca_audits(limit=5)
    assert len(audits) == 1
    assert audits[0]["client_order_id"] == ex["client_order_id"]
    assert audits[0]["status"] == "DRY_RUN_VALIDATED"
