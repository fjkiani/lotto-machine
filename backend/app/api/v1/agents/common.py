"""Shared agent registry + request models."""
import logging
from typing import Dict, Optional

from fastapi import HTTPException
from pydantic import BaseModel

from backend.app.integrations.unified_monitor_bridge import MonitorBridge
from backend.app.services.savage_agents import (
    MarketAgent, SignalAgent, DarkPoolAgent,
    GammaAgent, SqueezeAgent, OptionsAgent, RedditAgent, MacroAgent,
)

logger = logging.getLogger(__name__)

# Agent registry
_agents = {}


class AgentAnalysisRequest(BaseModel):
    """Request body for agent analysis"""
    symbol: Optional[str] = "SPY"
    data: Optional[Dict] = None
    context: Optional[Dict] = None


class NarrativeAskRequest(BaseModel):
    """Request body for narrative brain question"""
    question: str


def get_agent(agent_name: str, monitor_bridge: MonitorBridge, redis_client):
    """Get or create agent instance"""
    if agent_name not in _agents:
        if agent_name == "market":
            _agents[agent_name] = MarketAgent(redis_client)
        elif agent_name == "signal":
            _agents[agent_name] = SignalAgent(redis_client)
        elif agent_name == "darkpool":
            _agents[agent_name] = DarkPoolAgent(redis_client)
        elif agent_name == "gamma":
            _agents[agent_name] = GammaAgent(redis_client)
        elif agent_name == "squeeze":
            _agents[agent_name] = SqueezeAgent(redis_client)
        elif agent_name == "options":
            _agents[agent_name] = OptionsAgent(redis_client)
        elif agent_name == "reddit":
            _agents[agent_name] = RedditAgent(redis_client)
        elif agent_name == "macro":
            _agents[agent_name] = MacroAgent(redis_client)
        else:
            raise HTTPException(404, f"Unknown agent: {agent_name}")

    return _agents[agent_name]
