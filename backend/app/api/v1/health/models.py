"""Pydantic models for health API."""
from typing import List, Optional

from pydantic import BaseModel


class CheckerHealthResponse(BaseModel):
    """Health response for a single checker"""
    name: str
    display_name: str
    emoji: str
    status: str
    last_run: Optional[str]
    last_success: Optional[str]
    last_error: Optional[str]
    alerts_today: int
    alerts_24h: int
    win_rate_7d: Optional[float]
    total_trades_7d: int
    expected_interval: int
    run_conditions: str
    time_since_last_run: Optional[str]


class HealthSummaryResponse(BaseModel):
    """Overall health summary"""
    total_checkers: int
    healthy: int
    warning: int
    error: int
    disabled: int
    not_applicable: int
    checkers: List[CheckerHealthResponse]
    timestamp: str
