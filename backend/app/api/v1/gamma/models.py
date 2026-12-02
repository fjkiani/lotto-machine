"""Pydantic models for gamma API."""
from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class GammaWallResponse(BaseModel):
    """A strike with significant gamma exposure."""
    strike: float
    gex: float
    open_interest: int = 0
    signal: str = Field(..., description="SUPPORT or RESISTANCE")


class GammaResponse(BaseModel):
    """Gamma exposure response"""
    symbol: str
    gamma_flip_level: Optional[float] = None
    current_regime: str = Field(..., description="POSITIVE or NEGATIVE")
    total_gex: float = Field(..., description="Total gamma exposure")
    total_gex_raw: float = Field(..., description="Raw total gamma exposure notional")
    total_gex_millions: float = Field(..., description="Total gamma exposure in USD millions")
    gex_units: Dict[str, str] = Field(default_factory=dict, description="Unit labels for GEX fields")
    max_pain: Optional[float] = None
    call_put_ratio: float = Field(..., description="Call/Put OI ratio")
    gamma_walls: List[GammaWallResponse] = Field(default_factory=list)
    negative_zones: List[GammaWallResponse] = Field(default_factory=list)
    current_price: float
    distance_to_flip: Optional[float] = None
    total_contracts: int = 0
    total_calls: int = 0
    total_puts: int = 0
    source: str = "cboe"
    timestamp: datetime
