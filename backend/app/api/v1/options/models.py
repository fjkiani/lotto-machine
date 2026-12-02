"""Pydantic models for options flow API."""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class OptionFlow(BaseModel):
    """Most active option"""
    symbol: str
    strike: float
    expiration: str
    option_type: str = Field(..., description="CALL or PUT")
    volume: int
    open_interest: int
    last_price: float
    bid: float
    ask: float
    implied_volatility: Optional[float] = None


class UnusualActivity(BaseModel):
    """Unusual options activity"""
    symbol: str
    strike: float
    expiration: str
    option_type: str = Field(..., description="CALL or PUT")
    volume: int
    open_interest: int
    volume_oi_ratio: float
    last_price: float
    reason: str = Field(..., description="Why it's unusual")


class StrikeZone(BaseModel):
    """Call/Put accumulation zone"""
    strike: float
    expiration: str
    total_volume: int
    total_oi: int
    avg_price: float
    direction: str = Field(..., description="CALL or PUT")


class Sweep(BaseModel):
    """Options sweep"""
    symbol: str
    strike: float
    expiration: str
    option_type: str = Field(..., description="CALL or PUT")
    contracts: int
    premium: float
    timestamp: datetime


class OptionsFlowResponse(BaseModel):
    """Options flow response"""
    symbol: str
    flow: List[Dict] = Field(default_factory=list, description="Unified options flow rows for frontend table")
    summary: Optional[Dict] = Field(default=None, description="Aggregated call/put volume, P/C ratio, unusual count")
    most_active: List[OptionFlow] = Field(default_factory=list)
    unusual_activity: List[UnusualActivity] = Field(default_factory=list)
    call_put_ratio: float = Field(..., description="Call/Put volume ratio")
    accumulation_zones: Dict[str, List[StrikeZone]] = Field(
        default_factory=dict,
        description="calls and puts accumulation zones",
    )
    sweeps: List[Sweep] = Field(default_factory=list)
    source: str = "cboe"
    timestamp: datetime
