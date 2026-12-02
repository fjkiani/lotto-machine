"""Oracle API pydantic models."""
from typing import Optional, List, Any
from pydantic import BaseModel

class KCLayer(BaseModel):
    name: str
    triggered: bool
    value: float
    unit: str
    signal: str

class KillChainSnapshot(BaseModel):
    score: float
    verdict: str
    direction: str
    confluence: str
    triggered_count: int
    armed: bool
    bullish_points: int
    bearish_points: int
    spy_spot: Optional[float] = None
    layers: List[KCLayer] = []
    total_checks: Optional[int] = None
    activations: Optional[int] = None

class OracleSection(BaseModel):
    summary: Optional[str] = None
    confidence: Optional[float] = None

class OracleSections(BaseModel):
    kill_chain:   Optional[OracleSection] = None
    pre_signal:   Optional[OracleSection] = None
    derivatives:  Optional[OracleSection] = None
    hidden_hands: Optional[OracleSection] = None
    regime:       Optional[OracleSection] = None

class OracleRequest(BaseModel):
    title:   Optional[str] = None
    action:  Optional[str] = None
    symbol: Optional[str] = "SPY"
    regime_kill_count: int = 0
    value:   Optional[str] = None
    price:   Optional[str] = None
    unit:    Optional[str] = None
    result:  Optional[str] = None
    goal:    Optional[str] = None
    layers:  Optional[str] = None
    meaning: Optional[str] = None
    status:  Optional[str] = None
    slug:    Optional[str] = None
    kill_chain_snapshot: Optional[KillChainSnapshot] = None
    oracle_sections: Optional[OracleSections] = None
    provider: Optional[str] = None
    tier: Optional[str] = None
    # analyze (default ZO JSON drill-down) | decide (LONG/SHORT/WATCH spine)
    mode: Optional[str] = None
    spot_vs_call_wall: Optional[str] = None
    note: Optional[str] = None
    fixture: Optional[dict] = None


class DecideRequest(BaseModel):
    """Dedicated buy/sell decision request — never invents WATCH/below defaults."""
    symbol: Optional[str] = "SPY"
    spot_vs_call_wall: Optional[str] = None
    kill_chain: Optional[str] = None
    note: Optional[str] = None
    title: Optional[str] = None
    meaning: Optional[str] = None
    action: Optional[str] = None
    status: Optional[str] = None
    fixture: Optional[dict] = None
    kill_chain_snapshot: Optional[KillChainSnapshot] = None
    regime_kill_count: int = 0
    provider: Optional[str] = "gemini"
    tier: Optional[str] = "cascade"


class BriefOracleRequest(BaseModel):
    brief: dict  # full /brief/master payload


class EventBriefRequest(BaseModel):
    event_name: str
    event_data: dict = {}   # actual/signal/surprise/slug from EconBriefItem
    brief: Optional[dict] = None  # caller may pass full brief; if None we skip context


class RegimeCheckRequest(BaseModel):
    symbol: str = "SPY"
    proposed_action: str
    kill_count: int = 0
    include_gemini_decision: bool = False
    enforce_c059_gate: bool = False


class AlpacaExecuteRequest(BaseModel):
    dry_run: bool = True
    allow_intraday_day_orders: bool = False
    symbols: Optional[List[str]] = None

