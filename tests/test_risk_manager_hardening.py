"""Wave 11 — RiskManager options multiplier, correlated groups, vetoes, inverse-VIX."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import pytest

from live_monitoring.core.risk_manager import Position, RiskLimits, RiskManager


@dataclass
class _LotteryOptionSignal:
    strike: float
    option_type: str
    entry_price: float
    confidence: float
    symbol: str = "SPY"
    stop_price: float = 0.0
    contract_multiplier: int = 100


@dataclass
class _EquitySignal:
    symbol: str
    entry_price: float
    stop_price: float
    confidence: float = 0.8
    regime_veto: object = None
    vix: float | None = None
    apply_inverse_vix: bool = False
    regime_kill_count: int = 0


def test_options_contract_multiplier_caps_lottery_size_at_one_percent_risk():
    limits = RiskLimits(max_position_size_pct=0.02)
    rm = RiskManager(limits=limits, initial_capital=100_000.0)
    signal = _LotteryOptionSignal(
        strike=600.0,
        option_type="call",
        entry_price=2.50,
        confidence=0.90,
    )

    pct, dollars = rm.calculate_position_size(signal, risk_pct=0.01)

    assert int(dollars / (2.50 * 100)) == 4
    assert dollars == pytest.approx(1_000.0, rel=1e-6)
    assert pct == pytest.approx(0.01, rel=1e-6)


def test_correlated_groups_block_third_us_equity_etf():
    limits = RiskLimits(max_correlated_positions=2, max_position_size_pct=0.05)
    rm = RiskManager(limits=limits, initial_capital=100_000.0)
    now = datetime.now(timezone.utc)
    rm.open_positions = [
        Position("SPY", 500.0, 490.0, 0.02, "BREAKOUT", now),
        Position("QQQ", 400.0, 390.0, 0.02, "BREAKOUT", now),
    ]

    can_open, reason = rm.can_open_position("XLI", 0.02)

    assert can_open is False
    assert "correlated" in reason.lower()


@pytest.mark.parametrize(
    "veto",
    [
        "CRASH_SHORT_VETO",
        "H2_SHORT_RIP_KILLED_ROUND4",
        {"veto_type": "CRASH_SHORT_VETO"},
    ],
)
def test_regime_veto_forces_zero_size_and_blocks_open(veto):
    limits = RiskLimits()
    rm = RiskManager(limits=limits, initial_capital=100_000.0)
    signal = _EquitySignal(
        symbol="SPY",
        entry_price=500.0,
        stop_price=495.0,
        regime_veto=veto,
    )

    pct, dollars = rm.calculate_position_size(signal)
    assert pct == 0.0
    assert dollars == 0.0

    can_open, reason = rm.can_open_position("SPY", 0.02, signal=signal)
    assert can_open is False
    assert "veto" in reason.lower()


def test_daily_drawdown_gate_allows_flat_pnl_blocks_at_limit():
    limits = RiskLimits(max_daily_drawdown_pct=0.05)
    rm = RiskManager(limits=limits, initial_capital=100_000.0)
    rm.daily_pnl_pct = 0.0

    can_open, reason = rm.can_open_position("SPY", 0.02)
    assert can_open is True
    assert reason == "OK"

    rm.daily_pnl_pct = -0.05
    can_open, reason = rm.can_open_position("SPY", 0.02)
    assert can_open is False
    assert "drawdown" in reason.lower()


def test_apply_inverse_vix_scale_halves_size_when_vix_is_44():
    limits = RiskLimits(max_position_size_pct=0.02, apply_inverse_vix_scale=True)
    rm = RiskManager(limits=limits, initial_capital=100_000.0)
    signal = _EquitySignal(
        symbol="SPY",
        entry_price=100.0,
        stop_price=99.0,
        vix=44.0,
    )

    pct, dollars = rm.calculate_position_size(signal)
    assert pct == pytest.approx(0.01, rel=1e-6)
    assert dollars == pytest.approx(1_000.0, rel=1e-6)