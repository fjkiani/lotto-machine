"""Pydantic request models for training endpoints."""
from __future__ import annotations

from typing import Any, Dict, Optional

from pydantic import BaseModel


class SnapshotRequest(BaseModel):
    payload: Dict[str, Any]
    label: str  # reconciled_verdict at time of snapshot
    note: str = ""
    regime: str = "UNKNOWN"  # UPTREND / DOWNTREND / CHOPPY / STRONG_UPTREND etc.
    symbol: str = "SPY"
    confidence: Optional[float] = None  # kill chain confidence score 0-100
    signal_type: Optional[str] = None  # FROM_OPEN / ROLLING / DP_BOUNCE etc.
    direction: Optional[str] = None  # LONG / SHORT
    source: str = "manual"  # "manual" (operator click) or "auto" (background loop)


class OutcomeRequest(BaseModel):
    snapshot_id: str
    outcome: str  # WIN / LOSS / NEUTRAL
    pnl_pct: float  # actual P&L percentage (positive = profit)
    days_elapsed: int  # days since snapshot was taken
    exit_price: Optional[float] = None
    note: str = ""
    source: str = ""  # REQUIRED: source of P&L (e.g. "closed at 2pm, +1.4%")

    @property
    def validated_source(self) -> str:
        return self.source.strip()
