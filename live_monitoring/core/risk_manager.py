#!/usr/bin/env python3
"""
RISK MANAGER - Hard Risk Limits
================================
Enforces strict risk management rules:
- Position limits (max open, correlated, sector)
- Stop loss placement (exact distance from DP battlefield)
- Circuit breakers (daily drawdown limits)
- Position correlation tracking

Author: Alpha's AI Hedge Fund
Date: 2025-01-XX
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set
from datetime import datetime
import json
import logging
import os
import yfinance as yf
import pandas as pd

logger = logging.getLogger(__name__)

CIRCUIT_BREAKER_STATE_FILE = "/tmp/risk_manager_circuit_breaker.json"
# Live guardian path — tests monkeypatch this so offline suites ignore stale /tmp snaps.
INTRADAY_SNAPSHOT_PATH = "/tmp/intraday_snapshot.json"
REGIME_VETO_TYPES = frozenset({"CRASH_SHORT_VETO", "H2_SHORT_RIP_KILLED_ROUND4"})
DEFENSIVE_DURATION_SYMBOLS = frozenset({"TLT", "IEF", "SHY", "BIL"})
C059_MACRO_CASCADE_VETO_REASON = (
    "C059_MACRO_CASCADE_VETO: HYG/IEF 20d < -2.0% or IEF 20d < -3.0%"
)


@dataclass
class Position:
    """Represents an open position"""
    symbol: str
    entry_price: float
    stop_loss: float
    position_size_pct: float
    signal_type: str
    opened_at: datetime


@dataclass
class RiskLimits:
    """Hard risk limits"""
    max_position_size_pct: float = 0.02  # 2% per trade
    max_daily_drawdown_pct: float = 0.05  # 5% daily limit
    max_open_positions: int = 5  # Max simultaneous positions
    max_correlated_positions: int = 2  # Max correlated (e.g., SPY + QQQ)
    max_sector_exposure_pct: float = 0.40  # 40% max in one sector
    circuit_breaker_pnl_pct: float = -0.03  # -3% P&L = stop all trading
    stop_loss_buffer_atr_mult: float = 1.5  # Stop = DP edge + 1.5 * ATR
    min_stop_distance_pct: float = 0.005  # Minimum 0.5% from entry
    apply_inverse_vix_scale: bool = False  # Legacy callers off; enable per signal or limits
    enforce_c059_macro_gate: bool = True  # Round-6 C059 historical risk control (UNPROVEN edge)


class RiskManager:
    """Manages risk limits and position tracking"""
    
    def __init__(self, limits: RiskLimits = None, initial_capital: float = 100000.0):
        self.limits = limits or RiskLimits()
        self.initial_capital = initial_capital
        self.current_capital = initial_capital
        self.open_positions: List[Position] = []
        self.daily_pnl: float = 0.0
        self.daily_pnl_pct: float = 0.0
        self.circuit_breaker_triggered: bool = False
        
        # ALL_16 (Round 5) + UNTOUCHED_12 (Round 7) — 28-ETF correlation clusters
        self.correlated_groups = [
            {
                'SPY', 'QQQ', 'DIA', 'IWM', 'XLK', 'XLY', 'XLI', 'XLF', 'SMH', 'IGV',
                'KBE', 'XHB', 'XME',
            },
            {
                'SMH', 'XLK', 'QQQ', 'IGV', 'AAPL', 'MSFT', 'GOOGL', 'GOOG', 'META',
                'AMZN', 'NVDA', 'AMD', 'AVGO', 'TSM',
            },
            {'XLV', 'XLP', 'XLU'},
            {'TLT', 'IEF', 'SHY', 'BIL'},
            {'XLE', 'GLD', 'GDX', 'SLV'},
            {'XBI', 'IBB'},
            {'EEM', 'EFA', 'EWJ', 'EWZ'},
            {'VNQ'},
        ]
        
        logger.info("🛡️  Risk Manager initialized")
        logger.info(f"   Initial capital: ${initial_capital:,.0f}")
        logger.info(f"   Max position: {self.limits.max_position_size_pct:.0%}")
        logger.info(f"   Max open: {self.limits.max_open_positions}")
        logger.info(f"   Max correlated: {self.limits.max_correlated_positions}")
        logger.info(f"   Circuit breaker: {self.limits.circuit_breaker_pnl_pct:.0%}")
    
    def get_current_account_value(self) -> float:
        """
        Calculate real-time account value
        
        Account value = initial capital + open positions value + daily P&L
        
        Returns:
            Current account value in dollars
        """
        # Calculate open positions value (simplified - assumes positions at entry price)
        # In production, you'd mark-to-market positions
        open_positions_value = sum(
            p.position_size_pct * self.initial_capital 
            for p in self.open_positions
        )
        
        # Account value = initial capital + P&L
        account_value = self.initial_capital + (self.daily_pnl_pct * self.initial_capital)
        
        return max(account_value, 0.0)  # Can't go negative

    @staticmethod
    def _normalize_trade_direction(direction: Optional[str], signal: Any = None) -> str:
        if direction:
            return str(direction).strip().upper()
        if signal is not None:
            for attr in ("action", "direction", "side"):
                val = getattr(signal, attr, None)
                if val:
                    return str(val).strip().upper()
        return ""

    @staticmethod
    def _credit_telemetry_from_context(
        regime_context: Optional[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        if not regime_context:
            return None
        nested = regime_context.get("credit_rate_telemetry")
        if isinstance(nested, dict):
            return nested
        if any(
            k in regime_context
            for k in ("c059_macro_gate_pass", "c059_credit20_pass", "c059_rate20_pass")
        ):
            return regime_context
        return None

    def _is_c059_cascade_blocked(
        self,
        direction: str,
        regime_context: Optional[Dict[str, Any]],
        symbol: Optional[str] = None,
    ) -> Optional[str]:
        action = self._normalize_trade_direction(direction)
        if action not in ("LONG", "BUY"):
            return None
        sym = (symbol or "").upper()
        if sym in DEFENSIVE_DURATION_SYMBOLS:
            return None
        if not self.limits.enforce_c059_macro_gate:
            return None
        telemetry = self._credit_telemetry_from_context(regime_context)
        if not telemetry:
            return None
        if telemetry.get("c059_macro_gate_pass") is False:
            return C059_MACRO_CASCADE_VETO_REASON
        if telemetry.get("c059_credit20_pass") is False:
            return C059_MACRO_CASCADE_VETO_REASON
        if telemetry.get("c059_rate20_pass") is False:
            return C059_MACRO_CASCADE_VETO_REASON
        return None

    @staticmethod
    def _regime_veto_active(signal) -> bool:
        if signal is None:
            return False
        veto = getattr(signal, "regime_veto", None)
        if isinstance(veto, dict):
            return veto.get("veto_type") in REGIME_VETO_TYPES
        if veto in REGIME_VETO_TYPES:
            return True
        return False

    def _scale_for_inverse_vix(self, signal, position_pct: float, position_value: float) -> tuple[float, float]:
        apply_scale = self.limits.apply_inverse_vix_scale or bool(
            getattr(signal, "apply_inverse_vix", False)
        )
        if not apply_scale:
            return position_pct, position_value
        vix = getattr(signal, "vix", None)
        if vix is None:
            return position_pct, position_value
        try:
            vix_f = float(vix)
        except (TypeError, ValueError):
            return position_pct, position_value
        if vix_f <= 22.0:
            return position_pct, position_value
        factor = min(1.0, 22.0 / vix_f)
        return position_pct * factor, position_value * factor

    def calculate_position_size(
        self, 
        signal,  # Union[LiveSignal, LotterySignal] - using Any for now to avoid import issues
        risk_pct: Optional[float] = None
    ) -> tuple[float, float]:
        """
        Calculate position size based on signal type and account value
        
        Regular signals: 2% risk
        Lottery signals: 0.5-1% risk (can lose 100%)
        
        Args:
            signal: LiveSignal or LotterySignal
            risk_pct: Optional override for risk percentage
        
        Returns:
            (position_size_pct, position_size_dollars)
        """
        account_value = self.get_current_account_value()

        if self._regime_veto_active(signal):
            veto = getattr(signal, "regime_veto", None)
            label = veto if isinstance(veto, str) else (veto or {}).get("veto_type", "REGIME_VETO")
            logger.warning(
                "Regime veto %s — position size forced to 0",
                label,
            )
            return 0.0, 0.0

        # Determine if this is a lottery signal
        is_lottery = False
        try:
            # Check if signal has lottery-specific attributes
            if hasattr(signal, 'strike') and hasattr(signal, 'option_type'):
                is_lottery = True
            # Or check signal_type
            elif hasattr(signal, 'signal_type'):
                from lottery_signals import SignalType
                if SignalType.is_lottery(signal.signal_type):
                    is_lottery = True
        except:
            pass
        
        # Determine risk percentage
        if risk_pct is not None:
            # Use provided risk_pct
            pass
        elif is_lottery:
            # Lottery signals: smaller risk (0.5-1%)
            if signal.confidence > 0.85:
                risk_pct = 0.01  # 1% risk
            elif signal.confidence > 0.75:
                risk_pct = 0.005  # 0.5% risk
            else:
                risk_pct = 0.0  # Don't take <75% confidence on 0DTE
        else:
            # Regular signals: standard 2% risk
            risk_pct = self.limits.max_position_size_pct  # 0.02 (2%)
        
        if risk_pct <= 0:
            return 0.0, 0.0

        kill_count = int(
            getattr(signal, "regime_kill_count", 0)
            or getattr(signal, "kill_count", 0)
            or 0
        )
        if kill_count >= 3:
            logger.warning(
                "triple_kill: %s kill_count=%s — position size forced to 0 (no 0.10 floor)",
                getattr(signal, "symbol", "?"),
                kill_count,
            )
            return 0.0, 0.0
        
        # Calculate max position value based on risk
        max_position_value = account_value * risk_pct
        
        # Calculate actual position size
        # Position size is the dollar amount we can risk, not the total position value
        # For lottery signals: position size = max risk (premium can go to zero)
        # For regular signals: position size = max risk / stop distance percentage
        
        if is_lottery:
            # For options, we risk the premium (can lose 100%)
            # Position size = max risk dollars (this is the premium we pay)
            premium = getattr(signal, 'entry_price', 0.0)
            if premium > 0:
                contract_multiplier = getattr(signal, 'contract_multiplier', 100) or 100
                contract_cost = premium * contract_multiplier
                max_contracts = int(max_position_value / contract_cost)
                position_value = max_contracts * contract_cost
                position_pct = (position_value / account_value) if account_value > 0 else 0.0
            else:
                position_pct = risk_pct  # Fallback
                position_value = max_position_value
        else:
            # Regular signals: position size based on stop distance
            # If stop is 1% away, we can risk 2% of account = 200% position size
            # But we cap at max_position_size_pct to avoid over-leveraging
            stop_distance_pct = abs(signal.entry_price - signal.stop_price) / signal.entry_price if signal.entry_price > 0 else 0.01
            
            if stop_distance_pct > 0:
                # Position size = risk_pct / stop_distance_pct
                # Example: 2% risk / 1% stop = 200% position (2x leverage)
                # But cap at max_position_size_pct to avoid over-leveraging
                calculated_pct = risk_pct / stop_distance_pct
                position_pct = min(calculated_pct, self.limits.max_position_size_pct)
                position_value = account_value * position_pct
            else:
                position_pct = risk_pct  # Fallback
                position_value = max_position_value

        if kill_count > 0:
            try:
                from backend.app.signals.high_vix_regime_engine import apply_triple_kill_sizing

                sk = apply_triple_kill_sizing(kill_count, base_size=position_pct or risk_pct)
                if sk.get("no_trade"):
                    return 0.0, 0.0
                position_pct = float(sk["recommended_size"])
                position_value = account_value * position_pct
            except Exception as exc:
                logger.debug("regime kill sizing skipped: %s", exc)

        position_pct, position_value = self._scale_for_inverse_vix(
            signal, position_pct, position_value
        )

        return position_pct, position_value
    
    def can_open_position(
        self,
        symbol: str,
        position_size_pct: float,
        signal=None,
        regime_context: Optional[Dict[str, Any]] = None,
        direction: Optional[str] = None,
    ) -> tuple[bool, str]:
        """
        Check if we can open a new position
        
        Returns:
            (can_open: bool, reason: str)
        """
        trade_dir = self._normalize_trade_direction(direction, signal)
        c059_block = self._is_c059_cascade_blocked(trade_dir, regime_context, symbol)
        if c059_block:
            return False, c059_block

        if self._regime_veto_active(signal):
            veto = getattr(signal, "regime_veto", None)
            label = veto if isinstance(veto, str) else (veto or {}).get("veto_type", "REGIME_VETO")
            return False, f"Regime veto active: {label}"

        # Circuit breaker check (internal)
        if self.circuit_breaker_triggered:
            return False, "Circuit breaker triggered - trading halted"
        
        # ── Gate circuit breaker / live thesis (reads intraday snapshot) ──
        # PIT / historical replay with regime_context must NOT consult live
        # SPY put-wall thesis — that snapshot is today's guardian state and
        # would poison crisis-day allows (e.g. TLT LONG on 2020-03-16).
        if not regime_context:
            try:
                _snap_path = INTRADAY_SNAPSHOT_PATH
                if os.path.exists(_snap_path):
                    with open(_snap_path) as _f:
                        _snap = json.load(_f)
                    if _snap.get("circuit_breaker_active"):
                        _reason = _snap.get("circuit_breaker_reason", "Gate circuit breaker active")
                        return False, f"Gate circuit breaker: {_reason}"
                    if _snap.get("market_open") and not _snap.get("thesis_valid", True):
                        _reason = _snap.get("thesis_invalidation_reason", "Thesis invalid")
                        return False, f"Thesis invalid: {_reason}"
            except Exception:
                pass  # Don't block on snapshot read failure
        
        # Daily drawdown check (limit is positive magnitude, PnL is signed)
        if self.daily_pnl_pct <= -self.limits.max_daily_drawdown_pct:
            return False, f"Daily drawdown limit reached: {self.daily_pnl_pct:.2%}"
        
        # Max open positions check
        if len(self.open_positions) >= self.limits.max_open_positions:
            return False, f"Max open positions reached: {len(self.open_positions)}/{self.limits.max_open_positions}"
        
        # Position size check
        if position_size_pct > self.limits.max_position_size_pct:
            return False, f"Position size {position_size_pct:.2%} exceeds limit {self.limits.max_position_size_pct:.2%}"
        
        # Correlated positions check
        correlated_count = self._count_correlated_positions(symbol)
        if correlated_count >= self.limits.max_correlated_positions:
            return False, f"Max correlated positions reached: {correlated_count}/{self.limits.max_correlated_positions}"
        
        # Sector exposure check
        sector_exposure = self._calculate_sector_exposure(symbol, position_size_pct)
        if sector_exposure > self.limits.max_sector_exposure_pct:
            return False, f"Sector exposure {sector_exposure:.2%} exceeds limit {self.limits.max_sector_exposure_pct:.2%}"
        
        return True, "OK"

    def calculate_stop_and_size(
        self,
        symbol: str,
        entry_price: float,
        dp_battlefield_level: float,
        signal=None,
        regime_context: Optional[Dict[str, Any]] = None,
        direction: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Stop + size with optional C059 macro cascade gate (historical UNPROVEN risk control)."""
        trade_dir = self._normalize_trade_direction(direction, signal)
        c059_block = self._is_c059_cascade_blocked(trade_dir, regime_context, symbol)
        if c059_block:
            return {
                "stop_loss": None,
                "position_size_pct": 0.0,
                "contracts": 0,
                "blocked": True,
                "block_reason": c059_block,
            }

        stop_loss = self.calculate_stop_loss(
            entry_price, dp_battlefield_level, symbol
        )
        position_size_pct = 0.0
        contracts = 0
        if signal is not None:
            position_size_pct, position_value = self.calculate_position_size(signal)
            if hasattr(signal, "strike") and hasattr(signal, "option_type"):
                premium = float(getattr(signal, "entry_price", 0.0) or 0.0)
                mult = int(getattr(signal, "contract_multiplier", 100) or 100)
                if premium > 0 and mult > 0:
                    contracts = int(position_value / (premium * mult))
        else:
            position_size_pct = self.limits.max_position_size_pct

        return {
            "stop_loss": stop_loss,
            "position_size_pct": position_size_pct,
            "contracts": contracts,
            "blocked": False,
            "block_reason": None,
        }
    
    def calculate_stop_loss(self, entry_price: float, dp_battlefield_level: float, 
                           symbol: str, lookback_days: int = 14) -> float:
        """
        Calculate stop loss: DP battlefield edge + (1.5 * ATR)
        
        Args:
            entry_price: Entry price
            dp_battlefield_level: Nearest DP battleground level
            symbol: Ticker symbol
            lookback_days: Days for ATR calculation
        
        Returns:
            Stop loss price
        """
        try:
            # Calculate ATR
            ticker = yf.Ticker(symbol)
            hist = ticker.history(period=f'{lookback_days}d', interval='1d')
            
            if hist.empty or len(hist) < 2:
                # Fallback: use 0.5% minimum
                atr = entry_price * 0.005
            else:
                # Calculate True Range
                high_low = hist['High'] - hist['Low']
                high_close = (hist['High'] - hist['Close'].shift()).abs()
                low_close = (hist['Low'] - hist['Close'].shift()).abs()
                
                tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
                atr = tr.rolling(window=min(14, len(tr))).mean().iloc[-1]
            
            # Stop = DP battlefield edge + (1.5 * ATR)
            if entry_price > dp_battlefield_level:  # Above battlefield
                stop = dp_battlefield_level - (self.limits.stop_loss_buffer_atr_mult * atr)
            else:  # Below battlefield
                stop = dp_battlefield_level + (self.limits.stop_loss_buffer_atr_mult * atr)
            
            # Ensure minimum distance
            min_stop = entry_price * (1 - self.limits.min_stop_distance_pct) if entry_price > dp_battlefield_level else entry_price * (1 + self.limits.min_stop_distance_pct)
            
            if entry_price > dp_battlefield_level:
                stop = min(stop, min_stop)  # Stop can't be higher than entry - min distance
            else:
                stop = max(stop, min_stop)  # Stop can't be lower than entry + min distance
            
            return stop
            
        except Exception as e:
            logger.warning(f"Error calculating ATR for {symbol}: {e}")
            # Fallback: 0.5% from entry
            return entry_price * (1 - self.limits.min_stop_distance_pct) if entry_price > dp_battlefield_level else entry_price * (1 + self.limits.min_stop_distance_pct)
    
    def add_position(self, position: Position):
        """Add a new position"""
        self.open_positions.append(position)
        logger.info(f"📊 Position opened: {position.symbol} @ ${position.entry_price:.2f} ({position.position_size_pct:.1%})")
    
    def close_position(self, symbol: str, exit_price: float):
        """Close a position and update P&L"""
        position = next((p for p in self.open_positions if p.symbol == symbol), None)
        if position:
            self.open_positions.remove(position)
            
            # Calculate P&L
            pnl_pct = (exit_price - position.entry_price) / position.entry_price
            pnl = pnl_pct * position.position_size_pct
            
            self.daily_pnl += pnl
            self.daily_pnl_pct += pnl_pct * position.position_size_pct
            
            logger.info(f"📊 Position closed: {symbol} @ ${exit_price:.2f} (P&L: {pnl_pct:+.2%})")
            
            # Check circuit breaker
            if self.daily_pnl_pct <= self.limits.circuit_breaker_pnl_pct:
                self.circuit_breaker_triggered = True
                logger.error(f"🚨 CIRCUIT BREAKER TRIGGERED: Daily P&L {self.daily_pnl_pct:.2%} <= {self.limits.circuit_breaker_pnl_pct:.2%}")
                self._persist_circuit_breaker_state()
    
    def reset_daily(self):
        """Reset daily counters (call at start of trading day)"""
        self.daily_pnl = 0.0
        self.daily_pnl_pct = 0.0
        self.circuit_breaker_triggered = False
        # Clear persisted circuit breaker state
        try:
            if os.path.exists(CIRCUIT_BREAKER_STATE_FILE):
                os.remove(CIRCUIT_BREAKER_STATE_FILE)
        except Exception:
            pass
        logger.info("🔄 Daily risk counters reset")

    def _persist_circuit_breaker_state(self):
        """Write circuit breaker state to disk so the gate can read it."""
        try:
            state = {
                "triggered": True,
                "daily_pnl_pct": round(self.daily_pnl_pct, 4),
                "limit_pct": self.limits.circuit_breaker_pnl_pct,
                "triggered_at": datetime.now().isoformat(),
                "open_positions": len(self.open_positions),
            }
            with open(CIRCUIT_BREAKER_STATE_FILE, "w") as f:
                json.dump(state, f, indent=2)
            logger.info(f"🛡️ Circuit breaker state persisted to {CIRCUIT_BREAKER_STATE_FILE}")
        except Exception as e:
            logger.warning(f"Failed to persist circuit breaker state: {e}")
    
    def _count_correlated_positions(self, symbol: str) -> int:
        """Count how many correlated positions are open"""
        for group in self.correlated_groups:
            if symbol in group:
                return sum(1 for p in self.open_positions if p.symbol in group)
        return 0
    
    def _calculate_sector_exposure(self, symbol: str, new_position_pct: float) -> float:
        """Calculate total sector exposure if we add this position"""
        # Simple sector mapping (can be enhanced)
        tech_symbols = {'AAPL', 'MSFT', 'GOOGL', 'GOOG', 'META', 'AMZN', 'NVDA', 'AMD', 'AVGO', 'TSM'}
        
        if symbol in tech_symbols:
            existing_tech_exposure = sum(
                p.position_size_pct for p in self.open_positions 
                if p.symbol in tech_symbols
            )
            return existing_tech_exposure + new_position_pct
        
        return new_position_pct
    
    def get_risk_summary(self) -> Dict:
        """Get current risk summary"""
        return {
            'open_positions': len(self.open_positions),
            'max_positions': self.limits.max_open_positions,
            'daily_pnl_pct': self.daily_pnl_pct,
            'daily_drawdown_limit': self.limits.max_daily_drawdown_pct,
            'circuit_breaker_triggered': self.circuit_breaker_triggered,
            'positions': [
                {
                    'symbol': p.symbol,
                    'entry': p.entry_price,
                    'size_pct': p.position_size_pct
                }
                for p in self.open_positions
            ]
        }

