"""Pydantic models for market API."""
from typing import List

from pydantic import BaseModel


class MarketContextResponse(BaseModel):
    """Market context response"""
    date: str
    spy_change_pct: float
    qqq_change_pct: float
    vix_level: float
    direction: str
    trend_strength: float
    news_sentiment: str
    key_headlines: List[str]
    regime: str
    favor_longs: bool
    favor_shorts: bool
    reduce_size: bool
    avoid_trading: bool
    reasoning: str
    timestamp: str
