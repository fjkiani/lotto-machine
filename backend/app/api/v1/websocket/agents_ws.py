"""Agent-specific WebSocket channel."""
from fastapi import WebSocket

from .common import run_ws_session
from .router import router


@router.websocket("/ws/agents/{agent_name}")
async def websocket_agent(websocket: WebSocket, agent_name: str):
    """
    Agent-specific WebSocket endpoint.

    Subscribe to real-time insights from a specific agent:
    - MarketAgent insights
    - SignalAgent insights
    - DarkPoolAgent insights
    - etc.
    """
    channel = f"agent_{agent_name.lower()}"
    await run_ws_session(
        websocket,
        channel=channel,
        welcome={
            "type": "welcome",
            "channel": channel,
            "agent": agent_name,
            "message": f"Connected to {agent_name} agent stream",
        },
    )
