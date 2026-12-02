"""Pydantic models for darkpool API responses."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class DPLevel(BaseModel):
    """A single dark pool price level."""
    price: float
    volume: int
    level_type: str = Field(..., description="SUPPORT, RESISTANCE, or BATTLEGROUND")
    strength: float = Field(..., ge=0, le=100, description="Strength score 0-100")
    distance_from_price: Optional[float] = None


class DPPrint(BaseModel):
    """A single dark pool trade print."""
    price: float
    volume: int
    side: str = Field(..., description="BUY or SELL")
    timestamp: datetime


class DPSummary(BaseModel):
    """Aggregated dark pool summary."""
    total_volume: int
    dp_percent: float
    buying_pressure: float
    dp_position_dollars: Optional[float] = None
    net_short_dollars: Optional[float] = None
    short_volume_pct: Optional[float] = None
    dvr_zone: Optional[str] = None
    dvr_label: Optional[str] = None
    dvr_layer3_triggered: Optional[bool] = None
    dvr_interpretation: Optional[str] = None
    nearest_support: Optional[DPLevel] = None
    nearest_resistance: Optional[DPLevel] = None
    battlegrounds: List[DPLevel] = Field(default_factory=list)


class DPLevelsResponse(BaseModel):
    symbol: str
    levels: List[DPLevel]
    current_price: float
    date: str
    timestamp: datetime


class DPPrintsResponse(BaseModel):
    symbol: str
    prints: List[DPPrint]
    count: int
    timestamp: datetime


class DPSummaryResponse(BaseModel):
    symbol: str
    summary: DPSummary
    timestamp: datetime
