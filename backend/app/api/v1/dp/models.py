"""Pydantic models for DP edge API."""
from typing import Optional

from pydantic import BaseModel


class DPEdgeStats(BaseModel):
    """DP Edge statistics from dp_learning.db"""
    win_rate: float
    total_interactions: int
    bounces: int
    breaks: int
    breakeven_rr: float
    expected_pnl_per_trade: float
    cumulative_pnl: float


class DPDivergenceSignal(BaseModel):
    """DP Divergence signal response"""
    symbol: str
    direction: str  # LONG or SHORT
    signal_type: str  # DP_CONFLUENCE or OPTIONS_DIVERGENCE
    confidence: float
    entry_price: float
    stop_pct: float
    target_pct: float
    reasoning: str
    dp_bias: str
    options_bias: Optional[str] = None
    dp_strength: float
    has_divergence: bool
    timestamp: str
