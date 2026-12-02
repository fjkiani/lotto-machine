"""Pydantic models for squeeze scanner API."""
from typing import List, Optional

from pydantic import BaseModel, Field


class SqueezeCandidateResponse(BaseModel):
    """Squeeze candidate response model"""
    symbol: str
    score: float = Field(..., description="Squeeze score (0-100)")

    # Component scores
    si_score: float
    borrow_fee_score: float
    ftd_score: float
    dp_support_score: float

    # Raw data
    short_interest_pct: float = Field(..., description="Short interest percentage")
    borrow_fee_pct: float = Field(..., description="Borrow fee percentage")
    ftd_spike_ratio: float = Field(..., description="FTD spike ratio")
    dp_buying_pressure: float = Field(..., description="DP buying pressure %")

    # Trade setup
    entry_price: float
    stop_price: float
    target_price: float
    risk_reward_ratio: float

    # Context
    reasoning: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)

    # DP context
    nearest_dp_support: Optional[float] = None
    nearest_dp_resistance: Optional[float] = None

    # Additional metrics
    days_to_cover: Optional[float] = None
    volume_ratio: Optional[float] = None
    price_change_5d: Optional[float] = None

    timestamp: str


class SqueezeScanResponse(BaseModel):
    """Squeeze scan response"""
    candidates: List[SqueezeCandidateResponse]
    count: int
    timestamp: str
